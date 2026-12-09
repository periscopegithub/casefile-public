import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from functools import partial
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

import anyio
import org_fixture
import pytest
from cli_output import plain
from click.testing import Result
from dataset_backup_fixture import minimal_org
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from test_database_isolation import cli_environment, schema_holding, sync_schema_holding
from typer.testing import CliRunner

from harbor import cli, org_rows, org_store
from harbor.cli import initialize
from harbor.config import Settings
from harbor.database import Base, Database
from harbor.maintenance import (
    USERS_MALFORMED,
    Backup,
    MaintenanceError,
    export_backup,
    import_backup,
)
from harbor.org_rules import (
    ALREADY_REMOVED,
    FIELD_LENGTH,
    HAS_ACTIVE_USERS,
    HAS_CHILD_TEAMS,
    NO_SLUG,
    NOT_ASCII_LETTERS,
    REMOVED_CANNOT_MOVE,
    ROOT_CANNOT_BE_REMOVED,
    ROOT_CANNOT_MOVE,
    UNDER_DESCENDANT,
    UNDER_ITSELF,
    UNKNOWN_FUNCTION,
    UNKNOWN_PARENT,
    UNKNOWN_TEAM,
    DataSource,
    TeamNode,
    next_team_id,
    team_label,
)

pytestmark = pytest.mark.anyio
ACTOR: Final = org_fixture.ACTOR
ROOT: Final = TeamNode("T0001", None, "Head office", "Global", "Global", "read_approve")
ROOT_LABEL: Final = "Head office Global Global (T0001)"
TEAM_IDS: Final = ("T0001", "T0002", "T0003", "T0004", "T0005", "T0006")
SEED_IDS: Final = (
    "seed-cnb-surveillance",
    "seed-cnb-informant",
    "seed-ica",
    "seed-mas-tip-off",
    "seed-spf",
    "seed-interpol-red-notice",
    "seed-osint",
    "seed-ontograph-seed",
    "seed-text-cnb-intercept",
    "seed-text-spf-surveillance",
    "seed-text-mas-str",
    "seed-text-interpol-alert",
    "seed-text-cnb-informant",
    "seed-text-ica-intelligence",
    "seed-text-forensic-report",
)
EVERY_SOURCE: Final = frozenset((*TEAM_IDS, *SEED_IDS))
D16_EVENTS: Final = 34
ORG_TABLES: Final = ("teams", "users", "data_sources", "team_source_access", "admin_events")
SEQUENCE_STATE: Final = "SELECT last_value, is_called FROM team_number_seq"
RELATIONS: Final = (
    "SELECT c.relname FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema"
)
SECOND_ROOT: Final = (
    "INSERT INTO teams (id, parent_id, department, market, region, function) "
    "VALUES ('T0099', NULL, 'Second', 'Global', 'Global', 'read')"
)
REMOVED_ROOT: Final = (
    "INSERT INTO teams (id, parent_id, department, market, region, function, removed_at) "
    "VALUES ('T0098', NULL, 'Gone', 'Global', 'Global', 'read', now())"
)
REMOVE_ROOT: Final = "UPDATE teams SET removed_at = now() WHERE id = 'T0001'"
Event = tuple[str, str, str, dict[str, Any]]
Write = Callable[[AsyncSession], Awaitable[object]]


@asynccontextmanager
async def org_session(settings: Settings) -> AsyncIterator[AsyncSession]:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            yield session
    finally:
        await database.close()


async def refusal(write: Awaitable[object]) -> tuple[int, str]:
    with pytest.raises(org_store.OrgError) as refused:
        await write
    assert str(refused.value) == refused.value.detail
    return refused.value.status, refused.value.detail


def new_team(
    session: AsyncSession,
    *,
    parent_id: str | None = "T0001",
    department: str = "Ops",
    market: str = "Singapore",
    region: str = "APAC",
    function: str = "read",
) -> Awaitable[org_store.TeamRecord]:
    return org_store.create_team(
        session,
        ACTOR,
        parent_id=parent_id,
        department=department,
        market=market,
        region=region,
        function=function,
    )


def new_user(
    session: AsyncSession, staff_id: str, **fields: Any
) -> Awaitable[org_store.UserRecord]:
    fields.setdefault("display_name", staff_id.capitalize())
    return org_store.create_user(session, ACTOR, staff_id=staff_id, **fields)


async def org_events(session: AsyncSession) -> list[Event]:
    row = org_rows.OrgEventRow
    selected = select(row.actor, row.kind, row.target, row.payload).order_by(row.id)
    return [
        (actor, kind, target, payload)
        for actor, kind, target, payload in await session.execute(selected)
    ]


async def sequence(session: AsyncSession) -> tuple[int, bool]:
    last_value, is_called = (await session.execute(text(SEQUENCE_STATE))).one()
    return last_value, is_called


async def org_state(settings: Settings) -> dict[str, object]:
    async with org_session(settings) as session:
        state: dict[str, object] = {}
        for name in ORG_TABLES:
            table = Base.metadata.tables[name]
            rows = await session.execute(select(table).order_by(*table.primary_key.columns))
            state[name] = [tuple(row) for row in rows]
        state["team_number_seq"] = await sequence(session)
        return state


async def relations(settings: Settings) -> list[str]:
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            names = await connection.scalars(text(RELATIONS), {"schema": settings.database_schema})
            return sorted(names)
    finally:
        await database.close()


async def apply_ddl(settings: Settings) -> None:
    database = Database(settings)
    try:
        await database.initialize()
    finally:
        await database.close()


async def user_count(settings: Settings) -> int:
    async with org_session(settings) as session:
        return len(await org_store.list_users(session))


async def harbor_cli(settings: Settings, *arguments: str) -> Result:
    # Each command calls anyio.run, which refuses to start inside this test's event loop.
    invoke = partial(CliRunner().invoke, cli.app, list(arguments), env=cli_environment(settings))
    return await anyio.to_thread.run_sync(invoke)


def sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


def backup_of(members: Iterable[str]) -> Backup:
    return Backup(
        workspaces=[],
        **minimal_org(*members),
        jobs=[],
        files={},
        model_usage={},
    )


async def test_init_creates_the_head_office_root_and_its_data_source(settings: Settings) -> None:
    # Given harbor init on a fresh schema (the settings fixture runs it)
    # When the org is read
    async with org_session(settings) as session:
        root = await org_store.team_record(session, "T0001")
        tree = await org_store.load_tree(session)
        sources = await org_store.list_sources(session)
        state = await sequence(session)

    # Then T0001 is the Head office root at versions 1 and 1, the only Team, with its own source
    assert root is not None
    assert (root.node, root.version, root.access_version) == (ROOT, 1, 1)
    assert (tree.root_id, list(tree.nodes)) == ("T0001", ["T0001"])
    assert sources == [DataSource("T0001", "team", ROOT_LABEL, "T0001")]
    assert team_label(ROOT) == ROOT_LABEL

    # And the root took no number from the Team sequence: the next Team gets number 2
    assert state == (1, True)


async def test_init_in_development_mode_makes_local_developer_an_active_admin_in_t0001(
    settings: Settings,
) -> None:
    # Given harbor init in development mode
    # When the users and the root are read
    async with org_session(settings) as session:
        users = await org_store.list_users(session)
        root = await org_store.team_record(session, "T0001")
        events = await org_events(session)

    # Then local-developer is the only user: an active system admin in T0001, without an e-mail
    assert users == [
        org_store.UserRecord(
            staff_id="local-developer",
            display_name="Local developer",
            sign_in_email=None,
            team=ROOT,
            is_admin=True,
            active=True,
            version=1,
            readable=frozenset({"T0001"}),
        )
    ]
    assert root is not None and root.active_members == 1

    # And init recorded no admin event
    assert events == []


async def test_init_with_supabase_sign_in_creates_no_user(
    ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given an empty schema and Supabase sign-in
    async with schema_holding(ontograph_test_database, tmp_path) as empty:
        supabase = empty.model_copy(update={"auth_mode": "supabase"})

        # When harbor init runs there
        await initialize(supabase)

        async with org_session(supabase) as session:
            users = await org_store.list_users(session)
            root = await org_store.team_record(session, "T0001")
            sources = [source.id for source in await org_store.list_sources(session)]

    # Then it has the root and its source, and no user at all
    assert users == []
    assert root is not None and (root.node, root.active_members) == (ROOT, 0)
    assert sources == ["T0001"]


async def test_init_twice_changes_no_row_and_leaves_a_moved_local_developer_alone(
    settings: Settings,
) -> None:
    # Given an initialized schema, when harbor init runs again, then no org row changes
    fresh = await org_state(settings)
    await initialize(settings)
    assert await org_state(settings) == fresh

    # Given local-developer moved to a new Team, renamed, demoted and deactivated beside a second
    # active admin
    async with org_session(settings) as session:
        moved = await new_team(session)
        await new_user(session, "kim", is_admin=True)
        await org_store.update_user(
            session,
            ACTOR,
            "local-developer",
            expected_version=1,
            display_name="Moved developer",
            team_id=moved.node.id,
            is_admin=False,
            active=False,
        )
    before = await org_state(settings)

    # When harbor init runs again
    await initialize(settings)

    # Then no row, event or sequence value changed, and local-developer stays as it was left
    assert await org_state(settings) == before
    async with org_session(settings) as session:
        developer = await org_store.user_record(session, "local-developer")
    assert developer is not None
    assert (developer.display_name, developer.team, developer.is_admin, developer.active) == (
        "Moved developer",
        moved.node,
        False,
        False,
    )


async def test_a_fresh_schema_has_the_org_tables_and_no_memberships(settings: Settings) -> None:
    # Given a schema that harbor init built
    # When its org relations and the retired memberships and marking_clearances are looked up
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            found = {
                name: await connection.scalar(
                    text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name}
                )
                for name in (*ORG_TABLES, "team_number_seq", "memberships", "marking_clearances")
            }
    finally:
        await database.close()

    # Then the five org tables and the Team sequence exist, and memberships and the marking
    # clearances are gone
    assert found == {
        **dict.fromkeys(ORG_TABLES, True),
        "team_number_seq": True,
        "memberships": False,
        "marking_clearances": False,
    }


async def test_team_ids_t0002_to_t0006_are_assigned_in_order(settings: Settings) -> None:
    # Given an org holding only T0001
    # When the five D16 Teams are created one after another
    async with org_session(settings) as session:
        created = [
            await new_team(
                session,
                parent_id=parent_id,
                department=department,
                market=market,
                region=region,
                function=function,
            )
            for _, parent_id, department, market, region, function in org_fixture.D16_TEAMS
        ]
        sources = {source.id: source for source in await org_store.list_sources(session)}

    # Then they get T0002 to T0006 in order, as D16 lists them, each at versions 1 and 1
    assert [record.node.id for record in created] == ["T0002", "T0003", "T0004", "T0005", "T0006"]
    nodes = [record.node for record in created]
    assert [
        (node.id, node.parent_id, node.department, node.market, node.region, node.function)
        for node in nodes
    ] == list(org_fixture.D16_TEAMS)
    assert {
        (record.version, record.access_version, record.active_members) for record in created
    } == {(1, 1, 0)}

    # And each has its own Team source, labelled as the Team
    assert set(sources) == set(TEAM_IDS)
    for node in nodes:
        assert sources[node.id] == DataSource(node.id, "team", team_label(node), node.id)


def test_the_team_id_form_matches_org_rules() -> None:
    # Given Team numbers around the four-digit limit
    # When org_store forms their ids, then org_rules picks the id of the following number
    for number in (1, 9999):
        assert next_team_id([org_store.team_id_for(number)]) == org_store.team_id_for(number + 1)
    assert [org_store.team_id_for(n) for n in (1, 2, 9999, 10000)] == [
        "T0001",
        "T0002",
        "T9999",
        "T10000",
    ]


async def test_a_refused_team_consumes_no_team_id(settings: Settings) -> None:
    async with org_session(settings) as session:
        # When Teams are refused for a blank department, a long market, an unknown function and a
        # missing parent
        blank = await refusal(new_team(session, department="   "))
        long_market = await refusal(new_team(session, market="M" * 81))
        function = await refusal(new_team(session, function="admin"))
        orphan = await refusal(new_team(session, parent_id=None))
        after_refusals = await sequence(session)

        # And a valid Team is created after them
        created = await new_team(session)

    # Then each refusal is a 422 with its sentence, no number was taken, and the Team is T0002
    assert blank == (422, FIELD_LENGTH["department"])
    assert long_market == (422, FIELD_LENGTH["market"])
    assert function == (422, UNKNOWN_FUNCTION)
    assert orphan == (422, org_store.NEEDS_PARENT)
    assert after_refusals == (1, True)
    assert created.node.id == "T0002"


@pytest.mark.parametrize(
    ("write", "expected"),
    [
        pytest.param(
            lambda session: new_team(session, department="Ops\x00Desk"),
            (422, FIELD_LENGTH["department"]),
            id="team-department-nul",
        ),
        pytest.param(
            lambda session: new_team(session, market="Sing\x07apore"),
            (422, FIELD_LENGTH["market"]),
            id="team-market-bell",
        ),
        pytest.param(
            lambda session: org_store.update_team(
                session, ACTOR, "T0001", expected_version=1, region="Glo\x00bal"
            ),
            (422, FIELD_LENGTH["region"]),
            id="team-region-update-nul",
        ),
        pytest.param(
            lambda session: new_user(session, "kim", display_name="Kim\x00Lee"),
            (422, org_store.DISPLAY_NAME_LENGTH),
            id="display-name-nul",
        ),
        pytest.param(
            lambda session: new_user(session, "kim", display_name="Kim\udcffLee"),
            (422, org_store.DISPLAY_NAME_LENGTH),
            id="display-name-lone-surrogate",
        ),
        pytest.param(
            lambda session: new_user(session, "kim", sign_in_email="kim\x00@example.org"),
            (422, org_store.EMAIL_FORMAT),
            id="email-nul",
        ),
        pytest.param(
            lambda session: org_store.update_user(
                session,
                ACTOR,
                "local-developer",
                expected_version=1,
                sign_in_email="dev\x1b@example.org",
            ),
            (422, org_store.EMAIL_FORMAT),
            id="email-update-escape",
        ),
        pytest.param(
            lambda session: org_store.register_seed_source(session, ACTOR, "Seed\x00Desk"),
            (422, org_store.SOURCE_LABEL_LENGTH),
            id="seed-label-nul",
        ),
        pytest.param(
            lambda session: new_user(session, "kim", team_id="T000\x001"),
            (422, UNKNOWN_TEAM),
            id="user-team-nul",
        ),
        pytest.param(
            lambda session: org_store.update_user(
                session, ACTOR, "local-developer\x00", expected_version=1, display_name="Dev"
            ),
            (404, org_store.UNKNOWN_USER),
            id="updated-user-nul",
        ),
        pytest.param(
            lambda session: org_store.set_team_access(
                session, ACTOR, "T000\x001", set(), expected_access_version=1
            ),
            (404, UNKNOWN_TEAM),
            id="access-team-nul",
        ),
        pytest.param(
            lambda session: org_store.set_team_access(
                session, ACTOR, "T0001", {"seed-\x00"}, expected_access_version=1
            ),
            (422, org_store.UNKNOWN_SOURCE),
            id="access-source-nul",
        ),
    ],
)
async def test_control_characters_are_refused_before_anything_is_written(
    settings: Settings, write: Write, expected: tuple[int, str]
) -> None:
    async with org_session(settings) as session:
        # When an org write gets a NUL, which PostgreSQL can't store, another control character
        # or a lone surrogate
        refused = await refusal(write(session))
        events = await org_events(session)
        numbers = await sequence(session)

        # And a valid Team is created afterwards in the same transaction
        created = await new_team(session)

    # Then the write is refused with its field's sentence, or 404 for a target that can't exist
    assert refused == expected

    # And it wrote nothing and took no Team number, so the transaction stayed usable
    assert (events, numbers, created.node.id) == ([], (1, True), "T0002")


async def test_a_new_team_and_its_data_source_commit_together(settings: Settings) -> None:
    database = Database(settings)
    try:
        # Given a transaction that has created a Team and sees both it and its source
        async with database.sessions() as session:
            pending = await session.begin()
            rolled_back = await new_team(session)
            inside = await org_store.team_record(session, rolled_back.node.id)
            inside_sources = [source.id for source in await org_store.list_sources(session)]

            # When it rolls back
            await pending.rollback()

        async with database.sessions() as session:
            after = await org_store.team_record(session, rolled_back.node.id)
            after_sources = [source.id for source in await org_store.list_sources(session)]

        # And when another Team is created and committed
        async with database.sessions.begin() as session:
            committed = await new_team(session, department="Fraud")
        async with database.sessions() as session:
            stored = await org_store.team_record(session, committed.node.id)
            labels = {source.id: source.label for source in await org_store.list_sources(session)}
    finally:
        await database.close()

    # Then the rolled-back Team left neither itself nor its source
    assert inside is not None and sorted(inside_sources) == ["T0001", rolled_back.node.id]
    assert (after, after_sources) == (None, ["T0001"])

    # And the committed Team exists with its source
    assert stored is not None and stored.node == committed.node
    assert labels == {"T0001": ROOT_LABEL, committed.node.id: team_label(committed.node)}


async def test_a_new_team_needs_an_existing_active_parent(settings: Settings) -> None:
    async with org_session(settings) as session:
        # Given a removed Team under the root
        removed = await new_team(session)
        await org_store.remove_team(session, ACTOR, removed.node.id, expected_version=1)

        # When Teams are added without a parent, under an unknown Team and under the removed one
        missing = await refusal(new_team(session, parent_id=None))
        unknown = await refusal(new_team(session, parent_id="T0099"))
        under_removed = await refusal(new_team(session, parent_id=removed.node.id))
        teams = {record.node.id for record in await org_store.list_teams(session)}

    # Then each is refused with its sentence, and no Team was added
    assert missing == (422, org_store.NEEDS_PARENT)
    assert unknown == (422, UNKNOWN_PARENT)
    assert under_removed == (422, org_store.ADD_UNDER_REMOVED)
    assert teams == {"T0001", removed.node.id}


async def test_moving_into_a_descendant_is_refused_and_the_tree_is_unchanged(
    settings: Settings, org: org_fixture.Org
) -> None:
    async with org_session(settings) as session:
        # Given the D16 org
        before = (await org_store.load_tree(session), await org_store.list_teams(session))

        # When T0002 moves under its child T0003, T0005 under its child T0006, and T0002 under
        # itself
        into_child = await refusal(
            org_store.update_team(session, ACTOR, "T0002", expected_version=1, parent_id="T0003")
        )
        into_global_child = await refusal(
            org_store.update_team(session, ACTOR, "T0005", expected_version=1, parent_id="T0006")
        )
        under_itself = await refusal(
            org_store.update_team(session, ACTOR, "T0002", expected_version=1, parent_id="T0002")
        )
        after = (await org_store.load_tree(session), await org_store.list_teams(session))
        events = await org_events(session)

    # Then each move is refused, and the tree, the versions and the event log are unchanged
    assert into_child == into_global_child == (422, UNDER_DESCENDANT)
    assert under_itself == (422, UNDER_ITSELF)
    assert after == before
    assert before[0] == org.tree
    assert len(events) == D16_EVENTS


async def test_the_root_cannot_move(settings: Settings, org: org_fixture.Org) -> None:
    async with org_session(settings) as session:
        # Given the D16 org; when its root moves under T0002
        moved = await refusal(
            org_store.update_team(session, ACTOR, "T0001", expected_version=1, parent_id="T0002")
        )
        root = await org_store.team_record(session, "T0001")

    # Then it is refused, and the root keeps no parent and its version
    assert moved == (422, ROOT_CANNOT_MOVE)
    assert root is not None and (root.node.parent_id, root.version) == (None, 1)


async def test_a_stale_team_version_is_refused(settings: Settings, org: org_fixture.Org) -> None:
    async with org_session(settings) as session:
        # Given T0004 edited once, from version 1 to 2
        edited = await org_store.update_team(
            session, ACTOR, "T0004", expected_version=1, department="Fraud"
        )

        # When it is edited and removed again with version 1, and an unknown Team is edited
        stale_edit = await refusal(
            org_store.update_team(session, ACTOR, "T0004", expected_version=1, region="EMEA")
        )
        stale_removal = await refusal(
            org_store.remove_team(session, ACTOR, "T0004", expected_version=1)
        )
        unknown_edit = await refusal(
            org_store.update_team(session, ACTOR, "T0099", expected_version=1, region="EMEA")
        )
        unknown_removal = await refusal(
            org_store.remove_team(session, ACTOR, "T0099", expected_version=1)
        )
        current = await org_store.team_record(session, "T0004")

    # Then the stale writes get 409, the unknown Team 404, and T0004 keeps the first edit only
    assert edited.version == 2
    assert stale_edit == stale_removal == (409, org_store.TEAM_CHANGED)
    assert unknown_edit == unknown_removal == (404, UNKNOWN_TEAM)
    assert current is not None
    assert (current.node.department, current.node.region, current.version) == ("Fraud", "APAC", 2)


async def test_editing_a_team_relabels_its_data_source(
    settings: Settings, org: org_fixture.Org
) -> None:
    async with org_session(settings) as session:
        # When T0004's department and region change, with spaces around the department
        edited = await org_store.update_team(
            session, ACTOR, "T0004", expected_version=1, department="  Fraud  ", region="EMEA"
        )
        # And then the same department is saved again
        unchanged = await org_store.update_team(
            session, ACTOR, "T0004", expected_version=2, department="Fraud"
        )
        labels = {source.id: source.label for source in await org_store.list_sources(session)}

    # Then the Team is stored trimmed at version 2, and its data source carries the new label
    assert edited.node == TeamNode("T0004", "T0001", "Fraud", "Singapore", "EMEA", "read")
    assert edited.version == 2
    assert labels["T0004"] == "Fraud Singapore EMEA (T0004)"

    # And saving nothing new keeps the version
    assert unchanged == edited


async def test_removing_a_team_with_active_child_teams_or_users_is_refused(
    settings: Settings, org: org_fixture.Org
) -> None:
    async with org_session(settings) as session:
        # When T0002 (child Team T0003), T0004 (active user vic) and the root are removed
        with_children = await refusal(
            org_store.remove_team(session, ACTOR, "T0002", expected_version=1)
        )
        with_users = await refusal(
            org_store.remove_team(session, ACTOR, "T0004", expected_version=1)
        )
        root = await refusal(org_store.remove_team(session, ACTOR, "T0001", expected_version=1))
        teams = await org_store.list_teams(session)

        # And when vic is deactivated, T0004 has no active user left and is removed
        await org_store.update_user(session, ACTOR, "vic", expected_version=1, active=False)
        removed = await org_store.remove_team(session, ACTOR, "T0004", expected_version=1)
        again = await refusal(org_store.remove_team(session, ACTOR, "T0004", expected_version=2))

    # Then each refusal names its reason, and no Team was removed by them
    assert with_children == (422, HAS_CHILD_TEAMS)
    assert with_users == (422, HAS_ACTIVE_USERS)
    assert root == (422, ROOT_CANNOT_BE_REMOVED)
    assert not any(record.node.removed for record in teams)

    # And an inactive user does not keep a Team, while a removed Team cannot be removed twice
    assert removed.node.removed and removed.version == 2
    assert again == (422, ALREADY_REMOVED)


async def test_a_soft_removed_team_keeps_its_data_source_and_the_grants_that_name_it(
    settings: Settings, org: org_fixture.Org
) -> None:
    async with org_session(settings) as session:
        # Given T0007, which T0001 reads and which reads seed-spf
        added = await new_team(session)
        root_access = await org_store.team_access(session, "T0001")
        assert root_access is not None
        await org_store.set_team_access(
            session,
            ACTOR,
            "T0001",
            root_access.grants | {"T0007"},
            expected_access_version=root_access.access_version,
        )
        await org_store.set_team_access(
            session, ACTOR, "T0007", {"seed-spf"}, expected_access_version=1
        )

        # When T0007 is removed
        removed = await org_store.remove_team(session, ACTOR, "T0007", expected_version=1)
        labels = {source.id: source.label for source in await org_store.list_sources(session)}
        grants = await org_store.load_grants(session)
        removed_at = await session.scalar(
            select(org_rows.TeamRow.removed_at).where(org_rows.TeamRow.id == "T0007")
        )
        readable = await org_store.readable(session, "T0007")
        tree = await org_store.load_tree(session)

        # And it is edited, moved and given other access afterwards
        edit = await refusal(
            org_store.update_team(session, ACTOR, "T0007", expected_version=2, department="New")
        )
        move = await refusal(
            org_store.update_team(session, ACTOR, "T0007", expected_version=2, parent_id="T0002")
        )
        access = await refusal(
            org_store.set_team_access(session, ACTOR, "T0007", set(), expected_access_version=2)
        )

    # Then the Team is soft-removed, and its id stays a data source labelled as removed
    assert added.node.id == "T0007"
    assert removed.node.removed and removed.version == 2 and removed_at is not None
    assert tree.nodes["T0007"].removed
    assert labels["T0007"] == "Ops Singapore APAC (T0007) (removed)"

    # And every grant naming it, in either direction, stays; but it reads nothing any more
    assert "T0007" in grants["T0001"]
    assert grants["T0007"] == frozenset({"seed-spf"})
    assert readable == frozenset()

    # And a removed Team can no longer be edited, moved or given access
    assert edit == access == (422, org_store.REMOVED_TEAM_LOCKED)
    assert move == (422, REMOVED_CANNOT_MOVE)


async def test_the_last_active_admin_cannot_be_deactivated_or_demoted(settings: Settings) -> None:
    async with org_session(settings) as session:
        # Given local-developer as the only active admin, beside kim, an inactive admin
        await new_user(session, "kim", is_admin=True, active=False)

        # When local-developer is deactivated, or demoted
        deactivated = await refusal(
            org_store.update_user(
                session, ACTOR, "local-developer", expected_version=1, active=False
            )
        )
        demoted = await refusal(
            org_store.update_user(
                session, ACTOR, "local-developer", expected_version=1, is_admin=False
            )
        )
        kept = await org_store.user_record(session, "local-developer")

        # And when kim is reactivated, then local-developer can be demoted
        await org_store.update_user(session, ACTOR, "kim", expected_version=1, active=True)
        demoted_now = await org_store.update_user(
            session, ACTOR, "local-developer", expected_version=1, is_admin=False
        )

        # And kim, now the last active admin, cannot be deactivated
        last = await refusal(
            org_store.update_user(session, ACTOR, "kim", expected_version=2, active=False)
        )

    # Then both changes to the only active admin were refused, leaving it as it was
    assert deactivated == demoted == (409, org_store.LAST_ADMIN)
    assert kept is not None and (kept.is_admin, kept.active, kept.version) == (True, True, 1)

    # And with a second active admin the demotion worked, until that one was the last
    assert (demoted_now.is_admin, demoted_now.active, demoted_now.version) == (False, True, 2)
    assert last == (409, org_store.LAST_ADMIN)


async def test_staff_ids_follow_the_d6_pattern_and_are_unique_ignoring_case(
    settings: Settings,
) -> None:
    longest = "K" + "x" * 39
    async with org_session(settings) as session:
        # Given ana
        ana = await new_user(session, "ana")

        # When users are created with ids outside the D6 pattern, ids already taken in another
        # case, and the system's own actor names
        bad = [
            await refusal(new_user(session, staff_id))
            for staff_id in ("bad id!", "-ana", "a" * 41, "ana\n", "")
        ]
        taken = [
            await refusal(new_user(session, staff_id))
            for staff_id in ("ANA", "Ana", "LOCAL-DEVELOPER")
        ]
        reserved = [
            await refusal(new_user(session, staff_id))
            for staff_id in ("System", "operator", "PROVIDER", "ai-administrator")
        ]

        # And with ids that follow the pattern
        accepted = [await new_user(session, staff_id) for staff_id in ("Kim.Lee_2-x", longest)]
        users = {record.staff_id for record in await org_store.list_users(session)}

    # Then the pattern, uniqueness ignoring case and the reserved names are enforced
    assert ana.staff_id == "ana"
    assert bad == [(422, org_store.STAFF_ID_FORMAT)] * 5
    assert taken == [(409, org_store.STAFF_ID_TAKEN)] * 3
    assert reserved == [(422, org_store.STAFF_ID_RESERVED)] * 4

    # And accepted ids are stored as given
    assert [record.staff_id for record in accepted] == ["Kim.Lee_2-x", longest]
    assert users == {"local-developer", "ana", "Kim.Lee_2-x", longest}


async def test_sign_in_emails_are_stored_lower_case_and_unique(settings: Settings) -> None:
    async with org_session(settings) as session:
        # Given ana with a mixed-case e-mail inside spaces, and ben with a blank one
        ana = await new_user(session, "ana", sign_in_email="  Ana@Example.ORG ")
        ben = await new_user(session, "ben", sign_in_email="   ")

        # When cara takes ana's e-mail in another case, or a malformed one, and ben takes ana's
        taken = await refusal(new_user(session, "cara", sign_in_email="ANA@example.org"))
        malformed = [
            await refusal(new_user(session, "cara", sign_in_email=email))
            for email in (
                "no-at-sign",
                "a@b@example.org",
                "a b@example.org",
                "@example.org",
                "ana@",
                "a@" + "b" * 253,
            )
        ]
        taken_by_update = await refusal(
            org_store.update_user(
                session, ACTOR, "ben", expected_version=1, sign_in_email="ana@EXAMPLE.org"
            )
        )
        found = await org_store.user_by_email(session, "ana@example.org")

    # Then e-mails are stored trimmed and lower-case, and a blank one counts as none
    assert ana.sign_in_email == "ana@example.org"
    assert ben.sign_in_email is None

    # And an e-mail belongs to one user only, ignoring case, and must look like an e-mail
    assert taken == taken_by_update == (409, org_store.EMAIL_TAKEN)
    assert malformed == [(422, org_store.EMAIL_FORMAT)] * 6
    assert found is not None and found.staff_id == "ana"


async def test_display_names_are_trimmed_and_1_to_120_characters(settings: Settings) -> None:
    async with org_session(settings) as session:
        # When users are named with spaces around the name, 120 characters, nothing or 121
        ana = await new_user(session, "ana", display_name="  Ana Lim  ")
        ben = await new_user(session, "ben", display_name="B" * 120)
        refused = [
            await refusal(new_user(session, "cara", display_name=name))
            for name in ("", "   ", "C" * 121)
        ]
        renamed = await refusal(
            org_store.update_user(session, ACTOR, "ana", expected_version=1, display_name="  ")
        )

    # Then names are stored trimmed, and only 1 to 120 characters are accepted
    assert ana.display_name == "Ana Lim"
    assert len(ben.display_name) == 120
    assert refused == [(422, org_store.DISPLAY_NAME_LENGTH)] * 3
    assert renamed == (422, org_store.DISPLAY_NAME_LENGTH)


async def test_users_cannot_join_an_unknown_or_removed_team(settings: Settings) -> None:
    async with org_session(settings) as session:
        # Given a removed Team
        gone = await new_team(session)
        await org_store.remove_team(session, ACTOR, gone.node.id, expected_version=1)

        # When ana is created in an unknown Team and in the removed one, then in the root
        unknown = await refusal(new_user(session, "ana", team_id="T0099"))
        removed = await refusal(new_user(session, "ana", team_id=gone.node.id))
        ana = await new_user(session, "ana", team_id="T0001")

        # And when she is moved to those Teams, and then out of every Team
        moved_unknown = await refusal(
            org_store.update_user(session, ACTOR, "ana", expected_version=1, team_id="T0099")
        )
        moved_removed = await refusal(
            org_store.update_user(session, ACTOR, "ana", expected_version=1, team_id=gone.node.id)
        )
        left = await org_store.update_user(session, ACTOR, "ana", expected_version=1, team_id=None)

    # Then unknown and removed Teams are refused, and leaving every Team is allowed
    assert unknown == moved_unknown == (422, UNKNOWN_TEAM)
    assert removed == moved_removed == (422, org_store.JOIN_REMOVED)
    assert (ana.team, ana.readable) == (ROOT, frozenset({"T0001"}))
    assert (left.team, left.readable, left.version) == (None, frozenset(), 2)


async def test_a_user_whose_team_was_removed_cannot_become_active_in_it(
    settings: Settings,
) -> None:
    async with org_session(settings) as session:
        # Given T0002 with two inactive users, removed as D6 allows a Team without active users
        gone = await new_team(session)
        for staff_id in ("uma", "val"):
            await new_user(session, staff_id, team_id=gone.node.id, active=False)
        removed = await org_store.remove_team(session, ACTOR, gone.node.id, expected_version=1)
        before = await org_events(session)

        # When uma is made active again, keeping the removed Team or naming it again
        kept = await refusal(
            org_store.update_user(session, ACTOR, "uma", expected_version=1, active=True)
        )
        named = await refusal(
            org_store.update_user(
                session, ACTOR, "uma", expected_version=1, active=True, team_id=gone.node.id
            )
        )
        refused_team = await org_store.team_record(session, gone.node.id)
        refused_events = await org_events(session)

        # And when uma, still inactive, is renamed, then made active without a Team, and val is
        # made active in the root
        renamed = await org_store.update_user(
            session, ACTOR, "uma", expected_version=1, display_name="Uma Lim"
        )
        left = await org_store.update_user(
            session, ACTOR, "uma", expected_version=2, active=True, team_id=None
        )
        moved = await org_store.update_user(
            session, ACTOR, "val", expected_version=1, active=True, team_id="T0001"
        )
        team = await org_store.team_record(session, gone.node.id)

    # Then becoming active in the removed Team is refused like joining it, and changes nothing
    assert kept == named == (422, org_store.JOIN_REMOVED)
    assert refused_team is not None
    assert (refused_team.node.removed, refused_team.active_members) == (True, 0)
    assert refused_events == before

    # And an inactive user keeps the removed Team for other edits, and becomes active only
    # without a Team or in another one, so the removed Team never holds an active user
    assert (renamed.team, renamed.active, renamed.version) == (removed.node, False, 2)
    assert (left.team, left.active, left.version) == (None, True, 3)
    assert (moved.team, moved.active, moved.version) == (ROOT, True, 2)
    assert team is not None and team.active_members == 0


async def test_a_stale_user_version_is_refused(settings: Settings, org: org_fixture.Org) -> None:
    async with org_session(settings) as session:
        # Given ana renamed once, from version 1 to 2
        renamed = await org_store.update_user(
            session, ACTOR, "ana", expected_version=1, display_name="Ana Lim"
        )

        # When she is renamed again with version 1, and unknown or differently cased ids are
        # changed
        stale = await refusal(
            org_store.update_user(session, ACTOR, "ana", expected_version=1, display_name="Ana Tan")
        )
        unknown = await refusal(
            org_store.update_user(session, ACTOR, "nobody", expected_version=1, active=False)
        )
        other_case = await refusal(
            org_store.update_user(session, ACTOR, "ANA", expected_version=2, display_name="Ana Tan")
        )
        current = await org_store.user_record(session, "ana")

    # Then the stale write gets 409, the others 404 (targets match exactly), and ana keeps the
    # first rename
    assert renamed.version == 2
    assert stale == (409, org_store.USER_CHANGED)
    assert unknown == other_case == (404, org_store.UNKNOWN_USER)
    assert current is not None and (current.display_name, current.version) == ("Ana Lim", 2)


async def test_access_grants_replace_the_selection_and_bump_the_access_version(
    settings: Settings, org: org_fixture.Org
) -> None:
    async with org_session(settings) as session:
        # Given T0004, which reads seed-mas-tip-off at access version 2
        # When its selection is replaced by its own id, seed-spf and T0003
        replaced = await org_store.set_team_access(
            session, ACTOR, "T0004", ["T0004", "seed-spf", "T0003"], expected_access_version=2
        )
        # And the same selection is saved again
        unchanged = await org_store.set_team_access(
            session, ACTOR, "T0004", {"T0003", "seed-spf"}, expected_access_version=3
        )
        # And a stale version, an unknown source and an unknown Team are tried
        stale = await refusal(
            org_store.set_team_access(session, ACTOR, "T0004", set(), expected_access_version=2)
        )
        unknown_source = await refusal(
            org_store.set_team_access(
                session, ACTOR, "T0004", {"seed-nowhere"}, expected_access_version=3
            )
        )
        unknown_team = await refusal(
            org_store.set_team_access(session, ACTOR, "T0099", set(), expected_access_version=1)
        )
        # And finally every grant is cleared
        cleared = await org_store.set_team_access(
            session, ACTOR, "T0004", (), expected_access_version=3
        )
        record = await org_store.team_record(session, "T0004")

    # Then the selection replaced the grants without the Team's own id, and moved the version on
    assert (replaced.grants, replaced.access_version) == (frozenset({"T0003", "seed-spf"}), 3)

    # And saving it again changed nothing, not even the version
    assert unchanged == replaced

    # And the refusals name their reasons, while clearing worked from the current version
    assert stale == (409, org_store.ACCESS_CHANGED)
    assert unknown_source == (422, org_store.UNKNOWN_SOURCE)
    assert unknown_team == (404, UNKNOWN_TEAM)
    assert (cleared.grants, cleared.access_version) == (frozenset(), 4)

    # And access changes leave the Team's own version alone
    assert record is not None and (record.version, record.access_version) == (1, 4)


async def test_readable_sets_are_the_own_team_and_its_grants_only(
    settings: Settings, org: org_fixture.Org
) -> None:
    seeds = frozenset(SEED_IDS)
    async with org_session(settings) as session:
        # Given the D16 org
        sets = {team_id: await org_store.readable(session, team_id) for team_id in TEAM_IDS}

        # When T0003 is also granted T0004's source
        access = await org_store.team_access(session, "T0003")
        assert access is not None
        await org_store.set_team_access(
            session,
            ACTOR,
            "T0003",
            access.grants | {"T0004"},
            expected_access_version=access.access_version,
        )
        intel = await org_store.readable(session, "T0003")
        narcotics = await org_store.readable(session, "T0002")
        nobody = (
            await org_store.readable(session, None),
            await org_store.readable(session, "T0099"),
        )
        users = {record.staff_id: record.readable for record in await org_store.list_users(session)}

    # Then each Team reads its own source and its explicit grants (D7)
    assert sets["T0003"] == {"T0003", "seed-cnb-surveillance", "seed-spf"}
    assert sets["T0002"] == seeds | {"T0002", "T0003"}
    assert sets["T0004"] == {"T0004", "seed-mas-tip-off"}
    assert sets["T0001"] == sets["T0005"] == sets["T0006"] == EVERY_SOURCE

    # And nothing is inherited through the tree: T0003 reads none of T0002's seed sources, and
    # T0002 does not read what T0003 was granted
    assert intel == {"T0003", "T0004", "seed-cnb-surveillance", "seed-spf"}
    assert "T0004" not in narcotics

    # And no Team, an unknown Team, a user without a Team and an inactive user read nothing
    assert nobody == (frozenset(), frozenset())
    assert users["zoe"] == users["ida"] == frozenset()
    assert (users["ana"], users["ben"], users["vic"]) == (intel, narcotics, sets["T0004"])


async def test_seed_sources_get_the_d7_ids_once(settings: Settings) -> None:
    async with org_session(settings) as session:
        # When "MAS Tip-off" is registered twice, a text category once and a label in spaces once
        first = await org_store.register_seed_source(session, ACTOR, "MAS Tip-off")
        again = await org_store.register_seed_source(session, ACTOR, "MAS Tip-off")
        category = await org_store.register_seed_source(
            session, ACTOR, "mas-str", text_category=True
        )
        trimmed = await org_store.register_seed_source(session, ACTOR, "  ICA  ")

        # And another label for the same id, labels of the wrong length and labels with no slug
        clash = await refusal(org_store.register_seed_source(session, ACTOR, "MAS tip off"))
        lengths = [
            await refusal(org_store.register_seed_source(session, ACTOR, label))
            for label in ("", "   ", "S" * 81)
        ]
        no_slug = await refusal(org_store.register_seed_source(session, ACTOR, "---"))
        not_ascii = await refusal(org_store.register_seed_source(session, ACTOR, "Café"))
        registered = [
            event for event in await org_events(session) if event[1] == "source.registered"
        ]
        stored = {source.id: source for source in await org_store.list_sources(session)}

    # Then the agency gets its D7 id once, the text category the seed-text- form, and the label
    # is stored trimmed
    assert first == again == DataSource("seed-mas-tip-off", "seed", "MAS Tip-off")
    assert category == DataSource("seed-text-mas-str", "seed", "mas-str")
    assert trimmed == DataSource("seed-ica", "seed", "ICA")
    assert set(stored) == {"T0001", "seed-mas-tip-off", "seed-text-mas-str", "seed-ica"}

    # And the refusals name their reasons
    assert clash == (409, org_store.SOURCE_ID_TAKEN)
    assert lengths == [(422, org_store.SOURCE_LABEL_LENGTH)] * 3
    assert no_slug == (422, NO_SLUG)
    assert not_ascii == (422, NOT_ASCII_LETTERS)

    # And registering an existing source again recorded no second event
    assert [(kind, target, payload) for _, kind, target, payload in registered] == [
        ("source.registered", "seed-mas-tip-off", {"kind": "seed", "label": "MAS Tip-off"}),
        ("source.registered", "seed-text-mas-str", {"kind": "seed", "label": "mas-str"}),
        ("source.registered", "seed-ica", {"kind": "seed", "label": "ICA"}),
    ]


async def test_build_d16_makes_the_standard_org(settings: Settings, org: org_fixture.Org) -> None:
    # Given the D16 org
    # When its Teams, users, sources, grants and events are read, and one more Team is added
    async with org_session(settings) as session:
        teams = await org_store.list_teams(session)
        users = await org_store.list_users(session)
        sources = await org_store.list_sources(session)
        grants = await org_store.load_grants(session)
        events = await org_events(session)
        following = await new_team(session)

    # Then the Teams are D16's, at version 1 and access version 2
    assert {
        (n.id, n.parent_id, n.department, n.market, n.region, n.function)
        for n in (record.node for record in teams)
    } == {
        ("T0001", None, "Head office", "Global", "Global", "read_approve"),
        *org_fixture.D16_TEAMS,
    }
    assert {record.node.id: (record.version, record.access_version) for record in teams} == (
        dict.fromkeys(TEAM_IDS, (1, 2))
    )

    # And the users are D16's, with their Teams, admin and active flags and e-mails
    assert {
        user.staff_id: (
            user.display_name,
            user.team.id if user.team else None,
            user.is_admin,
            user.active,
            user.sign_in_email,
        )
        for user in users
    } == {
        "local-developer": ("Local developer", "T0001", True, True, None),
        "ana": ("Ana", "T0003", False, True, "ana@example.org"),
        "ben": ("Ben", "T0002", False, True, "ben@example.org"),
        "cara": ("Cara", "T0001", False, True, "cara@example.org"),
        "vic": ("Vic", "T0004", False, True, "vic@example.org"),
        "gil": ("Gil", "T0005", False, True, "gil@example.org"),
        "hal": ("Hal", "T0006", False, True, "hal@example.org"),
        "zoe": ("Zoe", None, True, True, "zoe@example.org"),
        "ida": ("Ida", "T0003", False, False, "ida@example.org"),
    }

    # And the 15 seed sources carry the seed's labels and the D7 ids, in registration order
    labels = (*org_fixture.AGENCIES, org_fixture.SEED_LABEL, *org_fixture.TEXT_CATEGORIES)
    assert {source.id: source.label for source in sources if source.kind == "seed"} == dict(
        zip(SEED_IDS, labels, strict=True)
    )
    assert org.seed_sources == SEED_IDS

    # And the grants are D16's
    assert grants == {
        "T0001": EVERY_SOURCE - {"T0001"},
        "T0002": frozenset(SEED_IDS) | {"T0003"},
        "T0003": frozenset({"seed-cnb-surveillance", "seed-spf"}),
        "T0004": frozenset({"seed-mas-tip-off"}),
        "T0005": EVERY_SOURCE - {"T0005"},
        "T0006": EVERY_SOURCE - {"T0006"},
    }
    assert org.grants == grants
    assert dict(org.users) == {user.staff_id: user for user in users}

    # And building it recorded 34 events, and the next Team is T0007
    assert len(events) == D16_EVENTS
    assert following.node.id == "T0007"


async def test_the_d16_read_root_variant_sets_t0001_to_read(settings: Settings) -> None:
    # Given the D16 variant whose root is read-only
    variant = await org_fixture.d16(settings, root_function="read")

    async with org_session(settings) as session:
        root = await org_store.team_record(session, "T0001")
        events = await org_events(session)
        labels = {source.id: source.label for source in await org_store.list_sources(session)}

    # Then T0001 reads only, at version 2, after one more event than the standard org
    assert variant.tree.nodes["T0001"].function == "read"
    assert root is not None and (root.node.function, root.version) == ("read", 2)
    assert len(events) == D16_EVENTS + 1
    assert events[-1][1:] == ("team.updated", "T0001", {"function": ["read_approve", "read"]})

    # And its label, grants and members are the standard org's
    assert labels["T0001"] == ROOT_LABEL
    assert variant.grants["T0001"] == EVERY_SOURCE - {"T0001"}
    assert variant.users["cara"].team == root.node


async def test_concurrent_moves_cannot_make_a_cycle(
    settings: Settings, org: org_fixture.Org
) -> None:
    database = Database(settings)
    outcome: dict[str, object] = {}

    async def move_t0006_under_t0004() -> None:
        async with database.sessions.begin() as session:
            try:
                await org_store.update_team(
                    session, ACTOR, "T0006", expected_version=1, parent_id="T0004"
                )
            except org_store.OrgError as error:
                outcome["refused"] = (error.status, error.detail)
        outcome["finished"] = True

    try:
        # Given transaction A, which holds the org lock while it moves T0004 under T0006
        async with database.sessions() as holder:
            held = await holder.begin()
            await org_store.update_team(
                holder, ACTOR, "T0004", expected_version=1, parent_id="T0006"
            )
            with anyio.fail_after(10):
                async with anyio.create_task_group() as group:
                    # When transaction B tries to move T0006 under T0004 meanwhile
                    group.start_soon(move_t0006_under_t0004)
                    await anyio.sleep(0.3)
                    waited = "finished" not in outcome
                    await held.commit()
        async with database.sessions() as session:
            tree = await org_store.load_tree(session)
    finally:
        await database.close()

    # Then B waited for A, saw A's move once A committed, and refused the cycle
    assert waited
    assert outcome == {"refused": (422, UNDER_DESCENDANT), "finished": True}
    assert (tree.nodes["T0004"].parent_id, tree.nodes["T0006"].parent_id) == ("T0006", "T0005")


async def test_admin_add_creates_an_active_system_admin(settings: Settings) -> None:
    # Given an initialized schema
    command = (
        *("admin", "add", "kim", "--name", "Kim Lee"),
        *("--email", "Kim@Example.org", "--team", "T0001"),
    )

    # When the operator adds kim as a system admin, twice
    created = await harbor_cli(settings, *command)
    repeated = await harbor_cli(settings, *command)

    async with org_session(settings) as session:
        kim = await org_store.user_record(session, "kim")
        events = await org_events(session)

    # Then kim is an active admin in T0001 with her e-mail lower-cased
    assert created.exit_code == 0, created.output
    assert created.stdout == "Created system admin kim.\n"
    assert kim is not None
    assert (kim.display_name, kim.sign_in_email, kim.team, kim.is_admin, kim.active) == (
        "Kim Lee",
        "kim@example.org",
        ROOT,
        True,
        True,
    )

    # And the second run changed nothing, so one event by the operator records the creation
    assert repeated.exit_code == 0, repeated.output
    assert repeated.stdout == "System admin kim is already up to date.\n"
    assert [(actor, kind, target) for actor, kind, target, _ in events] == [
        ("operator", "user.created", "kim")
    ]


async def test_admin_add_updates_an_existing_user_and_keeps_omitted_fields(
    settings: Settings, org: org_fixture.Org
) -> None:
    # Given the D16 org
    # When the operator makes "ANA" an admin with a new name, and inactive ida an admin
    updated = await harbor_cli(settings, "admin", "add", "ANA", "--name", "Ana Lee")
    reactivated = await harbor_cli(settings, "admin", "add", "ida", "--name", "Ida")

    async with org_session(settings) as session:
        ana = await org_store.user_record(session, "ana")
        ida = await org_store.user_record(session, "ida")
        events = (await org_events(session))[D16_EVENTS:]

    # Then ana, found ignoring case, is an active admin with the new name, and her e-mail and
    # Team are unchanged
    assert updated.exit_code == 0, updated.output
    assert updated.stdout == "Updated system admin ana.\n"
    assert ana is not None
    assert (ana.display_name, ana.is_admin, ana.active) == ("Ana Lee", True, True)
    assert (ana.sign_in_email, ana.team) == ("ana@example.org", org.users["ana"].team)

    # And ida is active again, as an admin
    assert reactivated.exit_code == 0, reactivated.output
    assert reactivated.stdout == "Updated system admin ida.\n"
    assert ida is not None and (ida.is_admin, ida.active, ida.team) == (
        True,
        True,
        org.users["ida"].team,
    )

    # And each update is one event by the operator, listing what changed
    assert events == [
        (
            "operator",
            "user.updated",
            "ana",
            {"display_name": ["Ana", "Ana Lee"], "is_admin": [False, True]},
        ),
        ("operator", "user.updated", "ida", {"is_admin": [False, True], "active": [False, True]}),
    ]


def test_admin_add_refuses_a_bad_staff_id_with_exit_2_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given settings and a database that must never be reached
    def unreachable(*_: object, **__: object) -> None:
        raise AssertionError("admin add read settings or opened the database")

    monkeypatch.setattr(cli, "Settings", unreachable)
    monkeypatch.setattr(cli, "Database", unreachable)

    # When admin add gets staff ids outside the D6 pattern
    for staff_id in ("bad id!", "a" * 41, "ana\n"):
        result = CliRunner().invoke(cli.app, ["admin", "add", staff_id, "--name", "X"])

        # Then each exits 2 with exactly the staff id sentence on stderr
        assert result.exit_code == 2, result.output
        assert result.stderr == org_store.STAFF_ID_FORMAT + "\n"

    # And without --name it is a usage error, also before anything is read
    unnamed = CliRunner().invoke(cli.app, ["admin", "add", "kim"])
    assert unnamed.exit_code == 2, unnamed.output
    assert "--name" in plain(unnamed.output)


async def test_admin_add_with_an_unknown_team_exits_2(settings: Settings) -> None:
    # Given an initialized schema
    # When admin add names an unknown Team, a reserved staff id or a malformed e-mail
    unknown_team = await harbor_cli(
        settings, "admin", "add", "kim", "--name", "Kim", "--team", "T0099"
    )
    reserved = await harbor_cli(settings, "admin", "add", "System", "--name", "System")
    malformed = await harbor_cli(
        settings, "admin", "add", "kim", "--name", "Kim", "--email", "kim-at-example.org"
    )

    async with org_session(settings) as session:
        users = [record.staff_id for record in await org_store.list_users(session)]
        events = await org_events(session)

    # Then each exits 2 with org_store's sentence on stderr, and nothing was written
    assert unknown_team.exit_code == 2, unknown_team.output
    assert unknown_team.stderr.splitlines() == [UNKNOWN_TEAM]
    assert reserved.exit_code == 2, reserved.output
    assert reserved.stderr.splitlines() == [org_store.STAFF_ID_RESERVED]
    assert malformed.exit_code == 2, malformed.output
    assert malformed.stderr.splitlines() == [org_store.EMAIL_FORMAT]
    assert (users, events) == (["local-developer"], [])


async def test_admin_add_refuses_to_make_a_user_active_in_a_removed_team(
    settings: Settings,
) -> None:
    async with org_session(settings) as session:
        # Given val, inactive in T0002, which was then removed
        gone = await new_team(session)
        await new_user(session, "val", team_id=gone.node.id, active=False)
        await org_store.remove_team(session, ACTOR, gone.node.id, expected_version=1)

    # When the operator makes val a system admin, first without --team and then into T0001
    refused = await harbor_cli(settings, "admin", "add", "val", "--name", "Val")
    async with org_session(settings) as session:
        unchanged = await org_store.user_record(session, "val")
        events = await org_events(session)
    moved = await harbor_cli(settings, "admin", "add", "val", "--name", "Val", "--team", "T0001")
    async with org_session(settings) as session:
        val = await org_store.user_record(session, "val")
        team = await org_store.team_record(session, gone.node.id)

    # Then the first exits 2 with the join sentence, leaving val and the event log as they were
    assert refused.exit_code == 2, refused.output
    assert (refused.stdout, refused.stderr) == ("", org_store.JOIN_REMOVED + "\n")
    assert unchanged is not None
    assert (unchanged.active, unchanged.is_admin, unchanged.version) == (False, False, 1)
    assert [(actor, kind) for actor, kind, _, _ in events] == [
        (ACTOR, "team.created"),
        (ACTOR, "user.created"),
        (ACTOR, "team.removed"),
    ]

    # And the second makes val an active admin in T0001, so T0002 still has no active user
    assert moved.exit_code == 0, moved.output
    assert moved.stdout == "Updated system admin val.\n"
    assert val is not None and (val.team, val.is_admin, val.active) == (ROOT, True, True)
    assert team is not None and (team.node.removed, team.active_members) == (True, 0)


def test_admin_add_before_init_exits_2(ontograph_test_database: str, tmp_path: Path) -> None:
    arguments = ["admin", "add", "kim", "--name", "Kim"]

    # Given an empty schema
    with sync_schema_holding(ontograph_test_database, tmp_path) as empty:
        # When admin add runs against it
        result = CliRunner().invoke(cli.app, arguments, env=cli_environment(empty))

        # Then it exits 2 asking for harbor init, having created nothing
        assert result.exit_code == 2, result.output
        assert result.stderr.splitlines() == ["Run harbor init first"]
        assert anyio.run(relations, empty) == []

    # Given a schema that holds the DDL but that harbor init never set up
    with sync_schema_holding(ontograph_test_database, tmp_path) as ddl_only:
        anyio.run(apply_ddl, ddl_only)

        # When admin add runs against it
        result = CliRunner().invoke(cli.app, arguments, env=cli_environment(ddl_only))

        # Then it also exits 2 asking for harbor init, and adds no user
        assert result.exit_code == 2, result.output
        assert result.stderr.splitlines() == ["Run harbor init first"]
        assert anyio.run(user_count, ddl_only) == 0


def test_grant_is_no_longer_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    # Given settings and a database that must never be reached
    def unreachable(*_: object, **__: object) -> None:
        raise AssertionError("grant read settings or opened the database")

    monkeypatch.setattr(cli, "Settings", unreachable)
    monkeypatch.setattr(cli, "Database", unreachable)

    # When the removed grant command runs
    result = CliRunner().invoke(cli.app, ["grant", "analyst", "viewer"])

    # Then the CLI does not know it
    assert result.exit_code == 2, result.output
    assert "No such command" in result.output


async def test_the_database_keeps_one_root_and_never_removes_it(settings: Settings) -> None:
    database = Database(settings)
    try:
        # When a second active root, a second removed root, and the root's removal are written
        # with raw SQL, each in a transaction of its own
        refusals: list[DBAPIError] = []
        for statement in (SECOND_ROOT, REMOVED_ROOT, REMOVE_ROOT):
            with pytest.raises(DBAPIError) as refused:
                async with database.engine.begin() as connection:
                    await connection.execute(text(statement))
            refusals.append(refused.value)
        async with database.sessions() as session:
            tree = await org_store.load_tree(session)
    finally:
        await database.close()

    # Then the unique root index refuses the second root, the root check refuses a removed root,
    # and the org still loads with its one root
    assert [sqlstate(error) for error in refusals] == ["23505", "23514", "23514"]
    assert "teams_one_root" in str(refusals[0].orig)
    assert all("teams_root_active" in str(error.orig) for error in refusals[1:])
    assert (tree.root_id, list(tree.nodes)) == ("T0001", ["T0001"])


async def test_the_root_is_t0001_even_after_a_bootstrap_rolled_back(
    ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema with only the DDL, where harbor init never ran
    async with schema_holding(ontograph_test_database, tmp_path) as empty:
        database = Database(empty)
        try:
            await database.initialize()

            # When one transaction bootstraps and takes a Team number, then rolls back
            async with database.sessions() as session:
                pending = await session.begin()
                await org_store.bootstrap(session)
                await new_team(session)
                await pending.rollback()

            # And a second transaction bootstraps and commits
            async with database.sessions.begin() as session:
                root = await org_store.bootstrap(session)
            async with database.sessions.begin() as session:
                created = await new_team(session)
                again = await org_store.bootstrap(session)
                events = await org_events(session)
        finally:
            await database.close()

    # Then the root is T0001, and the next Team is T0002
    assert root == again == ROOT
    assert created.node.id == "T0002"

    # And bootstrapping recorded no event, apart from the Team created afterwards
    assert [(kind, target) for _, kind, target, _ in events] == [("team.created", "T0002")]


@pytest.mark.parametrize(
    "members",
    [
        pytest.param(("operator",), id="operator"),
        pytest.param(("local-developer", "System"), id="system-in-another-case"),
        pytest.param(("PROVIDER",), id="provider"),
        pytest.param(("ai-administrator",), id="ai-administrator"),
        pytest.param(("ana", "ANA"), id="repeated-ignoring-case"),
        pytest.param(("bad id!",), id="outside-the-pattern"),
    ],
)
def test_a_backup_refuses_users_without_distinct_unreserved_staff_ids(
    members: tuple[str, ...],
) -> None:
    # When a backup lists a user with a reserved id, one repeated ignoring case, or one outside
    # the D6 pattern
    with pytest.raises(MaintenanceError) as refused:
        backup_of(members)

    # Then the backup is refused with the users sentence
    assert str(refused.value) == USERS_MALFORMED


def test_a_backup_keeps_distinct_unreserved_staff_ids_as_given() -> None:
    # When a backup lists local-developer and staff ids that only resemble the reserved ones
    members = ("local-developer", "Ana", "operator2", "system.admin", "Provider-Lee")
    snapshot = backup_of(members)

    # Then it keeps every user as given
    assert tuple(user.staff_id for user in snapshot.users) == members


async def test_a_restore_never_creates_a_user_with_a_reserved_staff_id(
    settings: Settings, ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a backup of a fresh org whose users gained the operator, with its checksum recomputed
    archive = tmp_path / "reserved-member.json"
    await export_backup(settings, archive)
    envelope = json.loads(archive.read_text())
    payload = json.loads(envelope["payload"])
    payload["users"].append({**payload["users"][0], "staff_id": "operator", "is_admin": False})
    envelope["payload"] = json.dumps(payload)
    envelope["sha256"] = sha256(envelope["payload"].encode()).hexdigest()
    archive.write_text(json.dumps(envelope))

    # When it is restored into an empty schema
    async with schema_holding(ontograph_test_database, tmp_path / "restored") as empty:
        with pytest.raises(MaintenanceError) as refused:
            await import_backup(empty, archive)
        created = await relations(empty)

    # Then the restore is refused before it creates any table, so no user operator exists
    assert str(refused.value) == USERS_MALFORMED
    assert created == []


async def test_helper_members_read_every_source_the_fixture_registers(settings: Settings) -> None:
    async with org_session(settings) as session:
        # Given a helper investigator, whose Team the helper creates
        investigator = await org_fixture.add_member(session, "inv", "investigator")
        helper_team = await org_fixture.investigators(session)
        assert helper_team is not None
        first = (
            await org_store.readable(session, helper_team.id),
            await org_store.readable(session, "T0001"),
        )

        # When the fixture registers ICA, and then adds a Team
        ica = await org_fixture.register_source(session, "ICA")
        after_source = (
            await org_store.readable(session, helper_team.id),
            await org_store.readable(session, "T0001"),
        )
        ops = await org_fixture.add_team(session, "T0001", "Ops", "Test", "Test", "read")
        after_team = (
            await org_store.readable(session, helper_team.id),
            await org_store.readable(session, "T0001"),
        )

        # And a helper reviewer and a helper viewer are added
        reviewer = await org_fixture.add_member(session, "rev", "reviewer")
        viewer = await org_fixture.add_member(session, "watcher", "viewer")
        investigator_now = await org_store.user_record(session, "inv")

    # Then the Investigators Team is T0002, and it and the root read each other's sources
    assert helper_team.id == "T0002"
    assert (investigator.team, helper_team.function) == (helper_team, "read")
    assert first[0] == {"T0002", "T0001"}
    assert "T0002" in first[1]

    # And both read every source and Team the fixture registers or adds afterwards
    assert ica == "seed-ica"
    assert all("seed-ica" in readable for readable in after_source)
    assert all(ops.id in readable for readable in after_team)

    # And members read their Team's set: the investigator the helper Team's, the reviewer the
    # root's, and the viewer, without a Team, nothing
    assert investigator_now is not None and investigator_now.readable == after_team[0]
    assert reviewer.team == ROOT and reviewer.readable == after_team[1]
    assert (viewer.team, viewer.readable) == (None, frozenset())
