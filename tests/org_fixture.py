"""The D16 test org and the helper members of ported tests (D-9, D-23), built via org_store.

The helper approver (Task 14 D-14) decides what local-developer drafts: no self-approval.

Not a test module, so it raises RuntimeError: pytest does not rewrite its asserts, and -O
drops them.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetUpload
from harbor.dataset_rows import DatasetUploadRow
from harbor.ontograph_seed_source import AGENCIES as AGENCIES
from harbor.ontograph_seed_source import SEED_LABEL as SEED_LABEL
from harbor.ontograph_seed_source import SEED_SOURCES
from harbor.ontograph_seed_source import TEXT_CATEGORIES as TEXT_CATEGORIES
from harbor.org_rules import Function, OrgTree, TeamNode, team_sort_key
from harbor.store import load_workspace, save_workspace

HelperRole = Literal["viewer", "investigator", "reviewer", "approver"]

ACTOR: Final = "local-developer"
D16_TEAMS: Final = (  # created in this order, so they get T0002..T0006
    ("T0002", "T0001", "Narcotics", "Singapore", "APAC", "read_approve"),
    ("T0003", "T0002", "Intel unit", "Singapore", "APAC", "read"),
    ("T0004", "T0001", "Financial crime", "Singapore", "APAC", "read"),
    ("T0005", "T0001", "Compliance", "Global", "Global", "global_approver"),
    ("T0006", "T0005", "Audit", "Hong Kong", "APAC", "global_approver"),
)
D16_USERS: Final = (  # (staff id, display name, Team, admin, active)
    ("ana", "Ana", "T0003", False, True),
    ("ben", "Ben", "T0002", False, True),
    ("cara", "Cara", "T0001", False, True),
    ("vic", "Vic", "T0004", False, True),
    ("gil", "Gil", "T0005", False, True),
    ("hal", "Hal", "T0006", False, True),
    ("zoe", "Zoe", None, True, True),
    ("ida", "Ida", "T0003", False, False),
)
D16_STAFF_IDS: Final = ("local-developer", *(row[0] for row in D16_USERS))
EVERY_SOURCE_READERS: Final = ("T0001", "T0005", "T0006")
SEED_READERS: Final = (*EVERY_SOURCE_READERS, "T0002")
TOKENS: Final = {sid: f"{sid}-development-token-for-tests-only" for sid, *_ in D16_USERS}
INVESTIGATORS: Final = ("Investigators", "Test", "Test")  # department, market, region
APPROVER: Final = "approver"
APPROVERS: Final = ("Approvers", "Test", "Test")  # global_approver, child of the root
HELPER_TOKENS: Final = {APPROVER: "approver-development-token-for-tests-only"}
APPROVER_HEADERS: Final = MappingProxyType({"Authorization": f"Bearer {HELPER_TOKENS[APPROVER]}"})
D16_FIELDS: Final = {row[0]: row[2:5] for row in D16_TEAMS}
NO_EXTRA: Final[Mapping[str, str]] = MappingProxyType({})


@dataclass(frozen=True)
class Org:
    tree: OrgTree
    users: Mapping[str, org_store.UserRecord]  # the nine D16 users by staff id
    grants: Mapping[str, frozenset[str]]
    seed_sources: tuple[str, ...]  # the 15 ids, in registration order


async def build_d16(session: AsyncSession, *, root_function: Function = "read_approve") -> Org:
    """D16 inside the caller's transaction, right after harbor init and before any helper Team."""
    for expected, parent_id, department, market, region, function in D16_TEAMS:
        created = await org_store.create_team(
            session,
            ACTOR,
            parent_id=parent_id,
            department=department,
            market=market,
            region=region,
            function=function,
        )
        if created.node.id != expected:
            raise RuntimeError(
                f"D16 needs {expected} but got {created.node.id}: build it first, after harbor init"
            )
    seeds: dict[str, str] = {}
    for seed in SEED_SOURCES:
        source = await org_store.register_seed_source(
            session, ACTOR, seed.label, text_category=seed.text_category
        )
        seeds[seed.label] = source.id
    every = frozenset(source.id for source in await org_store.list_sources(session))
    chosen = {
        "T0001": every - {"T0001"},
        "T0002": frozenset(seeds.values()) | {"T0003"},
        "T0003": frozenset({seeds["CNB Surveillance"], seeds["SPF"]}),
        "T0004": frozenset({seeds["MAS Tip-off"]}),
        "T0005": every - {"T0005"},
        "T0006": every - {"T0006"},
    }
    for team_id, sources in chosen.items():
        await org_store.set_team_access(session, ACTOR, team_id, sources, expected_access_version=1)
    for staff_id, display_name, team_id, is_admin, active in D16_USERS:
        await org_store.create_user(
            session,
            ACTOR,
            staff_id=staff_id,
            display_name=display_name,
            sign_in_email=f"{staff_id}@example.org",
            team_id=team_id,
            is_admin=is_admin,
            active=active,
        )
    if root_function != "read_approve":
        await org_store.update_team(
            session, ACTOR, "T0001", expected_version=1, function=root_function
        )
    users: dict[str, org_store.UserRecord] = {}
    for staff_id in D16_STAFF_IDS:
        record = await org_store.user_record(session, staff_id)
        if record is None:
            raise RuntimeError(f"D16 needs {staff_id}; run harbor init in development mode first")
        users[staff_id] = record
    return Org(
        tree=await org_store.load_tree(session),
        users=MappingProxyType(users),
        grants=MappingProxyType(dict(await org_store.load_grants(session))),
        seed_sources=tuple(seeds.values()),
    )


async def d16(settings: Settings, *, root_function: Function = "read_approve") -> Org:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await build_d16(session, root_function=root_function)
    finally:
        await database.close()


def _fields(node: TeamNode) -> tuple[str, str, str]:
    return (node.department, node.market, node.region)


def _helper_team(tree: OrgTree, fields: tuple[str, str, str] = INVESTIGATORS) -> TeamNode | None:
    for node in sorted(tree.nodes.values(), key=team_sort_key):
        if not node.removed and _fields(node) == fields:
            return node
    return None


async def investigators(session: AsyncSession) -> TeamNode | None:
    return _helper_team(await org_store.load_tree(session))


async def approvers(session: AsyncSession) -> TeamNode | None:
    return _helper_team(await org_store.load_tree(session), APPROVERS)


async def default_readers(session: AsyncSession, *, seed: bool) -> tuple[str, ...]:
    tree = await org_store.load_tree(session)
    readers = [tree.root_id]
    for team_id in SEED_READERS[1:] if seed else EVERY_SOURCE_READERS[1:]:
        node = tree.nodes.get(team_id)
        # A helper Team that happens to take a D16 id is not that D16 Team.
        if node is not None and not node.removed and _fields(node) == D16_FIELDS[team_id]:
            readers.append(team_id)
    for fields in (INVESTIGATORS, APPROVERS):
        helper = _helper_team(tree, fields)
        if helper is not None:
            readers.append(helper.id)
    return tuple(readers)


async def _access(
    session: AsyncSession, team_id: str | None, source_id: str
) -> org_store.TeamAccess:
    access = None if team_id is None else await org_store.team_access(session, team_id)
    if access is None:
        raise RuntimeError(f"There is no Team {team_id} to read {source_id}")
    return access


async def grant_source(session: AsyncSession, team_id: str | None, source_id: str) -> None:
    access = await _access(session, team_id, source_id)
    if source_id != access.team.id and source_id not in access.grants:
        await org_store.set_team_access(
            session,
            ACTOR,
            access.team.id,
            access.grants | {source_id},
            expected_access_version=access.access_version,
        )


async def revoke_source(session: AsyncSession, team_id: str | None, source_id: str) -> None:
    access = await _access(session, team_id, source_id)
    if source_id == access.team.id:
        raise RuntimeError(f"Team {source_id} always reads its own source")
    if source_id in access.grants:
        await org_store.set_team_access(
            session,
            ACTOR,
            access.team.id,
            access.grants - {source_id},
            expected_access_version=access.access_version,
        )


async def _grant(session: AsyncSession, source_id: str, readers: Iterable[str]) -> None:
    for team_id in readers:
        await grant_source(session, team_id, source_id)


async def register_source(
    session: AsyncSession,
    label: str,
    *,
    text_category: bool = False,
    readers: Iterable[str] | None = None,
) -> str:
    source = await org_store.register_seed_source(
        session, ACTOR, label, text_category=text_category
    )
    chosen = await default_readers(session, seed=True) if readers is None else tuple(readers)
    await _grant(session, source.id, chosen)
    return source.id


async def register_seed_sources(
    session: AsyncSession, *, readers: Iterable[str] | None = None
) -> tuple[str, ...]:
    """Registers the 15 seed sources (idempotent) and grants each to the readers (Task 17 D-19)."""
    chosen = None if readers is None else tuple(readers)
    return tuple(
        [
            await register_source(
                session, seed.label, text_category=seed.text_category, readers=chosen
            )
            for seed in SEED_SOURCES
        ]
    )


async def add_team(
    session: AsyncSession,
    parent_id: str,
    department: str,
    market: str,
    region: str,
    function: Function,
    *,
    readers: Iterable[str] | None = None,
) -> TeamNode:
    created = await org_store.create_team(
        session,
        ACTOR,
        parent_id=parent_id,
        department=department,
        market=market,
        region=region,
        function=function,
    )
    chosen = await default_readers(session, seed=False) if readers is None else tuple(readers)
    await _grant(session, created.node.id, chosen)
    return created.node


async def _reads_everything(session: AsyncSession, team: TeamNode) -> None:
    access = await org_store.team_access(session, team.id)
    if access is None:
        raise RuntimeError(f"The helper Team {team.id} has no access row")
    every = {source.id for source in await org_store.list_sources(session)}
    await org_store.set_team_access(
        session, ACTOR, team.id, every - {team.id}, expected_access_version=access.access_version
    )


async def _team_for(session: AsyncSession, role: HelperRole) -> str | None:
    match role:
        case "reviewer":
            return (await org_store.load_tree(session)).root_id
        case "investigator":
            team = await investigators(session)
            if team is None:
                root_id = (await org_store.load_tree(session)).root_id
                team = await add_team(session, root_id, *INVESTIGATORS, "read")
                await _reads_everything(session, team)
            return team.id
        case "approver":
            team = await approvers(session)
            if team is None:
                root_id = (await org_store.load_tree(session)).root_id
                team = await add_team(session, root_id, *APPROVERS, "global_approver")
                await _reads_everything(session, team)
            return team.id
        case "viewer":
            return None
        case _:
            raise RuntimeError(f"Unknown helper role {role!r}")


async def add_member(
    session: AsyncSession,
    staff_id: str,
    role: HelperRole = "investigator",
    *,
    display_name: str | None = None,
) -> org_store.UserRecord:
    """D-23: reviewer = the root Team, investigator = the Investigators Team, approver = the
    Approvers Team (global approver, Task 14 D-14), viewer = no Team."""
    team_id = await _team_for(session, role)
    existing = await org_store.user_record(session, staff_id)
    if existing is None:
        return await org_store.create_user(
            session,
            ACTOR,
            staff_id=staff_id,
            display_name=staff_id if display_name is None else display_name,
            team_id=team_id,
        )
    return await org_store.update_user(
        session, ACTOR, staff_id, expected_version=existing.version, team_id=team_id, active=True
    )


async def member(
    settings: Settings, staff_id: str, role: HelperRole = "investigator"
) -> org_store.UserRecord:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await add_member(session, staff_id, role)
    finally:
        await database.close()


async def approver(settings: Settings) -> dict[str, str]:
    """The helper approver, created when missing; its request headers (Task 14 D-14)."""
    await member(settings, APPROVER, "approver")
    return dict(APPROVER_HEADERS)


async def _existing(session: AsyncSession, staff_id: str) -> org_store.UserRecord:
    record = await org_store.user_record(session, staff_id)
    if record is None:
        raise RuntimeError(f"There is no user {staff_id}")
    return record


async def revoke_member(session: AsyncSession, staff_id: str) -> org_store.UserRecord:
    record = await _existing(session, staff_id)
    return await org_store.update_user(
        session, ACTOR, staff_id, expected_version=record.version, team_id=None
    )


async def revoke(settings: Settings, staff_id: str) -> org_store.UserRecord:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await revoke_member(session, staff_id)
    finally:
        await database.close()


async def deactivate(session: AsyncSession, staff_id: str) -> org_store.UserRecord:
    record = await _existing(session, staff_id)
    return await org_store.update_user(
        session, ACTOR, staff_id, expected_version=record.version, active=False
    )


async def team_of(session: AsyncSession, staff_id: str) -> str | None:
    record = await _existing(session, staff_id)
    return None if record.team is None else record.team.id


async def move_to_source(
    session: AsyncSession,
    kind: Literal["evidence", "upload"],
    ids: Iterable[str],
    source_id: str,
) -> None:
    wanted = set(ids)
    if not wanted:
        return
    match kind:
        case "evidence":
            workspace = await load_workspace(session, locked=True, ontology=False)
            missing = wanted - {item.id for item in workspace.evidence}
            if missing:
                raise RuntimeError(f"There is no evidence {sorted(missing)}")
            moved = [
                item.model_copy(update={"data_source_id": source_id}) if item.id in wanted else item
                for item in workspace.evidence
            ]
            await save_workspace(session, workspace.model_copy(update={"evidence": moved}))
        case "upload":
            for upload_id in sorted(wanted):
                row = await session.get(DatasetUploadRow, upload_id)
                if row is None:
                    raise RuntimeError(f"There is no upload {upload_id}")
                upload = DatasetUpload.model_validate_json(row.payload_json)
                row.data_source_id = source_id
                row.payload_json = upload.model_copy(
                    update={"data_source_id": source_id}
                ).model_dump_json()
            await session.flush()
        case _:
            raise RuntimeError(f"Unknown kind {kind!r}")


def development_settings(settings: Settings, *, extra: Mapping[str, str] = NO_EXTRA) -> Settings:
    tokens = {**HELPER_TOKENS, **TOKENS, **extra}
    return settings.model_copy(
        update={"development_users": {sid: SecretStr(token) for sid, token in tokens.items()}}
    )


def token_for(settings: Settings, staff_id: str) -> str:
    if staff_id == "local-developer":
        return settings.development_token.get_secret_value()
    return HELPER_TOKENS[staff_id] if staff_id in HELPER_TOKENS else TOKENS[staff_id]
