import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import org_fixture
import pytest
from admin_test_support import AdminHarness
from fastapi import FastAPI, HTTPException
from test_objects import seed
from test_personal_workflow import TestConnection
from test_plugin_eligibility_cache import release_settings
from test_preproduction_gate import ADMIN, MEMBER, SECRET, preproduction
from test_preproduction_http import on_test_schema

from harbor import org_store
from harbor.admin_test_routes import create_admin_test_router
from harbor.ai_events import recent
from harbor.analytical_state import authorized_workspace
from harbor.assistant.composition import assistant_for
from harbor.assistant.seams import PERSONAL_CONNECTION
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.jobs import claim_job
from harbor.main import create_app
from harbor.org_rules import ACCOUNT_NOT_SET_UP, NO_TEAM
from harbor.personal_auth import PersonalConnection
from harbor.personal_routes import create_personal_router
from harbor.worker import process_job

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio

ASYNC_CLIENT: Final = httpx.AsyncClient  # the real class, before a test patches harbor.auth's
STAFF_ID: Final = "padmin"
EMAIL: Final = "padmin@example.org"
SESSION: Final = "supabase-session-for-tests-only"
AI_ADMINS_ONLY: Final = "Organisation AI settings are limited to AI administrators"


def preproduction_ai(settings: Settings, tmp_path: Path, profile: str) -> Settings:
    remote = on_test_schema(preproduction(tmp_path, deployment_profile=profile), settings)
    return release_settings(remote, tmp_path).model_copy(
        update={"deployment_profile": profile, "personal_ai_enabled": True}
    )


def sign_in_as(
    monkeypatch: pytest.MonkeyPatch, config: Settings, subject: str, email: str = EMAIL
) -> list[str]:
    checks: list[str] = []

    def upstream(incoming: httpx.Request) -> httpx.Response:
        assert str(incoming.url) == config.supabase_url + "/auth/v1/user"
        assert incoming.headers["authorization"] == f"Bearer {SESSION}"
        checks.append(subject)
        confirmed = "2026-11-01T00:00:00Z"
        return httpx.Response(
            200, json={"id": subject, "email": email, "email_confirmed_at": confirmed}
        )

    def auth_client(**options: Any) -> httpx.AsyncClient:
        return ASYNC_CLIENT(transport=httpx.MockTransport(upstream), **options)

    monkeypatch.setattr("harbor.auth.httpx.AsyncClient", auth_client)
    return checks


async def add_padmin(settings: Settings, *, team_id: str | None = "T0001") -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_store.create_user(
                session,
                "local-developer",
                staff_id=STAFF_ID,
                display_name="Padmin",
                sign_in_email=EMAIL,
                team_id=team_id,
            )
    finally:
        await database.close()


def ai_client(harness: AdminHarness, config: Settings) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(create_personal_router(harness.database, config, harness.env.manager))
    app.include_router(create_admin_test_router(harness.database, config, harness.env.manager))
    if config.deployment_profile == "preproduction":
        base_url = "http://127.0.0.1:61800"
        headers = {"Origin": config.preproduction_origin, "X-Origin-Secret": SECRET}
    else:
        base_url = config.preproduction_console_origin
        headers = {"Origin": base_url}
    return ASYNC_CLIENT(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
        base_url=base_url,
        headers={**headers, "Authorization": f"Bearer {SESSION}"},
    )


@pytest.mark.parametrize("profile", ["preproduction", "preproduction_console"])
async def test_an_ai_administrator_queues_and_runs_a_connection_test_under_their_staff_id(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, profile: str
) -> None:
    # Given the listed AI administrator's Supabase subject, whose confirmed e-mail belongs to
    # padmin, an active user in T0001
    harness = admin_harness
    config = preproduction_ai(harness.settings, tmp_path, profile)
    await add_padmin(config)
    sign_in_as(monkeypatch, config, ADMIN)
    generation = (await harness.env.manager.status()).generation

    # When padmin starts a connection test, and the pre-production worker runs it
    async with ai_client(harness, config) as client:
        started = await client.post(
            "/api/personal-ai/tests",
            json={"expected_generation": generation, "idempotency_key": str(uuid4())},
        )
    assert started.status_code == 202, started.text
    worker = config.model_copy(update={"deployment_profile": "preproduction"})
    claimed = await claim_job(harness.database.sessions, worker)
    assert claimed is not None
    await process_job(harness.database, worker, claimed)

    # Then the queue's and the worker's AI gates compared the subject: the test is padmin's,
    # it completed, and the model was called once
    async with harness.database.sessions() as session:
        job = await session.get(JobRow, started.json()["id"])
    assert job is not None
    assert (job.user_id, job.status, job.error) == (STAFF_ID, "completed", None)
    assert harness.dispatches() == 1


async def test_a_console_ai_administrator_connects_and_the_activity_names_their_staff_id(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given the connection console and the listed AI administrator's subject, whose confirmed
    # e-mail belongs to padmin, an active user in T0001
    harness = admin_harness
    config = preproduction_ai(harness.settings, tmp_path, "preproduction_console")
    await add_padmin(config)
    checks = sign_in_as(monkeypatch, config, ADMIN)
    before = (await harness.env.manager.status()).generation

    # When padmin starts Connect, and the provider calls back with the state it bound
    async with ai_client(harness, config) as client:
        started = await client.post("/api/personal-ai/connect")
        assert started.status_code == 200, started.text
        assert checks == [ADMIN]
        query = parse_qs(urlsplit(started.json()["authorize_url"]).query)
        harness.env.nonce = query["nonce"][0]
        callback = await client.get(
            "/api/personal-ai/callback",
            params={"code": "code-secret", "state": query["state"][0], "client_id": "oaiapp_test"},
        )

    # Then the callback's AI gates compared the subject and the new connection was installed, and
    # the activity names padmin's staff id
    assert callback.status_code == 200, callback.text
    assert "Connected. Return to Ontograph" in callback.text
    assert "<h1>Ontograph Organisation AI</h1>" in callback.text and "Casefile" not in callback.text
    after = await harness.env.manager.status()
    assert after.connected and after.generation != before
    events = await recent(harness.database)
    assert [(event.action, event.actor) for event in reversed(events)] == [
        ("connect.started", STAFF_ID),
        ("connect.completed", STAFF_ID),
    ]


@pytest.mark.parametrize(
    "subject,team_id,administrators,sentence",
    [
        (ADMIN, None, (ADMIN,), NO_TEAM),
        (MEMBER, "T0001", (ADMIN, STAFF_ID), AI_ADMINS_ONLY),
    ],
    ids=["without-a-team", "staff-id-listed-subject-not"],
)
async def test_pre_production_ai_routes_check_d6_then_compare_the_subject(
    admin_harness: AdminHarness,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    subject: str,
    team_id: str | None,
    administrators: tuple[str, ...],
    sentence: str,
) -> None:
    # Given padmin without a Team signed in as the listed subject, or padmin in T0001 signed in
    # as an admitted subject that is not listed, while the staff id itself is listed
    harness = admin_harness
    config = preproduction_ai(harness.settings, tmp_path, "preproduction").model_copy(
        update={"preproduction_admin_ids": administrators}
    )
    await add_padmin(config, team_id=team_id)
    sign_in_as(monkeypatch, config, subject)
    generation = (await harness.env.manager.status()).generation

    # When padmin reads the activity and starts a connection test
    async with ai_client(harness, config) as client:
        answers = [
            await client.get("/api/personal-ai/admin/events"),
            await client.post(
                "/api/personal-ai/tests",
                json={"expected_generation": generation, "idempotency_key": str(uuid4())},
            ),
        ]

    # Then D6 refuses a user without a Team, and the AI gate compares the subject, not the
    # staff id; nothing is queued
    assert [(r.status_code, r.json()) for r in answers] == [(403, {"detail": sentence})] * 2
    assert await claim_job(harness.database.sessions, config) is None


async def test_a_pre_production_subject_without_a_user_is_not_set_up(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given the listed AI administrator's subject, whose e-mail belongs to no user
    harness = admin_harness
    config = preproduction_ai(harness.settings, tmp_path, "preproduction")
    sign_in_as(monkeypatch, config, ADMIN)

    # When it reads the status and the activity
    async with ai_client(harness, config) as client:
        answers = [
            await client.get("/api/personal-ai/status"),
            await client.get("/api/personal-ai/admin/events"),
        ]

    # Then both answer D6's account sentence
    assert [(r.status_code, r.json()) for r in answers] == [
        (403, {"detail": ACCOUNT_NOT_SET_UP})
    ] * 2


ANA_EMAIL: Final = "ana@example.org"
NOT_ADMITTED: Final = "This identity is not admitted to pre-production"


@dataclass(frozen=True, slots=True)
class Copilot:
    config: Settings
    database: Database
    client: httpx.AsyncClient
    connection: TestConnection


@asynccontextmanager
async def copilot_as_ana(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[Copilot]:
    """The pre-production app, with staff id ana signed in as the admitted subject MEMBER (U1)."""
    config = preproduction_ai(settings, tmp_path, "preproduction")
    connection = TestConnection()  # built before sign_in_as patches httpx.AsyncClient
    monkeypatch.setattr("harbor.assistant.models.PersonalConnection", lambda *_: connection)
    # The scenario is seeded locally, into the same schema and data folder.
    local = settings.model_copy(update={"data_dir": config.data_dir})
    local_app = create_app(local)
    async with (
        local_app.router.lifespan_context(local_app),
        ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=local_app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {local.development_token.get_secret_value()}"},
        ) as seeding,
    ):
        await seed(seeding, local)
    database = Database(config)
    async with database.sessions.begin() as session:
        team = await org_fixture.team_of(session, "local-developer")
        await org_store.create_user(
            session,
            "local-developer",
            staff_id="ana",
            display_name="Ana",
            sign_in_email=ANA_EMAIL,
            team_id=team,
        )
    sign_in_as(monkeypatch, config, MEMBER, ANA_EMAIL)
    app = create_app(config)
    try:
        async with (
            app.router.lifespan_context(app),
            ASYNC_CLIENT(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1:61800",
                headers={
                    "Origin": config.preproduction_origin,
                    "X-Origin-Secret": SECRET,
                    "X-Casefile-Release": config.preproduction_release_id,
                    "Authorization": f"Bearer {SESSION}",
                },
            ) as client,
        ):
            yield Copilot(config, database, client, connection)
    finally:
        await connection.http_client.aclose()
        await database.close()


async def ask(client: httpx.AsyncClient) -> tuple[str, str]:
    created = await client.post("/api/conversations", json={})
    assert created.status_code == 201, created.text
    url = f"/api/conversations/{created.json()['id']}"
    sent = await client.post(
        url + "/turns",
        json={
            "question": "What does the source state?",
            "mode": "personal",
            "request_id": str(uuid4()),
            "selected_ids": [],
        },
    )
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


async def stored(database: Database, job_id: str) -> JobRow:
    async with database.sessions() as session:
        job = await session.get(JobRow, job_id)
    assert job is not None
    return job


async def test_a_pre_production_member_reaches_the_copilot_through_her_signed_subject(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given staff id ana signed in as the admitted subject U1, and a scripted provider
    async with copilot_as_ana(settings, monkeypatch, tmp_path) as copilot:
        client = copilot.client

        # When she asks the co-pilot a question
        url, turn_id = await ask(client)

        # Then the turn is queued under her staff id, pinned to her subject
        queued = await stored(copilot.database, turn_id)
        assert (queued.user_id, queued.status) == ("ana", "queued")
        assert json.loads(queued.payload_json)["signed_id"] == MEMBER
        print(f"queued: 202 user_id={queued.user_id} signed_id={MEMBER}")

        # When the pre-production worker runs it once
        claimed = await claim_job(copilot.database.sessions, copilot.config)
        assert claimed is not None
        await process_job(copilot.database, copilot.config, claimed)

        # Then it completed with cited references, the payload still pins the subject, and the
        # provider was called for the tool step and the answer
        done = await stored(copilot.database, turn_id)
        assert (done.status, done.error) == ("completed", None)
        assert json.loads(done.payload_json)["signed_id"] == MEMBER
        assert copilot.connection.calls == 2
        detail = await client.get(url)
        assert detail.status_code == 200, detail.text
        run = detail.json()["turns"][0]["run"]
        assert run["status"] == "completed"
        references = run["analytical_result"]["references"]
        assert references and references[0]["kind"] == "evidence"
        # The client contract is unchanged: the turn does not echo the subject
        assert "signed_id" not in run
        print(
            f"completed: status={run['status']} references="
            f"{[(r['kind'], r.get('evidence_id') or r['id']) for r in references]}"
            f" signed_id={json.loads(done.payload_json)['signed_id']}"
        )

        # And every other co-pilot route passes the gate too
        answers = {
            "search": await client.get("/api/conversations/search", params={"q": "source"}),
            "trace": await client.get(f"{url}/turns/{turn_id}/trace"),
            "cancel": await client.post(f"{url}/turns/{turn_id}/cancel"),
        }
        assert {name: r.status_code for name, r in answers.items()} == {
            "search": 200,
            "trace": 200,
            "cancel": 200,
        }, {name: r.text for name, r in answers.items()}


async def test_a_job_pinned_to_a_subject_no_longer_admitted_is_refused_before_any_dispatch(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given a co-pilot turn ana queued as U1
    async with copilot_as_ana(settings, monkeypatch, tmp_path) as copilot:
        _, turn_id = await ask(copilot.client)
        claimed = await claim_job(copilot.database.sessions, copilot.config)
        assert claimed is not None

        # When U1 is no longer admitted by the time the worker runs it
        worker = copilot.config.model_copy(update={"preproduction_user_ids": (ADMIN,)})

        # Then the worker's gate refuses the pinned subject
        async with copilot.database.sessions() as session:
            with pytest.raises(HTTPException) as refused:
                await authorized_workspace(session, worker, claimed)
        assert (refused.value.status_code, refused.value.detail) == (403, NOT_ADMITTED)

        # And the job fails as every refused turn does, and the provider was never called
        await process_job(copilot.database, worker, claimed)
        failed = await stored(copilot.database, turn_id)
        assert (failed.status, failed.error) == (
            "failed",
            "Response or sources could not be validated; no automatic retry",
        )
        assert copilot.connection.calls == 0
        print(f"gate: {refused.value.status_code} {refused.value.detail!r}")
        print(f"refused: status={failed.status} error={failed.error!r} provider calls=0")


async def test_pre_production_keeps_hosted_ai_off_and_the_public_oauth_routes_unmounted(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given the pre-production app, with ana signed in as U1
    async with copilot_as_ana(settings, monkeypatch, tmp_path) as copilot:
        client = copilot.client

        # Then hosted AI stays unavailable, and Connect and its callback are not served
        assert copilot.config.ai_available is False
        public = await client.get("/api/config")
        assert public.status_code == 200 and public.json()["ai_available"] is False
        connect = await client.post("/api/personal-ai/connect")
        callback = await client.get("/api/personal-ai/callback", params={"code": "c", "state": "s"})
        assert (connect.status_code, callback.status_code) == (404, 404)


def test_the_console_saves_the_credential_under_the_account_the_chat_worker_loads(
    tmp_path: Path,
) -> None:
    # Given the console and the worker of one pre-production release, sharing its data folder
    console = preproduction(tmp_path, deployment_profile="preproduction_console")
    worker = preproduction(tmp_path)

    def account(config: Settings) -> str:
        assistant = assistant_for(config)
        connect = assistant.ctx.find(PERSONAL_CONNECTION)
        assert connect is not None
        effective = assistant.effective(config.model_copy(update={"personal_ai_enabled": True}))
        connection = connect(effective)
        assert isinstance(connection, PersonalConnection)
        return connection.repository.account

    # Then both name one Keychain account, which depends on the data folder and the owner, not
    # on whichever subject signed in
    directory = (tmp_path / "preproduction").resolve() / "personal-chatgpt"
    expected = sha256((str(directory) + "\0" + worker.personal_owner_id).encode()).hexdigest()
    assert account(console) == account(worker) == expected
