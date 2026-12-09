from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from pydantic import SecretStr
from test_objects import seed
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.main import create_app
from harbor.org_rules import ACCOUNT_NOT_SET_UP, NO_TEAM
from harbor.organisation_ai import STOP_REASONS, pause_reason
from harbor.personal_auth_types import PersonalStatus
from harbor.personal_gate import require_ai_admin, require_ai_member
from harbor.store import load_workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_e5_support"]

ADMIN, INVESTIGATOR, VIEWER, OUTSIDER = "ai-admin", "investigator-one", "viewer-one", "outsider-one"
TOKENS = {
    ADMIN: "organisation-ai-administrator-test-token",
    INVESTIGATOR: "organisation-ai-investigator-test-token",
    VIEWER: "organisation-ai-viewer-test-token-padding",
    OUTSIDER: "organisation-ai-outsider-test-token-padding",
}
QUESTION = {"question": "What does the source state?", "selected_ids": []}
UNKNOWN, UNKNOWN_TOKEN = "nobody", "organisation-ai-unknown-test-token-padding"
D16_AI_ADMINS = ("local-developer", "zoe", "ida", UNKNOWN)
AI_ADMINS_ONLY = "Organisation AI settings are limited to AI administrators"


def organisation(settings: Settings, **extra: Any) -> Settings:
    return settings.model_copy(
        update={
            "personal_ai_enabled": True,
            "development_users": {name: SecretStr(token) for name, token in TOKENS.items()},
            "ai_admin_ids": ADMIN,
            **extra,
        }
    )


@asynccontextmanager
async def people(config: Settings) -> AsyncIterator[dict[str, httpx.AsyncClient]]:
    tokens = {
        "reviewer": config.development_token.get_secret_value(),
        "admin": TOKENS[ADMIN],
        "investigator": TOKENS[INVESTIGATOR],
        "viewer": TOKENS[VIEWER],
        "outsider": TOKENS[OUTSIDER],
        "signed-out": "",
    }
    async with clients_for(config, tokens) as clients:
        yield clients


@asynccontextmanager
async def clients_for(
    config: Settings, tokens: dict[str, str]
) -> AsyncIterator[dict[str, httpx.AsyncClient]]:
    app = create_app(config)
    async with app.router.lifespan_context(app), AsyncExitStack() as stack:
        clients: dict[str, httpx.AsyncClient] = {}
        for name, token in tokens.items():
            headers = {"Origin": "http://127.0.0.1:8010"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            clients[name] = await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                    base_url="http://127.0.0.1:8010",
                    headers=headers,
                )
            )
        yield clients


def patch_connection(connection: TestConnection, monkeypatch: pytest.MonkeyPatch) -> None:
    async def same(*_: object, **__: object) -> PersonalStatus:
        return await connection.status()

    async def switched(slug: str) -> PersonalStatus:
        if slug != connection.model:
            connection.model, connection.generation = slug, f"model-{slug}"
        return await connection.status()

    async def moved(*_: object, **__: object) -> PersonalStatus:
        connection.generation = "changed-generation"
        return await connection.status()

    async def begin(*_: object) -> str:
        return "https://auth.openai.com/oauth/authorize?state=test"

    for name, replacement in [
        ("select_model", switched),
        ("select_effort", moved),
        ("test", same),
        ("complete", same),
        ("begin", begin),
    ]:
        monkeypatch.setattr(connection, name, replacement, raising=False)


async def grant(settings: Settings, user_id: str, role: org_fixture.HelperRole) -> None:
    await org_fixture.member(settings, user_id, role)


async def ask(client: httpx.AsyncClient, mode: str = "personal") -> tuple[str, str]:
    created = await client.post("/api/conversations", json={})
    assert created.status_code == 201, created.text
    url = f"/api/conversations/{created.json()['id']}"
    sent = await client.post(
        url + "/turns", json={**QUESTION, "mode": mode, "request_id": str(uuid4())}
    )
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


async def turn(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    return (await client.get(url)).json()["turns"][-1]["run"]


async def stored(settings: Settings, job_id: str) -> JobRow:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            job = await session.get(JobRow, job_id)
            assert job is not None
            return job
    finally:
        await database.close()


async def audit_of(settings: Settings) -> list[tuple[str, str, str]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            workspace = await load_workspace(session)
            return [(event.actor, event.operation, event.target_id) for event in workspace.audit]
    finally:
        await database.close()


@pytest.fixture
async def org(
    settings: Settings, connection: TestConnection
) -> AsyncIterator[tuple[Settings, dict[str, httpx.AsyncClient]]]:
    config = organisation(settings)
    async with people(config) as clients:
        await seed(clients["reviewer"], config)
        await grant(config, ADMIN, "investigator")
        await grant(config, INVESTIGATOR, "investigator")
        await grant(config, VIEWER, "viewer")
        yield config, clients


@pytest.fixture
async def imported(
    e5_ready: object, settings: Settings, connection: TestConnection
) -> AsyncIterator[tuple[Settings, dict[str, httpx.AsyncClient]]]:
    config = organisation(settings)
    await grant(config, ADMIN, "investigator")
    await grant(config, INVESTIGATOR, "investigator")
    async with people(config) as clients:
        yield config, clients


@pytest.fixture
async def d16_people(
    settings: Settings, connection: TestConnection
) -> AsyncIterator[dict[str, httpx.AsyncClient]]:
    await org_fixture.d16(settings)
    config = org_fixture.development_settings(settings, extra={UNKNOWN: UNKNOWN_TOKEN})
    config = config.model_copy(
        update={"personal_ai_enabled": True, "ai_admin_ids": ",".join(D16_AI_ADMINS)}
    )
    tokens = {sid: org_fixture.token_for(config, sid) for sid in org_fixture.D16_STAFF_IDS}
    tokens |= {UNKNOWN: UNKNOWN_TOKEN, "signed-out": ""}
    async with clients_for(config, tokens) as clients:
        yield clients


ADMIN_ONLY = [
    ("POST", "/api/personal-ai/connect", None),
    ("GET", "/api/personal-ai/models", None),
    ("POST", "/api/personal-ai/model", {"model": "test-model"}),
    (
        "POST",
        "/api/personal-ai/effort",
        {"model": "test-model", "effort": "high", "expected_generation": "test-generation"},
    ),
    ("POST", "/api/personal-ai/test", None),
    ("GET", "/api/personal-ai/plugins", None),
    (
        "POST",
        "/api/personal-ai/plugins/switch",
        {
            "id": "tool-case-timeline",
            "enabled": True,
            "expected_scope": "0" * 64,
            "expected_revision": 0,
        },
    ),
    ("POST", "/api/personal-ai/disconnect", None),
    ("GET", "/api/personal-ai/admin/events", None),
    ("GET", "/api/personal-ai/admin/usage", None),
    (
        "POST",
        "/api/personal-ai/plugins/clear-old",
        {"expected_scope": "0" * 64, "expected_revision": 0},
    ),
]


@pytest.mark.parametrize("person", ["reviewer", "investigator", "viewer", "outsider", "signed-out"])
async def test_only_administrators_manage_organisation_ai(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], connection: TestConnection, person: str
) -> None:
    _, clients = org
    for method, path, body in ADMIN_ONLY:
        response = await clients[person].request(method, path, json=body)
        assert response.status_code == (401 if person == "signed-out" else 403), path
    assert (connection.calls, connection.connected) == (0, True)


async def test_every_local_identity_with_a_team_sees_status_and_only_the_administrator_manages(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    # Given the local identities: three users with a Team, a user without one, and no user
    _, clients = org

    # When each reads the status
    seen = {
        person: await clients[person].get("/api/personal-ai/status")
        for person in ("admin", "reviewer", "investigator", "viewer", "outsider", "signed-out")
    }

    # Then the users with a Team see it and only the administrator manages; D6 refuses the rest
    for person in ("admin", "reviewer", "investigator"):
        status = seen[person].json()
        assert (status["ready"], status["can_manage"]) == (True, person == "admin")
    assert (seen["viewer"].status_code, seen["viewer"].json()) == (403, {"detail": NO_TEAM})
    assert (seen["outsider"].status_code, seen["outsider"].json()) == (
        403,
        {"detail": ACCOUNT_NOT_SET_UP},
    )
    assert seen["signed-out"].status_code == 401
    assert (await clients["admin"].get("/api/personal-ai/plugins")).status_code == 200


STATUS_AND_EVENTS = ("/api/personal-ai/status", "/api/personal-ai/admin/events")


@pytest.mark.parametrize(
    "person,sentence",
    [(UNKNOWN, ACCOUNT_NOT_SET_UP), ("ida", ACCOUNT_NOT_SET_UP), ("zoe", NO_TEAM)],
    ids=["unknown", "inactive", "without-a-team"],
)
async def test_d6_refuses_an_ai_administrator_who_is_unknown_inactive_or_without_a_team(
    d16_people: dict[str, httpx.AsyncClient], person: str, sentence: str
) -> None:
    # Given a listed AI administrator with no users row, an inactive one, or one without a Team
    client = d16_people[person]

    # When it reads the status and the administrator events
    responses = [await client.get(path) for path in STATUS_AND_EVENTS]

    # Then both answer D6's refusal, not the AI gates' answer
    assert [(r.status_code, r.json()) for r in responses] == [(403, {"detail": sentence})] * 2


async def test_an_ai_administrator_with_a_team_manages_organisation_ai(
    d16_people: dict[str, httpx.AsyncClient],
) -> None:
    # Given local-developer, an active user in T0001 and a listed AI administrator
    client = d16_people["local-developer"]

    # When it reads the status and the administrator events
    status, events = [await client.get(path) for path in STATUS_AND_EVENTS]

    # Then both pass, and the status says it manages Organisation AI
    assert (status.status_code, status.json()["can_manage"]) == (200, True)
    assert (events.status_code, events.json()) == (200, [])


async def test_a_member_with_a_team_reads_the_status_but_cannot_manage(
    d16_people: dict[str, httpx.AsyncClient],
) -> None:
    # Given ana, an active user in T0003 who is not an AI administrator
    client = d16_people["ana"]

    # When she reads the status and the administrator events
    status, events = [await client.get(path) for path in STATUS_AND_EVENTS]

    # Then the status answers without managing rights, and the AI gate refuses the events
    assert (status.status_code, status.json()["can_manage"]) == (200, False)
    assert (events.status_code, events.json()) == (403, {"detail": AI_ADMINS_ONLY})


async def test_the_session_reports_ai_administration_only_where_the_ai_routes_allow_it(
    d16_people: dict[str, httpx.AsyncClient],
) -> None:
    # Given local-developer and zoe, both listed AI administrators, zoe without a Team, and ana
    # in T0003, who is not listed
    people = ("local-developer", "zoe", "ana")

    # When each reads the session and the administrator events
    sessions = {person: await d16_people[person].get("/api/session") for person in people}
    events = {
        person: await d16_people[person].get("/api/personal-ai/admin/events") for person in people
    }

    # Then the session says ai_admin exactly where the administrator route answers 200
    assert {person: r.status_code for person, r in sessions.items()} == dict.fromkeys(people, 200)
    assert {person: r.json()["ai_admin"] for person, r in sessions.items()} == {
        "local-developer": True,
        "zoe": False,
        "ana": False,
    }
    assert {person: (r.status_code, r.json()) for person, r in events.items()} == {
        "local-developer": (200, []),
        "zoe": (403, {"detail": NO_TEAM}),
        "ana": (403, {"detail": AI_ADMINS_ONLY}),
    }


@pytest.mark.parametrize(
    "person,sentence",
    [("outsider", ACCOUNT_NOT_SET_UP), ("viewer", NO_TEAM)],
    ids=["unknown", "without-a-team"],
)
async def test_every_organisation_ai_route_answers_d6_before_its_gate(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    person: str,
    sentence: str,
) -> None:
    # Given an identity with no users row, or a user without a Team, that is no AI administrator
    _, clients = org

    # When it calls the status and every administrator route
    routes = [("GET", "/api/personal-ai/status", None), *ADMIN_ONLY]
    answers = {
        path: await clients[person].request(method, path, json=body)
        for method, path, body in routes
    }

    # Then each answers D6's refusal before the AI gates run, and the connection is untouched
    assert {path: (r.status_code, r.json()) for path, r in answers.items()} == dict.fromkeys(
        answers, (403, {"detail": sentence})
    )
    assert (connection.calls, connection.connected) == (0, True)


async def test_organisation_ai_checks_transport_then_sign_in_then_d6(
    d16_people: dict[str, httpx.AsyncClient],
) -> None:
    # Given zoe, a listed AI administrator without a Team, and a browser that is signed out
    zoe, signed_out = d16_people["zoe"], d16_people["signed-out"]
    foreign = {"Origin": "https://example.invalid"}

    for path in STATUS_AND_EVENTS:
        # When each calls from another origin, and then from this one
        answers = [
            await zoe.get(path, headers=foreign),
            await signed_out.get(path, headers=foreign),
            await signed_out.get(path),
            await zoe.get(path),
        ]

        # Then the transport check answers first, then sign-in, then D6
        assert [(r.status_code, r.json()) for r in answers] == [
            (403, {"detail": "Organisation AI requires a same-origin request"}),
            (403, {"detail": "Organisation AI requires a same-origin request"}),
            (401, {"detail": "Sign in to access this workspace"}),
            (403, {"detail": NO_TEAM}),
        ], path


async def test_member_status_never_reveals_the_connection(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    _, clients = org
    member = (await clients["investigator"].get("/api/personal-ai/status")).json()
    admin = (await clients["admin"].get("/api/personal-ai/status")).json()
    for hidden in ("subject", "email", "client_id", "host_id", "expires_at"):
        assert hidden not in member and hidden not in admin
    assert (member["generation"], admin["generation"]) == ("", "test-generation")
    assert (member["queued"], member["running"]) == (None, None)
    assert (admin["queued"], admin["running"]) == (0, 0)
    assert member["provider"] == admin["provider"] == "ChatGPT (Sign in with ChatGPT)"
    assert (member["allowance_used"], member["allowance_limit"]) == (0, 20)


async def test_an_investigator_asks_through_the_organisation_connection(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], connection: TestConnection
) -> None:
    config, clients = org
    url, run_id = await ask(clients["investigator"])
    await run_worker(config, once=True)
    run = await turn(clients["investigator"], url)
    assert run["status"] == "completed", run["error"]
    trace = (await clients["investigator"].get(url + f"/turns/{run_id}/trace")).json()
    assert (trace["user_id"], trace["provider"]) == (INVESTIGATOR, "harbor/model-personal-chatgpt")
    for person in ("admin", "reviewer"):
        assert (await clients[person].get(url)).status_code == 404
        assert (await clients[person].get(url + f"/turns/{run_id}/trace")).status_code == 404
    viewer = clients["viewer"]
    assert (await viewer.post("/api/conversations", json={})).status_code == 403
    sent = await viewer.post(
        url + "/turns", json={**QUESTION, "mode": "personal", "request_id": str(uuid4())}
    )
    assert sent.status_code == 403


@pytest.mark.parametrize("change", ["demoted", "removed"])
async def test_a_revoked_identity_s_question_stops_without_a_model_call(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], connection: TestConnection, change: str
) -> None:
    config, clients = org
    url, _ = await ask(clients["investigator"])
    worker = config
    if change == "demoted":
        await grant(config, INVESTIGATOR, "viewer")
    else:
        remaining = {k: v for k, v in config.development_users.items() if k != INVESTIGATOR}
        worker = config.model_copy(update={"development_users": remaining})
    await run_worker(worker, once=True)
    if change == "demoted":
        await grant(config, INVESTIGATOR, "investigator")
    assert (await turn(clients["investigator"], url))["status"] == "failed"
    assert connection.calls == 0


@pytest.mark.parametrize("action", ["model", "effort", "test", "disconnect", "reconnect"])
async def test_an_administrator_change_stops_everyone_s_questions(
    imported: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    config, clients = imported
    asked = [
        (clients["investigator"], *await ask(clients["investigator"])),
        (clients["reviewer"], *await ask(clients["reviewer"])),
    ]
    before = await connection.status()

    patch_connection(connection, monkeypatch)
    admin = clients["admin"]
    match action:
        case "model":
            response = await admin.post("/api/personal-ai/model", json={"model": "other-model"})
        case "effort":
            response = await admin.post(
                "/api/personal-ai/effort",
                json={
                    "model": "test-model",
                    "effort": "high",
                    "expected_generation": before.generation,
                },
            )
        case "test":
            response = await admin.post("/api/personal-ai/test")
        case "disconnect":
            response = await admin.post("/api/personal-ai/disconnect")
        case _:
            assert (await admin.post("/api/personal-ai/connect")).status_code == 200
            response = await admin.get(
                "/api/personal-ai/callback", params={"code": "code", "state": "test"}
            )
    assert response.status_code == 200, response.text
    for client, url, run_id in asked:
        run = await turn(client, url)
        assert (run["status"], run["error"]) == ("cancelled", STOP_REASONS[action])
        assert (ADMIN, "ai.turn_stopped", run_id) in await audit_of(config)
        await ask(client, "evidence_search")
    assert connection.calls == 0


async def test_a_provider_limit_pauses_organisation_ai_for_everyone(
    imported: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = imported
    first_url, first_id = await ask(clients["reviewer"])
    second_url, second_id = await ask(clients["investigator"])
    connection.behavior = "provider_quota"
    await run_worker(config, once=True)
    first = await turn(clients["reviewer"], first_url)
    assert first["status"] == "failed"
    assert "subscription_sharing_usage_limit_exceeded" in first["error"]
    second = await turn(clients["investigator"], second_url)
    reason = pause_reason("subscription_sharing_usage_limit_exceeded")
    assert (second["status"], second["error"]) == ("cancelled", reason)
    assert ("provider", "ai.turn_stopped", second_id) in await audit_of(config)
    paused = (await clients["investigator"].get("/api/personal-ai/status")).json()
    assert (paused["ready"], paused["paused_reason"]) == (
        False,
        "subscription_sharing_usage_limit_exceeded",
    )
    assert paused["paused_at"] is not None
    assert connection.calls == 1
    events = (await clients["admin"].get("/api/personal-ai/admin/events")).json()
    assert [event["action"] for event in reversed(events)] == ["paused", "turns.stopped"]

    async def passed(*, guard: Callable[[], Awaitable[None]] | None = None) -> PersonalStatus:
        connection.ready, connection.paused_reason = True, None
        return await connection.status()

    monkeypatch.setattr(connection, "test", passed, raising=False)
    assert (await clients["admin"].post("/api/personal-ai/test")).status_code == 200
    resumed = (await clients["investigator"].get("/api/personal-ai/status")).json()
    assert (resumed["ready"], resumed["paused_reason"]) == (True, None)


@pytest.mark.parametrize("action", ["model", "effort"])
async def test_questions_stop_before_the_connection_changes(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    config, clients = org
    url, job_id = await ask(clients["investigator"])
    patch_connection(connection, monkeypatch)
    name = "select_model" if action == "model" else "select_effort"
    change = getattr(connection, name)
    seen: list[str] = []

    async def observed(*args: Any) -> PersonalStatus:
        seen.append((await stored(config, job_id)).status)
        return await change(*args)

    monkeypatch.setattr(connection, name, observed, raising=False)
    before = await connection.status()
    payload = (
        {"model": "other-model"}
        if action == "model"
        else {"model": "test-model", "effort": "high", "expected_generation": before.generation}
    )
    response = await clients["admin"].post(f"/api/personal-ai/{action}", json=payload)
    assert response.status_code == 200, response.text
    assert seen == ["cancelled"]
    run = await turn(clients["investigator"], url)
    assert (run["status"], run["error"]) == ("cancelled", STOP_REASONS[action])


async def test_a_provider_error_after_another_change_pauses_nothing(
    imported: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = imported
    first_url, _ = await ask(clients["investigator"])
    second_url, _ = await ask(clients["reviewer"])
    connection.behavior = "provider_quota"

    async def superseded(*_: object) -> PersonalStatus:
        return await connection.status()

    monkeypatch.setattr(connection, "invalidate", superseded, raising=False)
    await run_worker(config, once=True)
    first = await turn(clients["investigator"], first_url)
    assert first["status"] == "failed"
    assert "subscription_sharing_usage_limit_exceeded" in first["error"]
    assert (await turn(clients["reviewer"], second_url))["status"] == "queued"
    assert (await clients["admin"].get("/api/personal-ai/admin/events")).json() == []


async def test_one_allowance_is_shared_by_every_identity(
    settings: Settings, connection: TestConnection
) -> None:
    config = organisation(settings, daily_model_calls=3)
    async with people(config) as clients:
        await seed(clients["reviewer"], config)
        await grant(config, INVESTIGATOR, "investigator")
        first, _ = await ask(clients["investigator"])
        await run_worker(config, once=True)
        assert (await turn(clients["investigator"], first))["status"] == "completed"
        connection.calls = 0
        second, _ = await ask(clients["reviewer"])
        await run_worker(config, once=True)
        run = await turn(clients["reviewer"], second)
        assert run["status"] == "failed" and "allowance exhausted" in run["error"]
        assert connection.calls == 1
        status = (await clients["investigator"].get("/api/personal-ai/status")).json()
        assert (status["allowance_used"], status["allowance_limit"]) == (3, 3)


def test_supabase_sign_in_is_refused_for_organisation_ai() -> None:
    settings = Settings(auth_mode="supabase")
    for gate in (require_ai_admin, require_ai_member):
        with pytest.raises(HTTPException) as error:
            gate(settings, Identity(id="local-developer"))
        assert error.value.status_code == 403


async def test_every_organisation_ai_route_carries_its_gate(settings: Settings) -> None:
    app = create_app(organisation(settings))
    gates: dict[str, set[str]] = {}
    routes = [("", route) for route in app.routes]
    while routes:
        prefix, route = routes.pop()
        included = getattr(route, "original_router", None)
        if included is not None:
            # An included router keeps its routes' own paths; the include adds its prefix.
            nested = prefix + route.include_context.prefix
            routes.extend((nested, child) for child in included.routes)
        path = prefix + getattr(route, "path", "")
        if isinstance(route, APIRoute) and path.startswith("/api/personal-ai"):
            names: set[str] = set()
            pending = list(route.dependant.dependencies)
            while pending:
                dependency = pending.pop()
                pending.extend(dependency.dependencies)
                if dependency.call is not None:
                    names.add(getattr(dependency.call, "__name__", ""))
            gates[path] = names & {"admin", "member"}
    expected = {
        "/api/personal-ai/status": {"member"},
        "/api/personal-ai/callback": set(),
        **{path: {"admin"} for _, path, _ in ADMIN_ONLY},
    }
    assert gates == expected
