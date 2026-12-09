import anyio
import httpx
import pytest
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_organisation_ai import ADMIN, grant, organisation, people
from test_organisation_ai import org as org
from test_personal_workflow import connection as connection
from test_plugin_switch_runtime import BASE, change, persisted_switch

from harbor.config import Settings
from harbor.maintenance import export_backup, import_backup

pytestmark = pytest.mark.anyio


async def test_clear_removes_old_switch_notice_and_preserves_current_choices(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    # Given dormant overrides and a separately changed current scope.
    config, clients = org
    await persisted_switch(config, scope="0" * 64)
    current = (await change(clients["admin"], "tool-case-timeline", False)).json()
    controls = current["controls"]
    assert controls["saved_switches_out_of_scope"] is True

    # When the administrator confirms exactly the inspected revision.
    response = await clients["admin"].post(
        BASE + "/clear-old",
        json={
            "expected_scope": controls["scope"],
            "expected_revision": controls["revision"],
        },
    )

    # Then only dormant switches disappear, with one attributable audit event.
    assert response.status_code == 200, response.text
    after = response.json()
    assert after["controls"]["saved_switches_out_of_scope"] is False
    assert after["controls"]["choices"] == controls["choices"]
    assert after["controls"]["revision"] == controls["revision"] + 1
    assert after["fingerprint"] == current["fingerprint"]
    events = (await clients["admin"].get("/api/personal-ai/admin/events")).json()
    assert len(events) == 2
    assert events[0]["action"] == "plugins.changed"
    assert events[0]["actor"] == "ai-admin"
    assert events[0]["detail"]["reason"] == "old_switches_cleared"
    assert events[0]["detail"]["count"] == 1


@pytest.mark.parametrize("person", ["investigator", "reviewer", "viewer", "outsider", "signed-out"])
async def test_clear_requires_administrator(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], person: str
) -> None:
    config, clients = org
    await persisted_switch(config, scope="0" * 64)
    before = (await clients["admin"].get(BASE)).json()
    response = await clients[person].post(
        BASE + "/clear-old",
        json={
            "expected_scope": before["controls"]["scope"],
            "expected_revision": 0,
        },
    )
    assert response.status_code == (401 if person == "signed-out" else 403)
    assert (await clients["admin"].get(BASE)).json() == before


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://other.invalid"}, {"X-Forwarded-For": "127.0.0.1"}, {"Origin": ""}],
)
async def test_clear_requires_trusted_transport(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], headers: dict[str, str]
) -> None:
    _, clients = org
    before = (await clients["admin"].get(BASE)).json()
    response = await clients["admin"].post(
        BASE + "/clear-old",
        headers=headers,
        json={
            "expected_scope": before["controls"]["scope"],
            "expected_revision": 0,
        },
    )
    assert response.status_code == 403


@pytest.mark.parametrize("field", ["scope", "revision"])
async def test_clear_refuses_stale_confirmation(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], field: str
) -> None:
    config, clients = org
    await persisted_switch(config, scope="0" * 64)
    before = (await clients["admin"].get(BASE)).json()
    response = await clients["admin"].post(
        BASE + "/clear-old",
        json={
            "expected_scope": "0" * 64 if field == "scope" else before["controls"]["scope"],
            "expected_revision": 1 if field == "revision" else 0,
        },
    )
    assert response.status_code == 409
    assert (await clients["admin"].get(BASE)).json() == before


async def test_concurrent_clear_and_switch_have_one_winner(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    config, clients = org
    await persisted_switch(config, scope="0" * 64)
    client = clients["admin"]
    scope = (await client.get(BASE)).json()["controls"]["scope"]
    responses: list[httpx.Response] = []

    async def clear() -> None:
        responses.append(
            await client.post(
                BASE + "/clear-old",
                json={
                    "expected_scope": scope,
                    "expected_revision": 0,
                },
            )
        )

    async def switch() -> None:
        responses.append(
            await client.post(
                BASE + "/switch",
                json={
                    "id": "tool-case-timeline",
                    "enabled": False,
                    "expected_scope": scope,
                    "expected_revision": 0,
                },
            )
        )

    with anyio.fail_after(5):
        async with anyio.create_task_group() as group:
            group.start_soon(clear)
            group.start_soon(switch)
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert len((await client.get("/api/personal-ai/admin/events")).json()) == 1


async def test_format19_preserves_clear_result_and_audit(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    restore_settings: Settings,
) -> None:
    config, clients = org
    await persisted_switch(config, scope="0" * 64)
    controls = (await change(clients["admin"], "tool-case-timeline", False)).json()["controls"]
    response = await clients["admin"].post(
        BASE + "/clear-old",
        json={
            "expected_scope": controls["scope"],
            "expected_revision": controls["revision"],
        },
    )
    assert response.status_code == 200
    path = config.data_dir / "cleared-switches.json"
    await export_backup(config, path)
    assert read_backup(path).version == 21
    await import_backup(restore_settings, path)
    restored_config = organisation(restore_settings)
    await grant(restored_config, ADMIN, "investigator")
    async with people(restored_config) as restored:
        assert (await restored["admin"].get(BASE)).json() == response.json()
        events = (await restored["admin"].get("/api/personal-ai/admin/events")).json()
        assert events[0]["detail"]["reason"] == "old_switches_cleared"
