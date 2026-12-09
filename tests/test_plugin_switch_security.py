import inspect
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession
from test_organisation_ai import ADMIN, ask, grant, organisation, people, stored
from test_organisation_ai import org as org
from test_personal_workflow import connection as connection
from test_plugin_switch_runtime import BASE, change

from harbor import personal_routes
from harbor.assistant.composition import baseline_scope, switch_choices
from harbor.assistant.plugin_eligibility import PluginEligibilityUnavailable
from harbor.assistant.runtime import CATALOG, Assistant, assistant_for
from harbor.config import Settings
from harbor.plugin_switch_contracts import SwitchPlugin
from harbor.plugins.profile import Row

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "identifier",
    [
        "assistant-core",
        "analytical-loop",
        "policy-tool-bounds",
        "model-personal-chatgpt",
        "model-hosted-live",
        "not-in-profile",
        "untrusted.module:PLUGIN",
    ],
)
async def test_only_optional_profile_tool_and_context_rows_can_be_switched(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    identifier: str,
) -> None:
    _, clients = org
    response = await change(clients["admin"], identifier, False)
    assert response.status_code == 422
    assert (await clients["admin"].get(BASE)).json()["controls"]["revision"] == 0
    assert (await clients["admin"].get("/api/personal-ai/admin/events")).json() == []


@pytest.mark.parametrize("person", ["investigator", "reviewer", "viewer", "outsider", "signed-out"])
async def test_switch_requires_existing_administrator_gate(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    person: str,
) -> None:
    _, clients = org
    before = (await clients["admin"].get(BASE)).json()["controls"]
    response = await clients[person].post(
        BASE + "/switch",
        json={
            "id": "tool-case-timeline",
            "enabled": False,
            "expected_scope": before["scope"],
            "expected_revision": 0,
        },
    )
    assert response.status_code == (401 if person == "signed-out" else 403)


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://other.invalid"},
        {"X-Forwarded-For": "127.0.0.1"},
        {"Origin": ""},
    ],
)
async def test_switch_requires_existing_transport_gate(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    headers: dict[str, str],
) -> None:
    _, clients = org
    before = (await clients["admin"].get(BASE)).json()["controls"]
    response = await clients["admin"].post(
        BASE + "/switch",
        headers=headers,
        json={
            "id": "tool-case-timeline",
            "enabled": False,
            "expected_scope": before["scope"],
            "expected_revision": 0,
        },
    )
    assert response.status_code == 403


@pytest.mark.parametrize("field", ["scope", "revision"])
async def test_stale_switch_conflicts_without_mutation(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    field: str,
) -> None:
    _, clients = org
    client = clients["admin"]
    before = (await client.get(BASE)).json()
    response = await client.post(
        BASE + "/switch",
        json={
            "id": "tool-case-timeline",
            "enabled": False,
            "expected_scope": "0" * 64 if field == "scope" else before["controls"]["scope"],
            "expected_revision": 1 if field == "revision" else 0,
        },
    )
    assert response.status_code == 409
    assert (await client.get(BASE)).json() == before


async def test_switch_audit_failure_rolls_back_composition_cancellation_and_activity(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = org
    _, job_id = await ask(clients["investigator"])
    before = (await clients["admin"].get(BASE)).json()

    def failed_event(session: AsyncSession, actor: str, payload: SwitchPlugin) -> None:
        raise RuntimeError("synthetic event failure")

    monkeypatch.setattr(personal_routes, "record_switch", failed_event)
    with pytest.raises(RuntimeError, match="synthetic event failure"):
        await change(clients["admin"], "tool-case-timeline", False)

    assert (await clients["admin"].get(BASE)).json() == before
    assert (await stored(config, job_id)).status == "queued"
    assert (await clients["admin"].get("/api/personal-ai/admin/events")).json() == []


@pytest.mark.parametrize("field", ["config", "id", "disabled"])
def test_scope_covers_disabled_rows_not_just_the_active_fingerprint(field: str) -> None:
    # Given the default assistant with the timeline row disabled, as no default row is any more
    default = assistant_for(Settings.model_construct())

    def with_timeline(row: Row) -> Assistant:
        rows = tuple(row if r.id == "tool-case-timeline" else r for r in default.profile.rows)
        return replace(default, profile=replace(default.profile, rows=rows))

    timeline = replace(default.profile.row("tool-case-timeline"), disabled=True)
    baseline = with_timeline(timeline)
    # When only that disabled row changes
    match field:
        case "config":
            changed = replace(timeline, config={"marker": "different"})
        case "id":
            changed = replace(timeline, id="renamed-timeline")
        case _:
            changed = replace(timeline, disabled=False)
    altered = with_timeline(changed)
    # Then the active fingerprint is the same and the scope differs
    assert baseline.fingerprint == altered.fingerprint
    assert baseline_scope(baseline) != baseline_scope(altered)


def test_preproduction_choices_require_the_exact_tested_plugin_source(tmp_path: Path) -> None:
    settings = Settings.model_construct().model_copy(update={"deployment_profile": "preproduction"})
    baseline = assistant_for(settings)
    with pytest.raises(PluginEligibilityUnavailable, match="eligibility is unavailable"):
        switch_choices(baseline, settings)
    plugin = CATALOG.resolve(baseline.profile.row("tool-case-timeline").plugin, "test")
    source = inspect.getsourcefile(plugin.apply)
    assert source is not None
    path = Path(source)
    root = Path(__file__).resolve().parents[1]
    manifest = tmp_path / "tested.json"
    entry = {
        "path": path.relative_to(root).as_posix(),
        "bytes": path.stat().st_size,
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }
    manifest.write_text(
        json.dumps({"releaseId": "tested", "backend": {"inventory": {"files": [entry]}}})
    )
    settings = settings.model_copy(
        update={
            "assistant_card_release_manifest": manifest,
            "preproduction_release_id": "tested",
        }
    )
    assert [choice.id for choice in switch_choices(baseline, settings)] == ["tool-case-timeline"]
    entry["sha256"] = "0" * 64
    manifest.write_text(
        json.dumps({"releaseId": "tested", "backend": {"inventory": {"files": [entry]}}})
    )
    assert switch_choices(baseline, settings) == ()


@pytest.mark.parametrize(
    "invalid",
    [
        {"enabled": "false"},
        {"enabled": 1},
        {"expected_revision": -1},
        {"expected_revision": True},
        {"expected_revision": "0"},
        {"expected_scope": "A" * 64},
        {"expected_scope": "0" * 63},
        {"id": "a" * 64},
        {"config": {"secret": "untrusted"}},
    ],
)
async def test_switch_input_is_strict_and_bounded(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    invalid: dict[str, JsonValue],
) -> None:
    _, clients = org
    before = (await clients["admin"].get(BASE)).json()
    body = {
        "id": "tool-case-timeline",
        "enabled": False,
        "expected_scope": before["controls"]["scope"],
        "expected_revision": 0,
    } | invalid
    assert (await clients["admin"].post(BASE + "/switch", json=body)).status_code == 422
    assert (await clients["admin"].get(BASE)).json() == before


async def test_admin_can_switch_tools_when_personal_ai_is_disabled(settings: Settings) -> None:
    config = organisation(settings, personal_ai_enabled=False)
    await grant(config, ADMIN, "investigator")
    async with people(config) as clients:
        response = await change(clients["admin"], "tool-case-timeline", False)
        assert response.status_code == 200
        assert response.json()["controls"]["revision"] == 1
