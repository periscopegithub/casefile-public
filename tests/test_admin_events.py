import json
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_organisation_ai import ADMIN, INVESTIGATOR, TOKENS, ask, patch_connection
from test_organisation_ai import org as org
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection

from harbor import org_rows, org_store
from harbor.ai_events import recent, record
from harbor.cli import initialize
from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import Backup, MaintenanceError, export_backup, import_backup
from harbor.personal_auth_types import ErrorCode, PersonalAuthError, PersonalStatus
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_e5_support"]
APPEND_ONLY = "Admin events are append-only"
CHANGES = (
    "UPDATE admin_events SET actor = 'someone else'",
    "DELETE FROM admin_events",
    "TRUNCATE admin_events",
)
DETAIL = {
    "model",
    "previous_model",
    "effort",
    "previous_effort",
    "reason",
    "count",
    "tokens",
    "triggered_by",
    "plugin_id",
    "enabled",
}


async def org_events(settings: Settings) -> list[tuple[str, str, str, dict[str, object]]]:
    row = org_rows.OrgEventRow
    database = Database(settings)
    try:
        async with database.sessions() as session:
            selected = select(row.actor, row.kind, row.target, row.payload).order_by(row.id)
            return [tuple(event) for event in await session.execute(selected)]
    finally:
        await database.close()


async def events_of(client: httpx.AsyncClient) -> list[dict[str, object]]:
    response = await client.get("/api/personal-ai/admin/events")
    assert response.status_code == 200, response.text
    return list(reversed(response.json()))


async def test_administrator_actions_are_logged_without_content_or_secrets(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = org
    patch_connection(connection, monkeypatch)
    await ask(clients["investigator"])
    admin = clients["admin"]
    assert (await admin.post("/api/personal-ai/connect")).status_code == 200
    callback = await admin.get("/api/personal-ai/callback", params={"code": "c", "state": "test"})
    assert callback.status_code == 200
    assert (
        await admin.post("/api/personal-ai/model", json={"model": "other-model"})
    ).status_code == 200
    generation = (await admin.get("/api/personal-ai/status")).json()["generation"]
    effort = await admin.post(
        "/api/personal-ai/effort",
        json={"model": "other-model", "effort": "high", "expected_generation": generation},
    )
    assert effort.status_code == 200
    assert (await admin.post("/api/personal-ai/test")).status_code == 200
    assert (await admin.post("/api/personal-ai/disconnect")).status_code == 200
    events = await events_of(admin)
    assert [event["action"] for event in events] == [
        "connect.started",
        "connect.completed",
        "turns.stopped",
        "model.changed",
        "effort.changed",
        "test.passed",
        "disconnect",
    ]
    assert {event["actor"] for event in events} == {ADMIN}
    stopped = events[2]["detail"]
    assert isinstance(stopped, dict) and (stopped["reason"], stopped["count"]) == ("reconnect", 1)
    model = events[3]["detail"]
    assert isinstance(model, dict)
    assert (model["model"], model["previous_model"]) == ("other-model", "test-model")
    changed = events[4]["detail"]
    assert isinstance(changed, dict)
    assert (changed["effort"], changed["previous_effort"]) == ("high", "model_default")
    for event in events:
        detail = event["detail"]
        assert isinstance(detail, dict)
        assert {key for key, value in detail.items() if value is not None} <= DETAIL
    dump = json.dumps(events)
    for secret in [*TOKENS.values(), config.development_token.get_secret_value()]:
        assert secret not in dump
    assert "@" not in dump and "What does the source state" not in dump


async def test_failed_tests_and_provider_pauses_are_logged(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = org

    async def failing(*, guard: Callable[[], Awaitable[None]] | None = None) -> PersonalStatus:
        raise PersonalAuthError(ErrorCode.RATE_LIMITED)

    monkeypatch.setattr(connection, "test", failing, raising=False)
    assert (await clients["admin"].post("/api/personal-ai/test")).status_code == 503
    await ask(clients["investigator"])
    connection.behavior = "provider_quota"
    await run_worker(config, once=True)
    events = await events_of(clients["admin"])
    failed = next(event for event in events if event["action"] == "test.failed")
    assert failed["outcome"] == "failure"
    assert failed["detail"] == {
        **dict.fromkeys(DETAIL),
        "model": "test-model",
        "reason": ErrorCode.RATE_LIMITED.value,
    }
    paused = next(event for event in events if event["action"] == "paused")
    assert (paused["actor"], paused["outcome"]) == ("provider", "failure")
    assert paused["detail"] == {
        **dict.fromkeys(DETAIL),
        "reason": ErrorCode.USAGE_LIMIT_EXCEEDED.value,
        "triggered_by": INVESTIGATOR,
    }


async def test_usage_report_counts_requests_per_person_without_content(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = org
    patch_connection(connection, monkeypatch)
    url, _ = await ask(clients["investigator"])
    await run_worker(config, once=True)
    assert (await clients["investigator"].get(url)).json()["turns"][-1]["run"]["status"] == (
        "completed"
    )
    assert (await clients["admin"].post("/api/personal-ai/test")).status_code == 200
    report = (await clients["admin"].get("/api/personal-ai/admin/usage")).json()
    for window in ("today", "last_7_days"):
        rows = {row["user_id"]: row for row in report[window]}
        assert rows[INVESTIGATOR]["questions"] == {"completed": 1}
        assert (rows[INVESTIGATOR]["model_requests"], rows[INVESTIGATOR]["tests"]) == (2, 0)
        assert (rows[ADMIN]["model_requests"], rows[ADMIN]["tests"]) == (1, 1)
        assert rows[ADMIN]["questions"] == {}
    assert "What does the source state" not in json.dumps(report)


async def test_activity_survives_a_format_18_backup(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    config, clients = org
    patch_connection(connection, monkeypatch)
    assert (await clients["admin"].post("/api/personal-ai/test")).status_code == 200
    archive = tmp_path / "organisation.json"
    await export_backup(config, archive)
    snapshot = read_backup(archive)
    assert snapshot.version == 21
    assert [event.action for event in snapshot.ai_admin_events] == ["test.passed"]
    with pytest.raises(MaintenanceError, match="requires backup format 17"):
        Backup.model_validate({**snapshot.model_dump(), "version": 16})
    older = {**snapshot.model_dump(), "version": 16, "ai_admin_events": [], "record_versions": []}
    Backup.model_validate(older)
    await import_backup(restore_settings, archive)
    restored = tmp_path / "restored.json"
    await export_backup(restore_settings, restored)
    assert read_backup(restored).ai_admin_events == snapshot.ai_admin_events
    assert TOKENS[ADMIN] not in archive.read_text()


async def test_unsolicited_callbacks_never_write_the_activity_log(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clients = org
    patch_connection(connection, monkeypatch)
    admin = clients["admin"]
    completed = connection.complete

    async def refused(*_: object, **__: object) -> PersonalStatus:
        raise PersonalAuthError(ErrorCode.INVALID_CALLBACK)

    async def callback(**params: str) -> None:
        response = await clients["signed-out"].get(
            "/api/personal-ai/callback",
            params=params,
            headers={"Origin": "https://example.invalid", "Sec-Fetch-Site": "cross-site"},
        )
        assert response.status_code == 200

    async def actions() -> list[object]:
        return [event["action"] for event in await events_of(admin)]

    monkeypatch.setattr(connection, "complete", refused, raising=False)
    await callback(error="access_denied")
    await callback(code="forged", state="forged")
    assert await actions() == []
    assert (await admin.post("/api/personal-ai/connect")).status_code == 200
    for _ in range(3):
        await callback(error="access_denied")
        await callback(error="access_denied", state="forged")
        await callback(code="forged", state="forged")
    assert await actions() == ["connect.started"]
    await callback(error="access_denied", state="test")
    await callback(error="access_denied", state="test")
    assert await actions() == ["connect.started", "connect.failed"]
    monkeypatch.setattr(connection, "complete", completed, raising=False)
    assert (await admin.post("/api/personal-ai/connect")).status_code == 200
    await callback(code="genuine", state="test")
    events = await events_of(admin)
    assert [event["action"] for event in events] == [
        "connect.started",
        "connect.failed",
        "connect.started",
        "connect.completed",
    ]
    assert {event["actor"] for event in events} == {ADMIN}


async def test_reselecting_the_current_model_stops_and_logs_nothing(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clients = org
    patch_connection(connection, monkeypatch)
    url, _ = await ask(clients["investigator"])
    admin = clients["admin"]
    response = await admin.post("/api/personal-ai/model", json={"model": "test-model"})
    assert response.status_code == 200
    run = (await clients["investigator"].get(url)).json()["turns"][-1]["run"]
    assert run["status"] == "queued"
    assert await events_of(admin) == []


async def test_a_test_refused_before_reserving_is_neither_logged_nor_counted(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clients = org
    status = connection.status
    failures = [PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE)]

    async def flaky() -> PersonalStatus:
        if failures:
            raise failures.pop()
        return await status()

    monkeypatch.setattr(connection, "status", flaky, raising=False)
    admin = clients["admin"]
    assert (await admin.post("/api/personal-ai/test")).status_code == 503
    assert await events_of(admin) == []
    report = (await admin.get("/api/personal-ai/admin/usage")).json()
    assert ADMIN not in {row["user_id"] for row in report["today"]}
    assert (await admin.get("/api/personal-ai/status")).json()["allowance_used"] == 0


async def test_changes_return_the_same_view_as_status(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, clients = org
    patch_connection(connection, monkeypatch)
    await ask(clients["investigator"])
    admin = clients["admin"]
    before = (await admin.get("/api/personal-ai/status")).json()
    for path, payload in [
        ("test", {}),
        ("model", {"model": "other-model"}),
        ("disconnect", {}),
    ]:
        response = await admin.post(f"/api/personal-ai/{path}", json=payload)
        assert response.status_code == 200, response.text
        assert response.json() == (await admin.get("/api/personal-ai/status")).json()
    after = (await admin.get("/api/personal-ai/status")).json()
    assert (before["queued"], after["queued"], after["can_manage"]) == (1, 0, True)
    assert after["allowance_used"] == before["allowance_used"] + 1


async def test_restore_refuses_a_database_that_already_has_activity(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    config, clients = org
    patch_connection(connection, monkeypatch)
    assert (await clients["admin"].post("/api/personal-ai/test")).status_code == 200
    archive = tmp_path / "organisation.json"
    await export_backup(config, archive)
    target = Database(restore_settings)
    try:
        await target.initialize()
        await record(target, ADMIN, "disconnect")
        with pytest.raises(MaintenanceError, match="existing data was not changed"):
            await import_backup(restore_settings, archive)
        assert [event.action for event in await recent(target)] == ["disconnect"]
    finally:
        await target.close()


async def test_org_admin_events_refuse_update_delete_and_truncate(settings: Settings) -> None:
    # Given one org admin event, from creating a Team
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_store.create_team(
                session,
                "local-developer",
                parent_id="T0001",
                department="Ops",
                market="Singapore",
                region="APAC",
                function="read",
            )

        # When it is updated, deleted and truncated, each in a transaction of its own
        refusals: list[DBAPIError] = []
        for change in CHANGES:
            with pytest.raises(DBAPIError) as refused:
                async with database.engine.begin() as connection:
                    await connection.execute(text(change))
            refusals.append(refused.value)
    finally:
        await database.close()

    # Then each is refused as an integrity violation with the append-only sentence
    assert [getattr(error.orig, "sqlstate", None) for error in refusals] == ["23000"] * 3
    assert all(APPEND_ONLY in str(error.orig) for error in refusals), refusals

    # And the event stays as it was recorded
    assert [event[:3] for event in await org_events(settings)] == [
        ("local-developer", "team.created", "T0002")
    ]


async def test_each_org_write_records_one_event_naming_actor_kind_and_target(
    settings: Settings,
) -> None:
    # Given a fresh org
    database = Database(settings)
    try:
        # When a Team is created and edited, a user created in it and changed, a source
        # registered, the root's access changed twice, and the Team removed
        async with database.sessions.begin() as session:
            team = await org_store.create_team(
                session,
                "local-developer",
                parent_id="T0001",
                department="Ops",
                market="Singapore",
                region="APAC",
                function="read",
            )
            await org_store.update_team(
                session,
                "local-developer",
                team.node.id,
                expected_version=1,
                department="Fraud",
                function="read_approve",
            )
            await org_store.create_user(
                session,
                "operator",
                staff_id="kim",
                display_name="Kim",
                sign_in_email="Kim@Example.org",
                team_id=team.node.id,
            )
            await org_store.update_user(
                session, "operator", "kim", expected_version=1, display_name="Kim Lee", team_id=None
            )
            source = await org_store.register_seed_source(session, "local-developer", "ICA")
            await org_store.set_team_access(
                session,
                "local-developer",
                "T0001",
                {team.node.id, source.id},
                expected_access_version=1,
            )
            await org_store.set_team_access(
                session, "local-developer", "T0001", {team.node.id}, expected_access_version=2
            )
            await org_store.remove_team(
                session, "local-developer", team.node.id, expected_version=2
            )
    finally:
        await database.close()

    # Then each write recorded one event, in order, naming its actor, kind and target, with the
    # new values or the changes as its payload
    team_fields = {"department": "Ops", "market": "Singapore", "region": "APAC"}
    assert await org_events(settings) == [
        (
            "local-developer",
            "team.created",
            "T0002",
            {"parent_id": "T0001", **team_fields, "function": "read"},
        ),
        (
            "local-developer",
            "team.updated",
            "T0002",
            {"department": ["Ops", "Fraud"], "function": ["read", "read_approve"]},
        ),
        (
            "operator",
            "user.created",
            "kim",
            {
                "display_name": "Kim",
                "sign_in_email": "kim@example.org",
                "team_id": "T0002",
                "is_admin": False,
                "active": True,
            },
        ),
        (
            "operator",
            "user.updated",
            "kim",
            {"display_name": ["Kim", "Kim Lee"], "team_id": ["T0002", None]},
        ),
        ("local-developer", "source.registered", "seed-ica", {"kind": "seed", "label": "ICA"}),
        (
            "local-developer",
            "access.changed",
            "T0001",
            {"added": ["T0002", "seed-ica"], "removed": [], "access_version": 2},
        ),
        (
            "local-developer",
            "access.changed",
            "T0001",
            {"added": [], "removed": ["seed-ica"], "access_version": 3},
        ),
        ("local-developer", "team.removed", "T0002", {}),
    ]


async def test_a_refused_or_unchanged_org_write_records_no_event(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            # When the only admin is demoted, which the last-admin guard refuses
            with pytest.raises(org_store.OrgError) as refused:
                await org_store.update_user(
                    session, "operator", "local-developer", expected_version=1, is_admin=False
                )

            # And the user, the root and its access are saved as they already are
            user = await org_store.update_user(
                session,
                "operator",
                "local-developer",
                expected_version=1,
                display_name="Local developer",
                team_id="T0001",
                is_admin=True,
                active=True,
            )
            root = await org_store.update_team(
                session, "operator", "T0001", expected_version=1, department="Head office"
            )
            access = await org_store.set_team_access(
                session, "operator", "T0001", (), expected_access_version=1
            )
    finally:
        await database.close()

    # Then the refusal and the unchanged saves kept every version and recorded no event
    assert (refused.value.status, refused.value.detail) == (409, org_store.LAST_ADMIN)
    assert (user.version, root.version, access.access_version) == (1, 1, 1)
    assert await org_events(settings) == []


async def test_bootstrap_records_no_event(settings: Settings) -> None:
    # Given a fresh init, which made T0001, its source and local-developer
    # When harbor init runs again
    await initialize(settings)

    # Then the org event log is still empty
    assert await org_events(settings) == []
