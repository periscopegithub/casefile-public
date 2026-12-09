"""Task 15: backups version 2 carry the org (Teams, users, sources, grants, admin events)."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from sqlalchemy import text
from test_approval_paths import ORGANIZATION, ok, propose, refused
from test_chat_backup import restore_settings as restore_settings
from trigger_support import activate_trigger, save_trigger

from harbor import org_store
from harbor.cli import initialize
from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.maintenance import MaintenanceError, export_backup, import_backup
from harbor.ontology_contracts import PropertyAssertion
from harbor.ontology_writes import Cause, add_assertions
from harbor.schemas import Hypothesis
from harbor.source_policy import payload_sources
from harbor.store import load_workspace, save_workspace
from harbor.trigger_engine import evaluate_triggers

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
ORG_SECTIONS: Final = ("teams", "users", "data_sources", "team_source_access", "admin_events")
ORG_TABLES: Final = {
    "teams": "id",
    "users": "staff_id",
    "data_sources": "id",
    "team_source_access": "team_id, source_id",
    "admin_events": "id",
}
NOT_ONTOGRAPH: Final = "This archive is not an Ontograph backup."
ORG_MALFORMED: Final = "Backup Teams must form one tree under an active root"
USERS_MALFORMED: Final = "Backup users need distinct, well-formed staff ids and e-mails"
LAST_ADMIN: Final = "At least one active system admin must remain."
SOURCES_MALFORMED: Final = "Backup data sources must be distinct and well formed"
GRANTS_MALFORMED: Final = "Backup grants must name backed-up Teams and data sources"
SOURCE_MISSING: Final = "A backed-up value names a data source the backup does not hold"
INCONSISTENT: Final = "Ontology history entry is inconsistent"
NOT_SET_UP: Final = "Your account isn't set up in Ontograph. Ask a system admin."
EXTRA_TOKENS: Final = {
    "adm2": "adm2-development-token-for-tests-only",
    "gone": "gone-development-token-for-tests-only",
}
WATCH: Final[dict[str, Any]] = {
    "id": "nationality_watch",
    "label": "Nationality watch",
    "watch": {"kind": "base", "types": ["person"]},
    "condition": {"kind": "property_changed", "properties": ["nationality"]},
    "effect": {"action": "create_task", "title": "Recheck the nationality", "parameters": {}},
}


async def write(settings: Settings, action: Callable[[Any], Any]) -> Any:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await action(session)
    finally:
        await database.close()


async def wider_org(session: Any) -> None:
    """D16 plus the users, Team, grant and source the round trip must keep (Checkpoint 2)."""
    actor = org_fixture.ACTOR
    await org_store.create_user(
        session,
        actor,
        staff_id="adm2",
        display_name="Admin two",
        sign_in_email="adm2@example.org",
        team_id="T0001",
        is_admin=True,
    )
    await org_store.create_user(
        session, actor, staff_id="gone", display_name="Gone", team_id=None, active=False
    )
    developer = await org_store.user_record(session, "local-developer")
    assert developer is not None
    await org_store.update_user(
        session, actor, "local-developer", expected_version=developer.version, active=False
    )
    created = await org_store.create_team(
        session,
        actor,
        parent_id="T0004",
        department="Closed desk",
        market="Singapore",
        region="APAC",
        function="read",
    )
    await org_store.remove_team(session, actor, created.node.id, expected_version=1)
    await org_fixture.grant_source(session, "T0004", "seed-ica")
    await org_fixture.register_source(session, "Harbour watch", readers=("T0003",))


def payload_of(path: Path) -> dict[str, Any]:
    envelope = json.loads(path.read_text(encoding="utf-8"))
    return json.loads(envelope["payload"])


def rewrite(path: Path, payload: dict[str, Any], *, version: object = 2) -> None:
    body = json.dumps(payload)
    envelope = {
        "format": "ontograph-backup",
        "version": version,
        "payload": body,
        "sha256": sha256(body.encode()).hexdigest(),
    }
    path.write_text(json.dumps(envelope), encoding="utf-8")


def section(payload: dict[str, Any], name: str) -> str:
    return json.dumps(payload[name], separators=(",", ":"))


async def org_rows(settings: Settings) -> dict[str, list[dict[str, Any]]]:
    async def read(session: Any) -> dict[str, list[dict[str, Any]]]:
        rows: dict[str, list[dict[str, Any]]] = {}
        for table, order in ORG_TABLES.items():
            result = await session.execute(text(f"SELECT * FROM {table} ORDER BY {order}"))  # noqa: S608  # fixed table names
            rows[table] = [dict(row) for row in result.mappings()]
        return rows

    return await write(settings, read)


async def tables_in(settings: Settings) -> list[str]:
    async def read(session: Any) -> list[str]:
        found = await session.scalars(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = :schema ORDER BY 1"
            ),
            {"schema": settings.database_schema},
        )
        return list(found)

    return await write(settings, read)


async def databases(settings: Settings) -> list[str]:
    async def read(session: Any) -> list[str]:
        return list(await session.scalars(text("SELECT datname FROM pg_database ORDER BY 1")))

    return await write(settings, read)


@asynccontextmanager
async def signed_in(config: Settings) -> AsyncIterator[Clients]:
    config = org_fixture.development_settings(config, extra=EXTRA_TOKENS)
    app = create_app(config)
    tokens = {sid: org_fixture.token_for(config, sid) for sid in org_fixture.D16_STAFF_IDS}
    tokens |= EXTRA_TOKENS
    async with app.router.lifespan_context(app), AsyncExitStack() as stack:
        clients = {
            sid: await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    headers={"Authorization": f"Bearer {token}"},
                )
            )
            for sid, token in tokens.items()
        }
        yield clients.__getitem__


@asynccontextmanager
async def supabase_schema(settings: Settings) -> AsyncIterator[Settings]:
    """A schema initialized as harbor init does in Supabase mode: T0001 and its source only."""
    schema = "test_ontograph_supabase_" + uuid4().hex
    config = settings.model_copy(
        update={
            "database_schema": schema,
            "data_dir": settings.data_dir / "supabase",
            "auth_mode": "supabase",
        }
    )
    admin = Database(settings)
    try:
        async with admin.engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        try:
            await initialize(config)
            yield config
        finally:
            async with admin.engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    finally:
        await admin.close()


async def exported(settings: Settings, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    await export_backup(settings, path)
    return path


async def test_a_round_trip_keeps_the_org_byte_for_byte(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given D16 plus adm2 (an active admin in T0001), local-developer deactivated, an inactive
    # Team-less user, a removed Team, a grant change and a registered seed source
    await write(settings, wider_org)
    original = await org_rows(settings)

    # When it is backed up, restored into an empty schema and backed up again
    first = await exported(settings, tmp_path / "backups" / "a.json")
    await import_backup(restore_settings, first)
    second = await exported(restore_settings, tmp_path / "backups" / "b.json")

    # Then the archive is version 2 and both archives hold the same org sections, byte for byte
    assert json.loads(first.read_text(encoding="utf-8"))["version"] == 2
    a, b = payload_of(first), payload_of(second)
    assert "memberships" not in a
    assert [section(a, name) for name in ORG_SECTIONS] == [
        section(b, name) for name in ORG_SECTIONS
    ]
    users = {user["staff_id"]: user for user in a["users"]}
    assert (users["adm2"]["active"], users["adm2"]["is_admin"]) == (True, True)
    assert (users["local-developer"]["active"], users["local-developer"]["is_admin"]) == (
        False,
        True,
    )
    assert (users["gone"]["active"], users["gone"]["team_id"]) == (False, None)
    assert any(team["removed_at"] for team in a["teams"])

    # And the restored rows equal the originals column by column
    assert await org_rows(restore_settings) == original

    # And the whole second archive equals the first, byte for byte
    assert second.read_bytes() == first.read_bytes()


@pytest.mark.parametrize("version", [1, 3, True, 2.0, None])
async def test_restore_accepts_only_version_2(
    settings: Settings,
    org: org_fixture.Org,
    restore_settings: Settings,
    tmp_path: Path,
    version: object,
) -> None:
    # Given a valid backup whose envelope names another version, or no format
    source = await exported(settings, tmp_path / "backups" / "valid.json")
    payload = payload_of(source)
    changed = tmp_path / "backups" / "changed.json"
    rewrite(changed, payload, version=version)
    if version is None:
        envelope = json.loads(changed.read_text(encoding="utf-8"))
        envelope["version"] = 2
        del envelope["format"]
        changed.write_text(json.dumps(envelope), encoding="utf-8")

    # When it is restored
    with pytest.raises(MaintenanceError) as refusal:
        await import_backup(restore_settings, changed)

    # Then it is not an Ontograph backup, and nothing was written
    assert str(refusal.value) == NOT_ONTOGRAPH
    assert await tables_in(restore_settings) == []


def team(payload: dict[str, Any], team_id: str) -> dict[str, Any]:
    return next(item for item in payload["teams"] if item["id"] == team_id)


def user(payload: dict[str, Any], staff_id: str) -> dict[str, Any]:
    return next(item for item in payload["users"] if item["staff_id"] == staff_id)


def two_roots(p: dict[str, Any]) -> None:
    team(p, "T0002")["parent_id"] = None


def no_root(p: dict[str, Any]) -> None:
    team(p, "T0001")["parent_id"] = "T0002"


def other_root(p: dict[str, Any]) -> None:
    team(p, "T0001")["parent_id"] = "T0002"
    team(p, "T0002")["parent_id"] = None


def removed_root(p: dict[str, Any]) -> None:
    team(p, "T0001")["removed_at"] = datetime(2026, 1, 1, tzinfo=UTC).isoformat()


def cycle(p: dict[str, Any]) -> None:
    team(p, "T0002")["parent_id"] = "T0003"


def unknown_parent(p: dict[str, Any]) -> None:
    team(p, "T0004")["parent_id"] = "T0099"


def duplicate_team(p: dict[str, Any]) -> None:
    p["teams"].append(dict(team(p, "T0006")))


def team_without_source(p: dict[str, Any]) -> None:
    p["data_sources"] = [s for s in p["data_sources"] if s["id"] != "T0006"]
    p["team_source_access"] = [g for g in p["team_source_access"] if g["source_id"] != "T0006"]


def source_without_team(p: dict[str, Any]) -> None:
    p["data_sources"].append({"id": "T0042", "kind": "team", "label": "Ghost", "team_id": "T0042"})


def grant_of_unknown_source(p: dict[str, Any]) -> None:
    p["team_source_access"].append({"team_id": "T0004", "source_id": "seed-nowhere"})


def grant_to_unknown_team(p: dict[str, Any]) -> None:
    p["team_source_access"].append({"team_id": "T0099", "source_id": "seed-spf"})


def grant_of_own_source(p: dict[str, Any]) -> None:
    p["team_source_access"].append({"team_id": "T0004", "source_id": "T0004"})


def duplicate_staff_id(p: dict[str, Any]) -> None:
    p["users"].append({**user(p, "ana"), "staff_id": "ANA", "sign_in_email": "ana2@example.org"})


def malformed_staff_id(p: dict[str, Any]) -> None:
    user(p, "ana")["staff_id"] = "bad id!"


def user_in_unknown_team(p: dict[str, Any]) -> None:
    user(p, "ana")["team_id"] = "T0099"


def duplicate_email(p: dict[str, Any]) -> None:
    user(p, "ben")["sign_in_email"] = "ana@example.org"


def no_active_admin(p: dict[str, Any]) -> None:
    for item in p["users"]:
        item["is_admin"] = False


def note_naming_an_unlisted_source(p: dict[str, Any]) -> None:
    p["workspaces"][0].setdefault("notes", []).append(
        {
            "id": "note-x",
            "body": "A note from nowhere",
            "author": "ana",
            "created_at": "2026-01-01T00:00:00+00:00",
            "data_source_id": "seed-nowhere",
        }
    )


def no_teams(p: dict[str, Any]) -> None:
    p["teams"] = []


def event(p: dict[str, Any]) -> dict[str, Any]:
    assert p["admin_events"], "D16 writes admin events"
    return p["admin_events"][0]


def duplicate_admin_event(p: dict[str, Any]) -> None:
    p["admin_events"].append(dict(event(p)))


def long_event_actor(p: dict[str, Any]) -> None:
    event(p)["actor"] = "a" * 101


def long_event_target(p: dict[str, Any]) -> None:
    event(p)["target"] = "t" * 101


def event_time_not_iso(p: dict[str, Any]) -> None:
    event(p)["recorded_at"] = "yesterday"


def event_payload_with_nul(p: dict[str, Any]) -> None:
    event(p)["payload"] = {"note": "a\u0000b"}


def team_time_not_iso(p: dict[str, Any]) -> None:
    team(p, "T0004")["created_at"] = "2026-13-01"


def team_version_too_large(p: dict[str, Any]) -> None:
    team(p, "T0004")["access_version"] = 2**31


def team_number_too_large(p: dict[str, Any]) -> None:
    huge = "T" + "9" * 19
    for item in p["teams"]:
        if item["id"] == "T0006":
            item["id"] = huge
        if item["parent_id"] == "T0006":
            item["parent_id"] = huge
    for item in p["data_sources"]:
        if item["id"] == "T0006":
            item["id"] = item["team_id"] = huge
    for item in p["users"]:
        if item["team_id"] == "T0006":
            item["team_id"] = huge
    for item in p["team_source_access"]:
        for key in ("team_id", "source_id"):
            if item[key] == "T0006":
                item[key] = huge


def user_time_not_iso(p: dict[str, Any]) -> None:
    user(p, "ana")["created_at"] = "not a time"


def user_version_too_large(p: dict[str, Any]) -> None:
    user(p, "ana")["version"] = 2**31


def source_time_not_iso(p: dict[str, Any]) -> None:
    p["data_sources"].append(
        {"id": "seed-late", "kind": "seed", "label": "Late", "created_at": "soon"}
    )


def long_source_id(p: dict[str, Any]) -> None:
    p["data_sources"].append({"id": "seed-" + "a" * 96, "kind": "seed", "label": "Long"})


MALFORMED: Final = (
    ("two-roots", two_roots, ORG_MALFORMED),
    ("no-root", no_root, ORG_MALFORMED),
    ("root-not-t0001", other_root, ORG_MALFORMED),
    ("removed-root", removed_root, ORG_MALFORMED),
    ("cycle", cycle, ORG_MALFORMED),
    ("unknown-parent", unknown_parent, ORG_MALFORMED),
    ("duplicate-team", duplicate_team, ORG_MALFORMED),
    ("team-without-source", team_without_source, SOURCES_MALFORMED),
    ("source-without-team", source_without_team, SOURCES_MALFORMED),
    ("grant-of-unknown-source", grant_of_unknown_source, GRANTS_MALFORMED),
    ("grant-to-unknown-team", grant_to_unknown_team, GRANTS_MALFORMED),
    ("grant-of-own-source", grant_of_own_source, GRANTS_MALFORMED),
    ("duplicate-staff-id", duplicate_staff_id, USERS_MALFORMED),
    ("malformed-staff-id", malformed_staff_id, USERS_MALFORMED),
    ("user-in-unknown-team", user_in_unknown_team, USERS_MALFORMED),
    ("duplicate-email", duplicate_email, USERS_MALFORMED),
    ("no-active-admin", no_active_admin, LAST_ADMIN),
    ("note-naming-an-unlisted-source", note_naming_an_unlisted_source, SOURCE_MISSING),
    ("no-teams", no_teams, ORG_MALFORMED),
    ("duplicate-admin-event", duplicate_admin_event, ORG_MALFORMED),
    ("long-event-actor", long_event_actor, ORG_MALFORMED),
    ("long-event-target", long_event_target, ORG_MALFORMED),
    ("event-time-not-iso", event_time_not_iso, ORG_MALFORMED),
    ("event-payload-with-nul", event_payload_with_nul, ORG_MALFORMED),
    ("team-time-not-iso", team_time_not_iso, ORG_MALFORMED),
    ("team-version-too-large", team_version_too_large, ORG_MALFORMED),
    ("team-number-too-large", team_number_too_large, ORG_MALFORMED),
    ("user-time-not-iso", user_time_not_iso, USERS_MALFORMED),
    ("user-version-too-large", user_version_too_large, USERS_MALFORMED),
    ("source-time-not-iso", source_time_not_iso, SOURCES_MALFORMED),
    ("long-source-id", long_source_id, SOURCES_MALFORMED),
)


@pytest.mark.parametrize(
    ("mutation", "sentence"),
    [pytest.param(change, sentence, id=name) for name, change, sentence in MALFORMED],
)
async def test_restore_refuses_a_malformed_org_before_writing(
    settings: Settings,
    org: org_fixture.Org,
    restore_settings: Settings,
    tmp_path: Path,
    mutation: Callable[[dict[str, Any]], None],
    sentence: str,
) -> None:
    # Given a D16 backup changed so its org is malformed
    source = await exported(settings, tmp_path / "backups" / "valid.json")
    payload = payload_of(source)
    mutation(payload)
    changed = tmp_path / "backups" / "malformed.json"
    rewrite(changed, payload)
    before = await databases(settings)

    # When it is restored
    with pytest.raises(MaintenanceError) as refusal:
        await import_backup(restore_settings, changed)

    # Then the restore names the problem, and neither the database list nor the schema changed
    assert str(refusal.value) == sentence
    assert await databases(settings) == before
    assert await tables_in(restore_settings) == []


async def test_a_pending_proposal_from_any_team_restores_and_stamps_its_team(
    settings: Settings, client_as: Clients, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given ben's pending proposal of a new organization, recorded under T0002
    await load_qa_graph(settings)
    proposal = await propose(client_as("ben"), "create_object", parameters=ORGANIZATION)
    assert proposal["proposer_team_id"] == "T0002"
    source = await exported(settings, tmp_path / "backups" / "pending.json")

    # When it is restored, and cara approves it in the restored schema
    await import_backup(restore_settings, source)
    async with signed_in(restore_settings) as restored:
        ok(
            await restored("cara").post(
                f"/api/proposals/{proposal['id']}/review", json={"decision": "approved"}
            )
        )

    # Then the new organization's values carry ben's Team source
    async def created(session: Any) -> Any:
        ontology = (await load_workspace(session)).ontology
        assert ontology is not None
        return next(o for o in ontology.objects if o.name == ORGANIZATION["name"])

    record = await write(restore_settings, created)
    assert record.name_source_id == "T0002"


async def test_an_org_without_users_backs_up_and_restores(
    settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    async with supabase_schema(settings) as supabase:
        # Given a schema initialized as harbor init does in Supabase mode: no users
        # When it is backed up
        source = await exported(supabase, tmp_path / "backups" / "empty.json")

    # Then the archive holds the root Team and its source and no users section
    payload = payload_of(source)
    assert [item["id"] for item in payload["teams"]] == ["T0001"]
    assert [item["id"] for item in payload["data_sources"]] == ["T0001"]
    assert "users" not in payload

    # And it restores into an empty schema with no users
    await import_backup(restore_settings, source)
    rows = await org_rows(restore_settings)
    assert (len(rows["teams"]), rows["users"]) == (1, [])

    # When the same archive holds a user, but no active admin
    payload["users"] = [
        {
            "staff_id": "nadmin",
            "display_name": "Not an admin",
            "team_id": "T0001",
            "is_admin": False,
            "active": True,
            "version": 1,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
        }
    ]
    changed = tmp_path / "backups" / "no-admin.json"
    rewrite(changed, payload)
    with pytest.raises(MaintenanceError) as refusal:
        await import_backup(restore_settings, changed)

    # Then it is refused because no active admin would remain
    assert str(refusal.value) == LAST_ADMIN


async def test_restored_team_numbers_continue_after_the_highest(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given D16 (T0001 to T0006) backed up and restored
    await import_backup(restore_settings, await exported(settings, tmp_path / "b" / "d16.json"))

    # When a Team is created in the restored schema
    async def create(session: Any) -> str:
        created = await org_store.create_team(
            session,
            "adm",
            parent_id="T0001",
            department="New desk",
            market="Singapore",
            region="APAC",
            function="read",
        )
        return created.node.id

    # Then it gets the next number
    assert await write(restore_settings, create) == "T0007"


async def test_restored_admin_events_keep_their_ids_and_new_ones_follow(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given D16's admin events, backed up and restored
    original = [row["id"] for row in (await org_rows(settings))["admin_events"]]
    await import_backup(restore_settings, await exported(settings, tmp_path / "b" / "d16.json"))

    # Then the restored events keep their ids
    assert [row["id"] for row in (await org_rows(restore_settings))["admin_events"]] == original

    # When an org change writes a new event in the restored schema
    async def change(session: Any) -> None:
        await org_fixture.grant_source(session, "T0004", "seed-ica")

    await write(restore_settings, change)

    # Then its id follows the highest restored one
    restored = [row["id"] for row in (await org_rows(restore_settings))["admin_events"]]
    assert restored == [*original, max(original) + 1]


async def test_every_source_restored_history_cites_is_registered(
    settings: Settings, client_as: Clients, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given ana's approved link, whose values and history carry her Team source T0003
    await load_qa_graph(settings)
    link = {"link_type": "employed_by", "source": "P2", "target": "O1"}
    proposal = await propose(client_as("ana"), "create_link", parameters=link)
    ok(
        await client_as("ben").post(
            f"/api/proposals/{proposal['id']}/review", json={"decision": "approved"}
        )
    )

    # When it is backed up and restored
    await import_backup(restore_settings, await exported(settings, tmp_path / "b" / "link.json"))

    # Then every source restored history names is a registered source
    async def cited(session: Any) -> tuple[set[str], set[str]]:
        payloads = await session.scalars(
            text("SELECT payload FROM ontology_record_versions WHERE payload IS NOT NULL")
        )
        named: set[str] = set()
        for payload in payloads:
            named |= payload_sources(payload)
        registered = set(await session.scalars(text("SELECT id FROM data_sources")))
        return named, registered

    named, registered = await write(restore_settings, cited)
    assert "T0003" in named
    assert named - {""} <= registered


async def test_an_unstamped_value_in_a_stamped_format_is_refused(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given the QA graph backed up, then P1 left without its name's source in the workspace
    await load_qa_graph(settings)
    payload = payload_of(await exported(settings, tmp_path / "b" / "qa.json"))
    assert payload["version"] >= 20
    [record] = [o for o in payload["workspaces"][0]["ontology"]["objects"] if o["id"] == "P1"]
    record["name_source_id"] = ""
    *_, latest = (
        e
        for e in payload["record_versions"]
        if e["kind"] == "object" and e["record_id"] == "P1" and e.get("payload") is not None
    )
    latest["payload"]["name_source_id"] = ""
    changed = tmp_path / "b" / "unstamped.json"
    rewrite(changed, payload)

    # When it is restored
    with pytest.raises(MaintenanceError) as refusal:
        await import_backup(restore_settings, changed)

    # Then a value names no source the backup holds, and nothing was written
    assert str(refusal.value) == SOURCE_MISSING
    assert await tables_in(restore_settings) == []


async def test_an_archived_history_version_that_is_not_its_records_contract_is_refused(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given the QA graph backed up, with one history version's property sources garbled
    await load_qa_graph(settings)
    payload = payload_of(await exported(settings, tmp_path / "b" / "qa.json"))
    entry = next(
        e
        for e in payload["record_versions"]
        if e["kind"] == "object" and e.get("payload") is not None
    )
    entry["payload"]["property_sources"] = "x"
    changed = tmp_path / "b" / "garbled.json"
    rewrite(changed, payload)

    # When it is restored
    with pytest.raises(MaintenanceError) as refusal:
        await import_backup(restore_settings, changed)

    # Then the history entry is refused, and nothing was written
    assert str(refusal.value) == INCONSISTENT
    assert await tables_in(restore_settings) == []


async def test_restored_users_sign_in_as_before(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given the wider org backed up and restored
    await write(settings, wider_org)
    await import_backup(restore_settings, await exported(settings, tmp_path / "b" / "org.json"))

    async with signed_in(restore_settings) as restored:
        # When adm2, local-developer (deactivated) and gone (inactive) sign in
        admin = ok(await restored("adm2").get("/api/session"))
        developer = await restored("local-developer").get("/api/session")
        gone = await restored("gone").get("/api/session")

    # Then adm2 is an admin of T0001, and the other two are not set up
    assert (admin["user"]["is_admin"], admin["team"]["id"]) == (True, "T0001")
    refused(developer, 403, NOT_SET_UP)
    refused(gone, 403, NOT_SET_UP)


async def add_hypothesis(session: Any) -> None:
    workspace = await load_workspace(session, locked=True, ontology=False)
    hypothesis = Hypothesis.model_validate(
        {
            "id": "H-spf",
            "title": "Ada works for Northwind",
            "statement": "Ada Lim works for Northwind Trading",
            "supporting": ["E1"],
            "contradicting": [],
            "data_source_id": "seed-spf",
        }
    )
    await save_workspace(
        session, workspace.model_copy(update={"hypotheses": [*workspace.hypotheses, hypothesis]})
    )


async def change_ana_nationality(session: Any) -> None:
    await add_assertions(
        session,
        [
            PropertyAssertion(
                id="P1-nationality-t0002",
                object_id="P1",
                property_name="nationality",
                value="Malaysian",
                data_source_id="T0002",
                source_date=datetime(2026, 6, 1, tzinfo=UTC).date(),
            )
        ],
        Cause("local-developer", "proposal", "p-nationality"),
    )


async def family_sources(settings: Settings, cara: httpx.AsyncClient) -> dict[str, Any]:
    async def stored(session: Any) -> dict[str, Any]:
        workspace = await load_workspace(session, ontology=False)
        firings = await session.execute(
            text("SELECT id, read_sources FROM trigger_firings ORDER BY id")
        )
        return {
            "notes": [n.model_dump(mode="json") for n in workspace.notes],
            "tasks": [t.model_dump(mode="json") for t in workspace.tasks],
            "hypotheses": [h.model_dump(mode="json") for h in workspace.hypotheses],
            "firings": [tuple(row) for row in firings],
        }

    found = await write(settings, stored)
    found["dashboards"] = ok(await cara.get("/api/dashboards"))
    return found


async def test_family_sources_and_firing_sources_round_trip(
    settings: Settings, client_as: Clients, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given ben's note, his approved task, a seed-spf hypothesis, gil's dashboard and a firing
    # of a nationality watch ana drafted and cara activated
    await load_qa_graph(settings)
    ben, cara = client_as("ben"), client_as("cara")
    ok(await ben.post("/api/notes", json={"body": "Check the manifests"}))
    task = await propose(ben, title="Check the crates")
    ok(await cara.post(f"/api/proposals/{task['id']}/review", json={"decision": "approved"}))
    ok(
        await client_as("gil").post(
            "/api/dashboards",
            json={"title": "Compliance board", "panels": [], "request_id": str(uuid4())},
        ),
        201,
    )
    ok(await save_trigger(client_as("ana"), WATCH, "watch-v1"), 201)
    ok(await activate_trigger(cara, WATCH["id"], 1, None, "watch-on", headers=None))
    await write(settings, change_ana_nationality)
    database = Database(settings)
    try:
        assert await evaluate_triggers(database.sessions) == 1
    finally:
        await database.close()
    await write(settings, add_hypothesis)
    before = await family_sources(settings, cara)
    assert [n["data_source_id"] for n in before["notes"]] == ["T0002"]
    assert [t["data_source_id"] for t in before["tasks"]] == ["T0002"]
    assert [h["data_source_id"] for h in before["hypotheses"]] == ["seed-spf"]
    assert [d["data_source_id"] for d in before["dashboards"]] == ["T0005"]
    [(_, read_sources)] = before["firings"]
    assert "T0002" in read_sources

    # When it is backed up and restored
    first = await exported(settings, tmp_path / "b" / "fam.json")
    await import_backup(restore_settings, first)

    # Then every family keeps its source, and the firing its read sources
    async with signed_in(restore_settings) as restored:
        assert await family_sources(restore_settings, restored("cara")) == before

    # And a backup of the restored database equals the first archive section by section, apart
    # from the restore standing the active trigger down (trigger_backup.stand_down)
    second = await exported(restore_settings, tmp_path / "b" / "again.json")
    a, b = payload_of(first), payload_of(second)
    stood_down = ("trigger_activations", "trigger_states")
    assert sorted(a) == sorted(b)
    assert [section(a, k) for k in sorted(a) if k not in stood_down] == [
        section(b, k) for k in sorted(b) if k not in stood_down
    ]
    *kept, stand_down = b["trigger_activations"]
    assert kept == a["trigger_activations"]
    assert (stand_down["actor"], stand_down["version"], stand_down["previous_version"]) == (
        "system",
        None,
        1,
    )
    assert [(s["status"], s["active_version"]) for s in b["trigger_states"]] == [("inactive", None)]
