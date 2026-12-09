import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Any, Final, Literal

from sqlalchemy import (
    ColumnElement,
    DateTime,
    Row,
    ScalarSelect,
    Select,
    bindparam,
    delete,
    func,
    insert,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.config import SYSTEM_ACTORS
from harbor.database import now
from harbor.maintenance_contracts import (
    BackupAdminEvent,
    BackupDataSource,
    BackupGrant,
    BackupTeam,
    BackupUser,
    OrgArchive,
)
from harbor.org_rows import (
    TEAM_NUMBER,
    DataSourceRow,
    OrgEventRow,
    TeamRow,
    TeamSourceAccessRow,
    UserRow,
)
from harbor.org_rules import (
    FIELD_LENGTH,
    ONE_ROOT,
    STAFF_ID,
    TEAM_FIELDS,
    TEAM_ID,
    UNKNOWN_PARENT,
    UNKNOWN_TEAM,
    DataSource,
    Function,
    OrgRuleError,
    OrgTree,
    TeamNode,
    access_diff,
    readable_sources,
    seed_source_id,
    team_label,
    team_sort_key,
    validate_move,
    validate_new_team,
    validate_remove,
)

STAFF_ID_FORMAT: Final = "Staff ids use letters, digits, dot, underscore or hyphen (up to 40)."
STAFF_ID_RESERVED: Final = "That staff id is reserved for the system."
STAFF_ID_TAKEN: Final = "That staff id is already in use."
DISPLAY_NAME_LENGTH: Final = "Display names must be 1 to 120 characters."
EMAIL_FORMAT: Final = "A sign-in e-mail needs a name, one @ and a domain (up to 254 characters)."
EMAIL_TAKEN: Final = "That sign-in e-mail is already in use."
UNKNOWN_USER: Final = "That user doesn't exist."
USER_CHANGED: Final = "Someone changed this user; reload."
LAST_ADMIN: Final = "At least one active system admin must remain."
JOIN_REMOVED: Final = "Users can't join a removed Team."
NEEDS_PARENT: Final = "A new Team needs a parent Team."
ADD_UNDER_REMOVED: Final = "A Team can't be added under a removed Team."
TEAM_CHANGED: Final = "Someone changed this Team; reload."
REMOVED_TEAM_LOCKED: Final = "A removed Team can't be changed."
ACCESS_CHANGED: Final = "Someone changed this Team's access; reload."
UNKNOWN_SOURCE: Final = "That data source doesn't exist."
SOURCE_LABEL_LENGTH: Final = "Data source labels must be 1 to 80 characters."
SOURCE_ID_TAKEN: Final = "That data source id already has another label."

ROOT: Final = TeamNode("T0001", None, "Head office", "Global", "Global", "read_approve")
LOCAL_DEVELOPER: Final = "local-developer"
DISPLAY_NAME_MAX: Final = 120
EMAIL_MAX: Final = 254
SOURCE_LABEL_MAX: Final = 80
EMAIL: Final = re.compile(r"[^@\s]+@[^@\s]+")
CONTROL: Final = frozenset({"Cc", "Cs"})
TEAM_COLUMNS: Final = (
    TeamRow.id,
    TeamRow.parent_id,
    TeamRow.department,
    TeamRow.market,
    TeamRow.region,
    TeamRow.function,
    TeamRow.removed_at,
)


class OrgError(Exception):
    def __init__(self, status: Literal[404, 409, 422], detail: str) -> None:
        super().__init__(detail)
        self.status: Literal[404, 409, 422] = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class TeamRecord:
    node: TeamNode
    version: int
    access_version: int
    active_members: int


@dataclass(frozen=True, slots=True)
class UserRecord:
    staff_id: str
    display_name: str
    sign_in_email: str | None
    team: TeamNode | None
    is_admin: bool
    active: bool
    version: int
    readable: frozenset[str]


@dataclass(frozen=True, slots=True)
class TeamAccess:
    team: TeamNode
    grants: frozenset[str]
    access_version: int


class Keep(Enum):
    KEEP = "keep"


KEEP: Final = Keep.KEEP


def team_id_for(number: int) -> str:
    return f"T{number:04d}"


def stored_function(value: str) -> Function:
    match value:
        case "read" | "read_approve" | "global_approver":
            return value
        case _:
            raise OrgRuleError(f"Unknown Team function {value!r}.")


def stored_kind(value: str) -> Literal["team", "seed"]:
    match value:
        case "team" | "seed":
            return value
        case _:
            raise OrgRuleError(f"Unknown data source kind {value!r}.")


def team_node(
    team_id: str,
    parent_id: str | None,
    department: str,
    market: str,
    region: str,
    function: str,
    removed_at: datetime | None,
) -> TeamNode:
    return TeamNode(
        team_id,
        parent_id,
        department,
        market,
        region,
        stored_function(function),
        removed_at is not None,
    )


def granted() -> ScalarSelect[str]:
    return (
        select(TeamSourceAccessRow.source_id)
        .where(TeamSourceAccessRow.team_id == TeamRow.id)
        .scalar_subquery()
    )


def member_read() -> Select[tuple[Any, ...]]:
    return select(
        UserRow.staff_id,
        UserRow.display_name,
        UserRow.sign_in_email,
        UserRow.is_admin,
        UserRow.active,
        UserRow.version,
        TeamRow.id.label("team_id"),
        TeamRow.parent_id,
        TeamRow.department,
        TeamRow.market,
        TeamRow.region,
        TeamRow.function,
        TeamRow.removed_at,
        func.array(granted()).label("grants"),
    ).outerjoin(TeamRow, TeamRow.id == UserRow.team_id)


def team_read() -> Select[tuple[Any, ...]]:
    members = (
        select(func.count())
        .select_from(UserRow)
        .where(UserRow.team_id == TeamRow.id, UserRow.active.is_(True))
        .scalar_subquery()
    )
    return select(
        *TEAM_COLUMNS,
        TeamRow.version,
        TeamRow.access_version,
        members.label("active_members"),
    )


def user_from(row: Row[Any]) -> UserRecord:
    team = (
        None
        if row.team_id is None
        else team_node(
            row.team_id,
            row.parent_id,
            row.department,
            row.market,
            row.region,
            row.function,
            row.removed_at,
        )
    )
    readable = (
        readable_sources(team.id, {team.id: frozenset(row.grants or ())})
        if row.active and team is not None and not team.removed
        else frozenset()
    )
    return UserRecord(
        staff_id=row.staff_id,
        display_name=row.display_name,
        sign_in_email=row.sign_in_email,
        team=team,
        is_admin=row.is_admin,
        active=row.active,
        version=row.version,
        readable=readable,
    )


def team_from(row: Row[Any]) -> TeamRecord:
    node = team_node(
        row.id, row.parent_id, row.department, row.market, row.region, row.function, row.removed_at
    )
    return TeamRecord(node, row.version, row.access_version, row.active_members)


async def load_tree(session: AsyncSession) -> OrgTree:
    rows = await session.execute(select(*TEAM_COLUMNS))
    return OrgTree.from_nodes(
        team_node(
            row.id,
            row.parent_id,
            row.department,
            row.market,
            row.region,
            row.function,
            row.removed_at,
        )
        for row in rows
    )


async def load_grants(session: AsyncSession) -> dict[str, frozenset[str]]:
    found: dict[str, set[str]] = {}
    rows = await session.execute(select(TeamSourceAccessRow.team_id, TeamSourceAccessRow.source_id))
    for team_id, source_id in rows.tuples():
        found.setdefault(team_id, set()).add(source_id)
    return {team_id: frozenset(sources) for team_id, sources in found.items()}


async def list_teams(session: AsyncSession) -> list[TeamRecord]:
    records = [team_from(row) for row in await session.execute(team_read())]
    return sorted(records, key=lambda record: team_sort_key(record.node))


async def team_record(session: AsyncSession, team_id: str) -> TeamRecord | None:
    row = (await session.execute(team_read().where(TeamRow.id == team_id))).first()
    return None if row is None else team_from(row)


async def list_users(session: AsyncSession) -> list[UserRecord]:
    records = [user_from(row) for row in await session.execute(member_read())]
    return sorted(records, key=lambda record: record.staff_id.upper())


async def user_record(
    session: AsyncSession, staff_id: str, *, lock: bool = False
) -> UserRecord | None:
    return await read_member(session, UserRow.staff_id == staff_id, lock=lock)


async def user_by_email(
    session: AsyncSession, email: str, *, lock: bool = False
) -> UserRecord | None:
    return await read_member(session, UserRow.sign_in_email == email, lock=lock)


async def find_user(session: AsyncSession, staff_id: str) -> UserRecord | None:
    return await read_member(session, func.upper(UserRow.staff_id) == func.upper(staff_id))


async def read_member(
    session: AsyncSession, where: ColumnElement[bool], *, lock: bool = False
) -> UserRecord | None:
    if lock:
        # Lock first, read after: the read is a new statement, so it sees the users row and its
        # Team as committed once the lock is granted.
        await session.execute(select(UserRow.staff_id).where(where).with_for_update())
    row = (await session.execute(member_read().where(where))).first()
    return None if row is None else user_from(row)


async def list_sources(session: AsyncSession) -> list[DataSource]:
    rows = await session.execute(
        select(DataSourceRow.id, DataSourceRow.kind, DataSourceRow.label, DataSourceRow.team_id)
    )
    sources = [DataSource(row.id, stored_kind(row.kind), row.label, row.team_id) for row in rows]
    return sorted(sources, key=lambda source: source.id)


async def team_access(session: AsyncSession, team_id: str) -> TeamAccess | None:
    row = (
        await session.execute(
            select(
                *TEAM_COLUMNS, TeamRow.access_version, func.array(granted()).label("grants")
            ).where(TeamRow.id == team_id)
        )
    ).first()
    if row is None:
        return None
    node = team_node(
        row.id, row.parent_id, row.department, row.market, row.region, row.function, row.removed_at
    )
    return TeamAccess(node, frozenset(row.grants or ()), row.access_version)


async def readable(session: AsyncSession, team_id: str | None) -> frozenset[str]:
    access = None if team_id is None else await team_access(session, team_id)
    if access is None or access.team.removed:
        return frozenset()
    return readable_sources(access.team.id, {access.team.id: access.grants})


async def lock_org(session: AsyncSession) -> str:
    """The org lock: the root Team's row. Every write takes it before it reads what it checks."""
    root = await session.scalar(
        select(TeamRow.id).where(TeamRow.parent_id.is_(None)).with_for_update()
    )
    if root is None:
        raise OrgRuleError(ONE_ROOT)
    return root


async def share_lock(session: AsyncSession) -> None:
    """The org lock in share mode: decisions read a tree no org write can change meanwhile."""
    await session.execute(
        select(TeamRow.id).where(TeamRow.parent_id.is_(None)).with_for_update(read=True)
    )


async def record_event(
    session: AsyncSession, actor: str, kind: str, target: str, payload: Mapping[str, Any]
) -> None:
    session.add(OrgEventRow(actor=actor, kind=kind, target=target, payload=dict(payload)))
    await session.flush()


async def bootstrap(session: AsyncSession) -> TeamNode:
    if await session.scalar(select(TeamRow.id).limit(1)) is None:
        session.add(
            TeamRow(
                id=ROOT.id,
                parent_id=None,
                department=ROOT.department,
                market=ROOT.market,
                region=ROOT.region,
                function=ROOT.function,
                version=1,
                access_version=1,
            )
        )
        await session.flush()
        session.add(DataSourceRow(id=ROOT.id, kind="team", label=team_label(ROOT), team_id=ROOT.id))
        await session.flush()
        # The root is the literal T0001, never a sequence number, so a rolled-back bootstrap
        # cannot move it; the next Team then gets T0002.
        await session.execute(text("SELECT setval('team_number_seq', 1)"))
    tree = await load_tree(session)
    return tree.nodes[tree.root_id]


async def ensure_local_developer(session: AsyncSession) -> UserRecord:
    root = await lock_org(session)
    found = await find_user(session, LOCAL_DEVELOPER)
    if found is not None:
        return found
    session.add(
        UserRow(
            staff_id=LOCAL_DEVELOPER,
            display_name="Local developer",
            team_id=root,
            is_admin=True,
            active=True,
            version=1,
        )
    )
    await session.flush()
    return await required_user(session, LOCAL_DEVELOPER)


async def export_org(session: AsyncSession) -> OrgArchive:
    teams = sorted(await session.scalars(select(TeamRow)), key=lambda row: int(row.id[1:]))
    users = sorted(await session.scalars(select(UserRow)), key=lambda row: row.staff_id)
    sources = sorted(await session.scalars(select(DataSourceRow)), key=lambda row: row.id)
    grants = sorted(
        (await session.execute(select(TeamSourceAccessRow.team_id, TeamSourceAccessRow.source_id)))
        .tuples()
        .all()
    )
    events = await session.scalars(select(OrgEventRow).order_by(OrgEventRow.id))
    return OrgArchive(
        teams=[
            BackupTeam(
                id=row.id,
                parent_id=row.parent_id,
                department=row.department,
                market=row.market,
                region=row.region,
                function=stored_function(row.function),
                version=row.version,
                access_version=row.access_version,
                created_at=row.created_at.isoformat(),
                removed_at=None if row.removed_at is None else row.removed_at.isoformat(),
            )
            for row in teams
        ],
        users=[
            BackupUser(
                staff_id=row.staff_id,
                display_name=row.display_name,
                sign_in_email=row.sign_in_email,
                team_id=row.team_id,
                is_admin=row.is_admin,
                active=row.active,
                version=row.version,
                created_at=row.created_at.isoformat(),
            )
            for row in users
        ],
        data_sources=[
            BackupDataSource(
                id=row.id,
                kind=stored_kind(row.kind),
                label=row.label,
                team_id=row.team_id,
                created_at=row.created_at.isoformat(),
            )
            for row in sources
        ],
        team_source_access=[
            BackupGrant(team_id=team_id, source_id=source_id) for team_id, source_id in grants
        ],
        admin_events=[
            BackupAdminEvent(
                id=row.id,
                recorded_at=row.recorded_at.isoformat(),
                actor=row.actor,
                kind=row.kind,  # type: ignore[arg-type]
                target=row.target,
                payload=row.payload,
            )
            for row in events
        ],
    )


async def restore_org(session: AsyncSession, archive: OrgArchive) -> None:
    """Rebuild the org of an archive in an empty database, exactly as it was backed up."""
    parents = {team.id: team.parent_id for team in archive.teams}

    def depth(team_id: str) -> int:
        found = 0
        parent = parents[team_id]
        while parent is not None:
            found += 1
            parent = parents[parent]
        return found

    for team in sorted(archive.teams, key=lambda t: (depth(t.id), int(t.id[1:]))):
        session.add(
            TeamRow(
                id=team.id,
                parent_id=team.parent_id,
                department=team.department,
                market=team.market,
                region=team.region,
                function=team.function,
                version=team.version,
                access_version=team.access_version,
                created_at=datetime.fromisoformat(team.created_at),
                removed_at=None
                if team.removed_at is None
                else datetime.fromisoformat(team.removed_at),
            )
        )
        await session.flush()
    highest = max((int(team.id[1:]) for team in archive.teams), default=1)
    await session.execute(text("SELECT setval('team_number_seq', :n)"), {"n": highest})
    for source in archive.data_sources:
        session.add(
            DataSourceRow(
                id=source.id,
                kind=source.kind,
                label=source.label,
                team_id=source.team_id,
                **(
                    {}
                    if source.created_at is None
                    else {"created_at": datetime.fromisoformat(source.created_at)}
                ),
            )
        )
    await session.flush()
    for grant in archive.team_source_access:
        session.add(TeamSourceAccessRow(team_id=grant.team_id, source_id=grant.source_id))
    for user in archive.users:
        session.add(
            UserRow(
                staff_id=user.staff_id,
                display_name=user.display_name,
                sign_in_email=user.sign_in_email,
                team_id=user.team_id,
                is_admin=user.is_admin,
                active=user.active,
                version=user.version,
                created_at=datetime.fromisoformat(user.created_at),
            )
        )
    await session.flush()
    if archive.admin_events:
        # The ids are always generated, so only OVERRIDING SYSTEM VALUE keeps the backed-up ones.
        await session.execute(
            text(
                "INSERT INTO admin_events (id, recorded_at, actor, kind, target, payload) "
                "OVERRIDING SYSTEM VALUE "
                "VALUES (:id, :recorded_at, :actor, :kind, :target, :payload)"
            ).bindparams(
                bindparam("recorded_at", type_=DateTime(timezone=True)),
                bindparam("payload", type_=JSONB),
            ),
            [
                {
                    "id": event.id,
                    "recorded_at": datetime.fromisoformat(event.recorded_at),
                    "actor": event.actor,
                    "kind": event.kind,
                    "target": event.target,
                    "payload": event.payload,
                }
                for event in archive.admin_events
            ],
        )
        await session.execute(
            text("SELECT setval(pg_get_serial_sequence('admin_events', 'id'), :n)"),
            {"n": max(event.id for event in archive.admin_events)},
        )
    await session.flush()


async def create_team(
    session: AsyncSession,
    actor: str,
    *,
    parent_id: str | None,
    department: str,
    market: str,
    region: str,
    function: str,
) -> TeamRecord:
    await lock_org(session)
    tree = await load_tree(session)
    if parent_id is None:
        raise OrgError(422, NEEDS_PARENT)
    parent = tree.nodes.get(parent_id)
    if parent is None:
        raise OrgError(422, UNKNOWN_PARENT)
    if parent.removed:
        raise OrgError(422, ADD_UNDER_REMOVED)
    problem = team_problem(
        {"department": department, "market": market, "region": region, "function": function}
    )
    if problem is not None:
        raise OrgError(422, problem)
    number = await session.scalar(select(TEAM_NUMBER.next_value()))
    if number is None:
        raise OrgRuleError("The Team number sequence returned nothing.")
    node = TeamNode(
        team_id_for(number),
        parent.id,
        department.strip(),
        market.strip(),
        region.strip(),
        stored_function(function),
    )
    session.add(
        TeamRow(
            id=node.id,
            parent_id=node.parent_id,
            department=node.department,
            market=node.market,
            region=node.region,
            function=node.function,
            version=1,
            access_version=1,
        )
    )
    await session.flush()
    session.add(DataSourceRow(id=node.id, kind="team", label=team_label(node), team_id=node.id))
    await session.flush()
    await record_event(
        session,
        actor,
        "team.created",
        node.id,
        {
            "parent_id": node.parent_id,
            "department": node.department,
            "market": node.market,
            "region": node.region,
            "function": node.function,
        },
    )
    return TeamRecord(node, version=1, access_version=1, active_members=0)


async def update_team(
    session: AsyncSession,
    actor: str,
    team_id: str,
    *,
    expected_version: int,
    department: str | None = None,
    market: str | None = None,
    region: str | None = None,
    function: str | None = None,
    parent_id: str | None = None,
) -> TeamRecord:
    await lock_org(session)
    tree = await load_tree(session)
    node = tree.nodes.get(team_id)
    if node is None:
        raise OrgError(404, UNKNOWN_TEAM)
    row = await fresh_team(session, team_id)
    if row.version != expected_version:
        raise OrgError(409, TEAM_CHANGED)
    requested = {
        name: value
        for name, value in (
            ("department", department),
            ("market", market),
            ("region", region),
            ("function", function),
        )
        if value is not None
    }
    if node.removed:
        moved = validate_move(tree, team_id, parent_id) if parent_id is not None else None
        if requested or moved is None:
            raise OrgError(422, REMOVED_TEAM_LOCKED)
        raise OrgError(422, moved)
    merged = {
        "department": node.department,
        "market": node.market,
        "region": node.region,
        "function": node.function,
        **requested,
    }
    problem = team_problem(merged)
    if problem is not None:
        raise OrgError(422, problem)
    new_parent = node.parent_id
    if parent_id is not None and parent_id != node.parent_id:
        problem = validate_move(tree, team_id, parent_id)
        if problem is not None:
            raise OrgError(422, problem)
        new_parent = parent_id
    updated = TeamNode(
        node.id,
        new_parent,
        merged["department"].strip(),
        merged["market"].strip(),
        merged["region"].strip(),
        stored_function(merged["function"]),
    )
    changes: dict[str, list[str | None]] = {
        name: [getattr(node, name), getattr(updated, name)]
        for name in ("parent_id", "department", "market", "region", "function")
        if getattr(node, name) != getattr(updated, name)
    }
    if changes:
        row.parent_id = updated.parent_id
        row.department = updated.department
        row.market = updated.market
        row.region = updated.region
        row.function = updated.function
        row.version += 1
        await relabel(session, updated)
        await session.flush()
        await record_event(session, actor, "team.updated", team_id, changes)
    return await required_team(session, team_id)


async def remove_team(
    session: AsyncSession, actor: str, team_id: str, *, expected_version: int
) -> TeamRecord:
    await lock_org(session)
    tree = await load_tree(session)
    node = tree.nodes.get(team_id)
    if node is None:
        raise OrgError(404, UNKNOWN_TEAM)
    row = await fresh_team(session, team_id)
    if row.version != expected_version:
        raise OrgError(409, TEAM_CHANGED)
    counts = await session.execute(
        select(UserRow.team_id, func.count())
        .where(UserRow.active.is_(True), UserRow.team_id.is_not(None))
        .group_by(UserRow.team_id)
    )
    problem = validate_remove(
        tree, team_id, {team: count for team, count in counts.tuples() if team is not None}
    )
    if problem is not None:
        raise OrgError(422, problem)
    row.removed_at = now()
    row.version += 1
    await relabel(session, replace(node, removed=True))
    await session.flush()
    await record_event(session, actor, "team.removed", team_id, {})
    return await required_team(session, team_id)


async def create_user(
    session: AsyncSession,
    actor: str,
    *,
    staff_id: str,
    display_name: str,
    sign_in_email: str | None = None,
    team_id: str | None = None,
    is_admin: bool = False,
    active: bool = True,
) -> UserRecord:
    checked_staff_id(staff_id)
    name = checked_display_name(display_name)
    email = checked_email(sign_in_email)
    await lock_org(session)
    taken = await session.scalar(
        select(UserRow.staff_id).where(func.upper(UserRow.staff_id) == func.upper(staff_id))
    )
    if taken is not None:
        raise OrgError(409, STAFF_ID_TAKEN)
    if email is not None and await email_owner(session, email) is not None:
        raise OrgError(409, EMAIL_TAKEN)
    if team_id is not None:
        await require_joinable(session, team_id)
    session.add(
        UserRow(
            staff_id=staff_id,
            display_name=name,
            sign_in_email=email,
            team_id=team_id,
            is_admin=is_admin,
            active=active,
            version=1,
        )
    )
    await session.flush()
    await record_event(
        session,
        actor,
        "user.created",
        staff_id,
        {
            "display_name": name,
            "sign_in_email": email,
            "team_id": team_id,
            "is_admin": is_admin,
            "active": active,
        },
    )
    return await required_user(session, staff_id)


async def update_user(
    session: AsyncSession,
    actor: str,
    staff_id: str,
    *,
    expected_version: int,
    display_name: str | Keep = KEEP,
    sign_in_email: str | None | Keep = KEEP,
    team_id: str | None | Keep = KEEP,
    is_admin: bool | Keep = KEEP,
    active: bool | Keep = KEEP,
) -> UserRecord:
    wanted: dict[str, str | bool | None] = {}
    if not isinstance(display_name, Keep):
        wanted["display_name"] = checked_display_name(display_name)
    if not isinstance(sign_in_email, Keep):
        wanted["sign_in_email"] = checked_email(sign_in_email)
    if not isinstance(team_id, Keep):
        wanted["team_id"] = team_id
    if not isinstance(is_admin, Keep):
        wanted["is_admin"] = is_admin
    if not isinstance(active, Keep):
        wanted["active"] = active
    await lock_org(session)
    if not STAFF_ID.fullmatch(staff_id):
        raise OrgError(404, UNKNOWN_USER)
    row = await session.scalar(
        select(UserRow)
        .where(UserRow.staff_id == staff_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise OrgError(404, UNKNOWN_USER)
    if row.version != expected_version:
        raise OrgError(409, USER_CHANGED)
    changes = {
        name: [getattr(row, name), value]
        for name, value in wanted.items()
        if getattr(row, name) != value
    }
    after = {name: new for name, (_, new) in changes.items()}
    email = after.get("sign_in_email")
    if isinstance(email, str):
        owner = await email_owner(session, email)
        if owner is not None and owner != row.staff_id:
            raise OrgError(409, EMAIL_TAKEN)
    # Becoming active in a Team joins it, so a removed Team never regains an active user (D6).
    joining = after.get("team_id", row.team_id if after.get("active") is True else None)
    if isinstance(joining, str):
        await require_joinable(session, joining)
    demoted = after.get("is_admin") is False or after.get("active") is False
    if row.is_admin and row.active and demoted:
        others = await session.scalar(
            select(func.count())
            .select_from(UserRow)
            .where(
                UserRow.is_admin.is_(True),
                UserRow.active.is_(True),
                UserRow.staff_id != row.staff_id,
            )
        )
        if not others:
            raise OrgError(409, LAST_ADMIN)
    if changes:
        for name, (_, value) in changes.items():
            setattr(row, name, value)
        row.version += 1
        await session.flush()
        await record_event(session, actor, "user.updated", row.staff_id, changes)
    return await required_user(session, row.staff_id)


async def set_team_access(
    session: AsyncSession,
    actor: str,
    team_id: str,
    source_ids: Iterable[str],
    *,
    expected_access_version: int,
) -> TeamAccess:
    await lock_org(session)
    access = await team_access(session, team_id) if TEAM_ID.fullmatch(team_id) else None
    if access is None:
        raise OrgError(404, UNKNOWN_TEAM)
    if access.access_version != expected_access_version:
        raise OrgError(409, ACCESS_CHANGED)
    if access.team.removed:
        raise OrgError(422, REMOVED_TEAM_LOCKED)
    chosen = frozenset(source_ids) - {team_id}
    storable = sorted(source_id for source_id in chosen if not has_control(source_id))
    known = (
        set(await session.scalars(select(DataSourceRow.id).where(DataSourceRow.id.in_(storable))))
        if storable
        else set()
    )
    if chosen - known:
        raise OrgError(422, UNKNOWN_SOURCE)
    added, removed = access_diff(access.grants, chosen)
    if not added and not removed:
        return access
    row = await fresh_team(session, team_id)
    if removed:
        await session.execute(
            delete(TeamSourceAccessRow)
            .where(
                TeamSourceAccessRow.team_id == team_id,
                TeamSourceAccessRow.source_id.in_(sorted(removed)),
            )
            .execution_options(synchronize_session=False)
        )
    if added:
        await session.execute(
            insert(TeamSourceAccessRow),
            [{"team_id": team_id, "source_id": source_id} for source_id in sorted(added)],
        )
    row.access_version += 1
    await session.flush()
    await record_event(
        session,
        actor,
        "access.changed",
        team_id,
        {"added": sorted(added), "removed": sorted(removed), "access_version": row.access_version},
    )
    return TeamAccess(access.team, chosen, row.access_version)


async def register_seed_source(
    session: AsyncSession, actor: str, label: str, *, text_category: bool = False
) -> DataSource:
    name = label.strip()
    if not 1 <= len(name) <= SOURCE_LABEL_MAX or has_control(name):
        raise OrgError(422, SOURCE_LABEL_LENGTH)
    try:
        source_id = seed_source_id(name, text_category=text_category)
    except OrgRuleError as error:
        raise OrgError(422, str(error)) from None
    await lock_org(session)
    existing = await session.scalar(
        select(DataSourceRow.label).where(DataSourceRow.id == source_id)
    )
    source = DataSource(source_id, "seed", name)
    if existing is not None:
        if existing == name:
            return source
        raise OrgError(409, SOURCE_ID_TAKEN)
    session.add(DataSourceRow(id=source_id, kind="seed", label=name, team_id=None))
    await session.flush()
    await record_event(
        session, actor, "source.registered", source_id, {"kind": "seed", "label": name}
    )
    return source


def has_control(text: str) -> bool:
    # PostgreSQL can't store NUL, and a lone surrogate can't be encoded, so either would fail the
    # write itself; no org text needs any other control character.
    return any(unicodedata.category(char) in CONTROL for char in text)


def team_problem(fields: Mapping[str, str]) -> str | None:
    problem = validate_new_team(fields)
    if problem is None:
        problem = next(
            (FIELD_LENGTH[name] for name in TEAM_FIELDS if has_control(fields[name].strip())),
            None,
        )
    return problem


def staff_id_problem(staff_id: str) -> str | None:
    if not STAFF_ID.fullmatch(staff_id):
        return STAFF_ID_FORMAT
    if staff_id.casefold() in SYSTEM_ACTORS:
        return STAFF_ID_RESERVED
    return None


def checked_staff_id(staff_id: str) -> None:
    problem = staff_id_problem(staff_id)
    if problem is not None:
        raise OrgError(422, problem)


def checked_display_name(display_name: str) -> str:
    name = display_name.strip()
    if not 1 <= len(name) <= DISPLAY_NAME_MAX or has_control(name):
        raise OrgError(422, DISPLAY_NAME_LENGTH)
    return name


def checked_email(sign_in_email: str | None) -> str | None:
    email = (sign_in_email or "").strip().lower()
    if not email:
        return None
    if len(email) > EMAIL_MAX or not EMAIL.fullmatch(email) or has_control(email):
        raise OrgError(422, EMAIL_FORMAT)
    return email


async def email_owner(session: AsyncSession, email: str) -> str | None:
    return await session.scalar(select(UserRow.staff_id).where(UserRow.sign_in_email == email))


async def require_joinable(session: AsyncSession, team_id: str) -> None:
    if not TEAM_ID.fullmatch(team_id):
        raise OrgError(422, UNKNOWN_TEAM)
    team = (await session.execute(select(TeamRow.removed_at).where(TeamRow.id == team_id))).first()
    if team is None:
        raise OrgError(422, UNKNOWN_TEAM)
    if team.removed_at is not None:
        raise OrgError(422, JOIN_REMOVED)


async def fresh_team(session: AsyncSession, team_id: str) -> TeamRow:
    row = await session.get(TeamRow, team_id, populate_existing=True)
    if row is None:
        raise OrgError(404, UNKNOWN_TEAM)
    return row


async def relabel(session: AsyncSession, node: TeamNode) -> None:
    source = await session.get(DataSourceRow, node.id, populate_existing=True)
    if source is None:
        raise OrgRuleError(f"Team {node.id} has no data source.")
    source.label = team_label(node)


async def required_team(session: AsyncSession, team_id: str) -> TeamRecord:
    record = await team_record(session, team_id)
    if record is None:
        raise OrgError(404, UNKNOWN_TEAM)
    return record


async def required_user(session: AsyncSession, staff_id: str) -> UserRecord:
    record = await user_record(session, staff_id)
    if record is None:
        raise OrgError(404, UNKNOWN_USER)
    return record
