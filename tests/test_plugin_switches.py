import httpx
import pytest
from test_organisation_ai import ask, stored, turn
from test_organisation_ai import org as org
from test_personal_workflow import connection as connection

from harbor.assistant.runtime import ACCEPTED_PROMPT_VERSION
from harbor.config import Settings

pytestmark = pytest.mark.anyio
BASE = "/api/personal-ai/plugins"


async def test_administrator_sees_every_optional_choice_enabled(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    _, clients = org

    response = await clients["admin"].get(BASE)

    assert response.status_code == 200
    body = response.json()
    assert body["prompt_version"] == ACCEPTED_PROMPT_VERSION
    controls = body["controls"]
    assert len(controls["scope"]) == 64
    assert controls["revision"] == controls["queued"] == controls["running"] == 0
    assert {choice["id"]: choice["enabled"] for choice in controls["choices"]} == {
        "tool-search-evidence": True,
        "tool-inspect-object": True,
        "tool-list-summaries": True,
        "tool-inspect-summary": True,
        "tool-contributions": True,
        "tool-compare-summaries": True,
        "tool-case-timeline": True,
        "tool-query-objects": True,
        "tool-analyze-path": True,
        "tool-compare-objects": True,
        "tool-suggest-graph-view": True,
        "context-pinned-runs": True,
        "context-conversation-history": True,
        "context-current-view": True,
    }


async def test_switch_changes_the_profile_and_records_the_administrator(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    _, clients = org
    client = clients["admin"]
    before = (await client.get(BASE)).json()

    response = await client.post(
        BASE + "/switch",
        json={
            "id": "tool-case-timeline",
            "enabled": False,
            "expected_scope": before["controls"]["scope"],
            "expected_revision": 0,
        },
    )

    assert response.status_code == 200, response.text
    after = response.json()
    assert after["controls"]["scope"] == before["controls"]["scope"]
    assert after["controls"]["revision"] == 1
    assert "case_timeline" not in after["tools"]
    assert after["prompt_version"].startswith(f"{ACCEPTED_PROMPT_VERSION}+")
    assert (await client.get(BASE)).json() == after
    events = (await client.get("/api/personal-ai/admin/events")).json()
    assert len(events) == 1
    assert (events[0]["action"], events[0]["actor"]) == ("plugins.changed", "ai-admin")
    assert events[0]["detail"]["plugin_id"] == "tool-case-timeline"
    assert events[0]["detail"]["enabled"] is False


@pytest.mark.parametrize("running", [False, True])
async def test_switch_stops_questions_with_the_exact_plugins_reason(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], running: bool
) -> None:
    from harbor.database import Database, JobRow

    config, clients = org
    url, job_id = await ask(clients["investigator"])
    database = Database(config)
    try:
        if running:
            async with database.sessions.begin() as session:
                job = await session.get(JobRow, job_id)
                assert job is not None
                job.status = "running"
        before = (await clients["admin"].get(BASE)).json()["controls"]
        assert (before["queued"], before["running"]) == ((0, 1) if running else (1, 0))

        response = await clients["admin"].post(
            BASE + "/switch",
            json={
                "id": "tool-case-timeline",
                "enabled": False,
                "expected_scope": before["scope"],
                "expected_revision": before["revision"],
            },
        )

        assert response.status_code == 200
        saved = await turn(clients["investigator"], url)
        assert saved["status"] == "cancelled"
        assert saved["error"] == (
            "Stopped: the AI administrator changed the assistant plugins. "
            "Ask again; no automatic retry."
        )
        assert (response.json()["controls"]["queued"], response.json()["controls"]["running"]) == (
            0,
            0,
        )
    finally:
        await database.close()


async def test_noop_switch_changes_no_jobs_events_or_revision(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    config, clients = org
    _, job_id = await ask(clients["investigator"])
    before = (await clients["admin"].get(BASE)).json()

    response = await clients["admin"].post(
        BASE + "/switch",
        json={
            "id": "tool-case-timeline",
            "enabled": True,
            "expected_scope": before["controls"]["scope"],
            "expected_revision": 0,
        },
    )

    assert response.status_code == 200
    assert response.json() == before
    assert (await stored(config, job_id)).status == "queued"
    assert (await clients["admin"].get("/api/personal-ai/admin/events")).json() == []


async def test_restoring_baseline_is_sparse_and_restores_exact_prompt_identity(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    from test_plugin_switch_runtime import change

    from harbor.assistant.composition import switch_state
    from harbor.assistant.runtime import assistant_for
    from harbor.database import Database

    config, clients = org
    before = (await clients["admin"].get(BASE)).json()
    assert (await change(clients["admin"], "context-pinned-runs", False)).status_code == 200

    restored = await change(clients["admin"], "context-pinned-runs", True)

    assert restored.status_code == 200
    assert restored.json()["controls"]["revision"] == 2
    for field in (
        "fingerprint",
        "prompt_version",
        "prompt_sha256",
        "system_prompt_sha256",
        "context",
        "tools",
    ):
        assert restored.json()[field] == before[field]
    database = Database(config)
    try:
        async with database.sessions() as session:
            state = await switch_state(session, assistant_for(config))
            assert state.overrides == {}
    finally:
        await database.close()
