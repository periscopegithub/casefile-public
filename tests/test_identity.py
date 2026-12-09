from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Final

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError
from qa_graph import load_qa_graph

from harbor import approval, org_rows
from harbor.auth import Identity, require_member
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.jobs import claim_job
from harbor.main import create_app
from harbor.org_rules import ACCOUNT_NOT_SET_UP, NO_TEAM
from harbor.personal_gate import require_ai_admin, require_ai_member
from harbor.store import load_workspace
from harbor.worker import process_job

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
ASYNC_CLIENT: Final = httpx.AsyncClient  # the real class, before a test patches harbor.auth's
SUPABASE_URL: Final = "https://auth.example.invalid"
SUPABASE_SUBJECT: Final = "4f6b2c1e-9d3a-4b8e-a7c5-0e1f2d3c4b5a"
CONFIRMED: Final = "2026-11-01T00:00:00Z"
DEVELOPMENT: Final = "test-development-token-never-use-in-production"
FIRST: Final = "first-development-token-for-identity-tests"
SECOND: Final = "second-development-token-for-identity-tests"
NOBODY: Final = "nobody-development-token-for-tests-only"
KIM: Final = "kim-development-token-for-tests-only"
IDENTITIES_REFUSED: Final = "Development identities need distinct, unreserved staff ids"
ANA_SESSION: Final = {
    "user": {"staff_id": "ana", "display_name": "Ana", "is_admin": False},
    "team": {"id": "T0003", "label": "Intel unit Singapore APAC (T0003)", "function": "read"},
    "ai_admin": False,
}
DEVELOPER_SESSION: Final = {
    "user": {"staff_id": "local-developer", "display_name": "Local developer", "is_admin": True},
    "team": {
        "id": "T0001",
        "label": "Head office Global Global (T0001)",
        "function": "read_approve",
    },
    "ai_admin": True,
}
SEARCH: Final = {"question": "Who owns account 001?", "mode": "evidence_search"}


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def supabase_user(email: str, *, confirmed: str | None = CONFIRMED) -> dict[str, object]:
    return {"id": SUPABASE_SUBJECT, "email": email, "email_confirmed_at": confirmed}


@asynccontextmanager
async def signed_in(config: Settings, token: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(config)
    async with app.router.lifespan_context(app):
        async with ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=bearer(token),
        ) as client:
            yield client


@asynccontextmanager
async def supabase_sign_in(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    users_by_token: Mapping[str, Mapping[str, object]],
) -> AsyncIterator[httpx.AsyncClient]:
    config = settings.model_copy(
        update={
            "auth_mode": "supabase",
            "supabase_url": SUPABASE_URL,
            "supabase_publishable_key": "test-publishable-key",
        }
    )

    def upstream(incoming: httpx.Request) -> httpx.Response:
        assert str(incoming.url) == SUPABASE_URL + "/auth/v1/user"
        body = users_by_token.get(incoming.headers["authorization"].removeprefix("Bearer "))
        if body is None:
            return httpx.Response(401, json={"msg": "invalid JWT"})
        return httpx.Response(200, json=dict(body))

    def auth_client(*, timeout: float, follow_redirects: bool) -> httpx.AsyncClient:
        return ASYNC_CLIENT(
            transport=httpx.MockTransport(upstream),
            timeout=timeout,
            follow_redirects=follow_redirects,
        )

    app = create_app(config)
    async with app.router.lifespan_context(app):
        async with ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            monkeypatch.setattr("harbor.auth.httpx.AsyncClient", auth_client)
            yield client


def configured(**extra: object) -> Settings:
    return Settings.model_validate(
        {"auth_mode": "development", "development_token": DEVELOPMENT, **extra}
    )


async def audit_of(settings: Settings, target_id: str) -> list[tuple[str, str]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            workspace = await load_workspace(session)
    finally:
        await database.close()
    return [
        (event.actor, event.operation) for event in workspace.audit if event.target_id == target_id
    ]


async def refused_member(
    settings: Settings, staff_id: str, *, needs_team: bool = True
) -> tuple[int, object]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            with pytest.raises(HTTPException) as refused:
                await require_member(session, Identity(id=staff_id), needs_team=needs_team)
    finally:
        await database.close()
    return refused.value.status_code, refused.value.detail


async def test_a_development_token_signs_in_as_its_staff_id(
    client_as: Clients, client: httpx.AsyncClient
) -> None:
    # Given the D16 users' development tokens and the shared development token
    # When each reads its session
    sessions = {
        staff_id: await client_as(staff_id).get("/api/session")
        for staff_id in org_fixture.D16_STAFF_IDS
        if staff_id != "ida"
    }
    shared = await client.get("/api/session")

    # Then each token signs in as the staff id it names
    for staff_id, response in sessions.items():
        assert response.status_code == 200, response.text
        assert response.json()["user"]["staff_id"] == staff_id
    assert shared.status_code == 200, shared.text
    assert shared.json()["user"]["staff_id"] == "local-developer"


async def test_the_session_reports_the_user_their_team_and_ai_admin(client_as: Clients) -> None:
    # Given ana in T0003 and local-developer, the default AI administrator, in T0001
    # When each reads its session
    ana = await client_as("ana").get("/api/session")
    developer = await client_as("local-developer").get("/api/session")

    # Then each session names the user, their Team with its label and raw function, and whether
    # they administer the Organisation AI
    assert ana.status_code == 200, ana.text
    assert ana.json() == ANA_SESSION
    assert developer.status_code == 200, developer.text
    assert developer.json() == DEVELOPER_SESSION


async def test_a_user_without_a_team_reads_its_session_and_nothing_else(
    client_as: Clients,
) -> None:
    # Given zoe, an active system admin without a Team
    zoe = client_as("zoe")

    # When she reads her session, the objects and the workspace
    session = await zoe.get("/api/session")
    objects = await zoe.get("/api/objects", params={"limit": 25})
    workspace = await zoe.get("/api/workspace")

    # Then the session answers with no Team, and everything else asks for a Team
    assert session.status_code == 200, session.text
    assert session.json() == {
        "user": {"staff_id": "zoe", "display_name": "Zoe", "is_admin": True},
        "team": None,
        "ai_admin": False,
    }
    for refused in (objects, workspace):
        assert refused.status_code == 403, refused.text
        assert refused.json() == {"detail": NO_TEAM}


async def test_an_inactive_user_gets_the_account_sentence_everywhere(client_as: Clients) -> None:
    # Given ida, an inactive user in T0003
    # When she reads her session, the objects and the workspace
    responses = [
        await client_as("ida").get(path)
        for path in ("/api/session", "/api/objects", "/api/workspace")
    ]

    # Then each is refused with the account sentence
    for response in responses:
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": ACCOUNT_NOT_SET_UP}


async def test_a_configured_token_without_a_user_gets_the_account_sentence(
    settings: Settings, org: org_fixture.Org
) -> None:
    # Given a development token configured for "nobody", who has no users row
    config = org_fixture.development_settings(settings, extra={"nobody": NOBODY})

    # When nobody reads the session and the objects
    async with signed_in(config, NOBODY) as nobody:
        responses = [await nobody.get(path) for path in ("/api/session", "/api/objects")]

    # Then both are refused with the account sentence
    for response in responses:
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": ACCOUNT_NOT_SET_UP}


async def test_supabase_sign_in_maps_a_confirmed_email_to_its_staff_id(
    settings: Settings, org: org_fixture.Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given Supabase sign-in, whose user has ana's e-mail, confirmed, in another case
    users = {"ana-access-token": supabase_user("Ana@Example.org")}

    # When that user reads the session and the objects
    async with supabase_sign_in(settings, monkeypatch, users) as client:
        session = await client.get("/api/session", headers=bearer("ana-access-token"))
        objects = await client.get("/api/objects", headers=bearer("ana-access-token"))

    # Then they are signed in as ana, by staff id
    assert session.status_code == 200, session.text
    assert session.json() == ANA_SESSION
    assert objects.status_code == 200, objects.text


async def test_supabase_sign_in_refuses_an_unknown_email(
    settings: Settings, org: org_fixture.Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a confirmed Supabase user whose e-mail no user signs in with
    users = {"stranger-token": supabase_user("stranger@example.org")}

    # When they read the session and the objects
    async with supabase_sign_in(settings, monkeypatch, users) as client:
        responses = [
            await client.get(path, headers=bearer("stranger-token"))
            for path in ("/api/session", "/api/objects")
        ]

    # Then both are refused with the account sentence
    for response in responses:
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": ACCOUNT_NOT_SET_UP}


async def test_supabase_sign_in_refuses_an_unconfirmed_email(
    settings: Settings, org: org_fixture.Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given Supabase users with ana's e-mail but no confirmation (null, absent or empty), and
    # confirmed users without an e-mail
    users = {
        "null": supabase_user("ana@example.org", confirmed=None),
        "absent": {"id": SUPABASE_SUBJECT, "email": "ana@example.org"},
        "empty": supabase_user("ana@example.org", confirmed=""),
        "no-email": {"id": SUPABASE_SUBJECT, "email_confirmed_at": CONFIRMED},
        "blank-email": supabase_user("   "),
    }

    # When each reads the session
    async with supabase_sign_in(settings, monkeypatch, users) as client:
        responses = {
            token: await client.get("/api/session", headers=bearer(token)) for token in users
        }

    # Then each is refused with the account sentence
    for token, response in responses.items():
        assert (response.status_code, response.json()) == (
            403,
            {"detail": ACCOUNT_NOT_SET_UP},
        ), token


async def test_supabase_sign_in_refuses_an_inactive_user(
    settings: Settings, org: org_fixture.Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a confirmed Supabase user with the e-mail of ida, who is inactive
    users = {"ida-access-token": supabase_user("ida@example.org")}

    # When she reads the session and the objects
    async with supabase_sign_in(settings, monkeypatch, users) as client:
        responses = [
            await client.get(path, headers=bearer("ida-access-token"))
            for path in ("/api/session", "/api/objects")
        ]

    # Then both are refused with the account sentence
    for response in responses:
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": ACCOUNT_NOT_SET_UP}


async def test_stored_actor_ids_are_staff_ids_under_supabase_sign_in(
    settings: Settings, org: org_fixture.Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given ana signed in through Supabase, whose auth user id is not her staff id
    users = {"ana-access-token": supabase_user("ana@example.org")}

    # When she adds a note
    async with supabase_sign_in(settings, monkeypatch, users) as client:
        note = await client.post(
            "/api/notes", json={"body": "Checked the manifest"}, headers=bearer("ana-access-token")
        )

    # Then the note's author and the audit actor are her staff id, never the Supabase id
    assert note.status_code == 200, note.text
    assert note.json()["author"] == "ana"
    assert await audit_of(settings, note.json()["id"]) == [("ana", "note.created")]
    assert SUPABASE_SUBJECT not in note.text


async def test_a_member_carries_its_team_function_and_capability(
    settings: Settings, org: org_fixture.Org
) -> None:
    # Given the D16 org
    database = Database(settings)
    try:
        async with database.sessions() as session:
            # When each member with a Team is resolved, and zoe without needing a Team
            members = {
                staff_id: await require_member(session, Identity(id=staff_id))
                for staff_id in ("ana", "vic", "ben", "cara", "gil", "hal", "local-developer")
            }
            zoe = await require_member(session, Identity(id="zoe"), needs_team=False)
    finally:
        await database.close()

    # Then each member carries its Team's function, and only approve-capable Teams approve
    assert {staff_id: member.function for staff_id, member in members.items()} == {
        "ana": "read",
        "vic": "read",
        "ben": "read_approve",
        "cara": "read_approve",
        "gil": "global_approver",
        "hal": "global_approver",
        "local-developer": "read_approve",
    }
    assert {staff_id for staff_id, member in members.items() if approval.capable(member)} == {
        "ben",
        "cara",
        "gil",
        "hal",
        "local-developer",
    }
    assert all(approval.require_proposer(member) is member for member in members.values())

    # And zoe, without a Team, has no function and the proposer check refuses her
    assert (zoe.team, zoe.function, zoe.is_admin) == (None, None, True)
    assert not approval.capable(zoe)
    with pytest.raises(HTTPException) as refused:
        approval.require_proposer(zoe)
    assert (refused.value.status_code, refused.value.detail) == (403, NO_TEAM)

    # And zoe needs a Team everywhere else, while inactive ida is refused either way
    assert await refused_member(settings, "zoe") == (403, NO_TEAM)
    assert await refused_member(settings, "ida") == (403, ACCOUNT_NOT_SET_UP)
    assert await refused_member(settings, "ida", needs_team=False) == (403, ACCOUNT_NOT_SET_UP)


async def test_a_member_reads_the_d7_set_of_its_team(
    settings: Settings, org: org_fixture.Org
) -> None:
    # Given the D16 org
    # When ana and vic are resolved
    database = Database(settings)
    try:
        async with database.sessions() as session:
            ana = await require_member(session, Identity(id="ana"))
            vic = await require_member(session, Identity(id="vic"))
    finally:
        await database.close()

    # Then each reads its own Team's source and that Team's grants
    assert ana.readable == frozenset({"T0003", "seed-cnb-surveillance", "seed-spf"})
    assert vic.readable == frozenset({"T0004", "seed-mas-tip-off"})
    assert ana.readable == org.users["ana"].readable

    # And the member carries its staff id, stored e-mail, name, Team and function
    assert isinstance(ana, Identity)
    assert (ana.id, ana.staff_id, ana.email, ana.by_email) == (
        "ana",
        "ana",
        "ana@example.org",
        False,
    )
    assert (ana.display_name, ana.is_admin) == ("Ana", False)
    assert (ana.team, ana.function) == (org.tree.nodes["T0003"], "read")


async def test_a_worker_stops_the_job_of_a_user_who_lost_their_team(
    settings: Settings, client_as: Clients
) -> None:
    # Given the QA graph, and evidence searches queued by ana and by ben
    await load_qa_graph(settings)
    queued: dict[str, str] = {}
    for staff_id in ("ana", "ben"):
        run = await client_as(staff_id).post("/api/runs", json=SEARCH)
        assert run.status_code == 202, run.text
        queued[staff_id] = run.json()["id"]

    # When ana loses her Team and ben is deactivated, and then the worker runs both jobs
    await org_fixture.revoke(settings, "ana")
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.deactivate(session, "ben")
        for _ in queued:
            job = await claim_job(database.sessions, settings)
            assert job is not None
            await process_job(database, settings, job)
        async with database.sessions() as session:
            jobs = {
                staff_id: await session.get(JobRow, job_id) for staff_id, job_id in queued.items()
            }
    finally:
        await database.close()

    # Then each job fails with the sentence its user now gets
    assert {
        staff_id: (job.status, job.error) for staff_id, job in jobs.items() if job is not None
    } == {
        "ana": ("failed", f"403: {NO_TEAM}"),
        "ben": ("failed", f"403: {ACCOUNT_NOT_SET_UP}"),
    }


async def test_the_client_never_chooses_the_staff_id(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana, who names cara in a header and in the query
    # When she adds a note
    note = await client_as("ana").post(
        "/api/notes",
        params={"staff_id": "cara", "user_id": "cara"},
        headers={"X-Staff-Id": "cara", "X-User-Id": "cara"},
        json={"body": "Seen at the harbour"},
    )

    # Then the note and its audit event name ana, whose token signed the request
    assert note.status_code == 200, note.text
    assert note.json()["author"] == "ana"
    assert await audit_of(settings, note.json()["id"]) == [("ana", "note.created")]


def test_development_user_ids_follow_the_staff_id_pattern() -> None:
    # Given development identities with an uppercase staff id
    # When the settings load, then the id is accepted as given
    accepted = configured(
        development_users={"Ana": FIRST}, ai_admin_ids="Ana", personal_owner_id="Ana"
    )
    assert set(accepted.development_users) == {"Ana"}
    assert accepted.ai_administrators == ("Ana",)

    # When ids repeat ignoring case, take local-developer's or a system actor's name, or break
    # the staff id pattern, then the settings refuse to load
    refused = [
        {"development_users": {"ana": FIRST, "ANA": SECOND}},
        {"development_users": {"LOCAL-DEVELOPER": FIRST}},
        {"development_users": {"System": FIRST}},
        {"development_users": {"bad id": FIRST}},
        {"ai_admin_ids": "system"},
        {"personal_owner_id": "bad id"},
        {"personal_owner_id": "Operator"},
    ]
    for extra in refused:
        try:
            configured(**extra)
        except ValidationError as error:
            assert IDENTITIES_REFUSED in str(error), extra
        else:
            pytest.fail(f"the settings accepted {extra}")


async def test_a_development_token_signs_in_only_as_the_exact_staff_id_it_names(
    settings: Settings,
) -> None:
    # Given a stored user Kim in T0001
    await org_fixture.member(settings, "Kim", "reviewer")

    # When the development key "kim" signs in
    lower = settings.model_copy(update={"development_users": {"kim": SecretStr(KIM)}})
    async with signed_in(lower, KIM) as client:
        refused = await client.get("/api/session")

    # Then it is not Kim: the account is not set up
    assert refused.status_code == 403, refused.text
    assert refused.json() == {"detail": ACCOUNT_NOT_SET_UP}

    # When the key "Kim", also an AI administrator, signs in
    exact = settings.model_copy(
        update={"development_users": {"Kim": SecretStr(KIM)}, "ai_admin_ids": "Kim"}
    )
    async with signed_in(exact, KIM) as client:
        signed = await client.get("/api/session")

    # Then it is Kim, and the session reports the AI administration
    assert signed.status_code == 200, signed.text
    assert (signed.json()["user"]["staff_id"], signed.json()["ai_admin"]) == ("Kim", True)

    # And the AI gates accept the member that require_member resolves for that identity
    database = Database(exact)
    try:
        async with database.sessions() as session:
            kim = await require_member(session, Identity(id="Kim"))
    finally:
        await database.close()
    require_ai_admin(exact, kim)
    require_ai_member(exact, kim)


async def test_a_member_lookup_in_an_open_session_sees_a_revocation_committed_meanwhile(
    settings: Settings, org: org_fixture.Org
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as reader:
            # Given transaction A, which has resolved ana in T0003 and, like code that ran earlier
            # in the same session, holds her users row as an ORM entity
            first = await require_member(reader, Identity(id="ana"))
            held = await reader.get(org_rows.UserRow, "ana")
            assert held is not None and held.team_id == "T0003"

            # When transaction B takes ana's Team away and commits
            async with database.sessions.begin() as writer:
                await org_fixture.revoke_member(writer, "ana")

            # Then A's next lookups, plain and locked, see the revocation
            refusals = []
            for lock in (False, True):
                with pytest.raises(HTTPException) as refused:
                    await require_member(reader, Identity(id="ana"), lock=lock)
                refusals.append((refused.value.status_code, refused.value.detail))
    finally:
        await database.close()

    assert first.team is not None and first.team.id == "T0003"
    assert refusals == [(403, NO_TEAM), (403, NO_TEAM)]
