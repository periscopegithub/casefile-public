from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.admin_contracts import (
    AccessItem,
    AccessSection,
    CreateTeam,
    CreateUser,
    OrgChart,
    OrgTeam,
    ReplicatePreview,
    ReplicateRequest,
    SetAccess,
    SourceItem,
    TeamAccessView,
    TeamView,
    UpdateTeam,
    UpdateUser,
    UserTeam,
    UserView,
)
from harbor.auth import ADMINS_ONLY, Member, identify, require_admin, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import (
    ACCOUNT_NOT_SET_UP,
    STAFF_ID,
    TEAM_ID,
    UNKNOWN_TEAM,
    DataSource,
    OrgRuleError,
    OrgTree,
    access_diff,
    ancestors,
    approve_capable,
    order_sources,
    replicate_children,
    replicate_parent,
    team_label,
    validate_remove,
)
from harbor.org_store import KEEP, REMOVED_TEAM_LOCKED, UNKNOWN_USER, OrgError

NO_APPROVER_ABOVE: Final = (
    "No Team above this one can approve its changes; only global approvers can."
)
APPROVER_CANNOT_READ: Final = "{label} can approve this Team's changes but can't read its data."
TEAM_ID_MAX: Final = 20


def team_path(team_id: str) -> str:
    # A malformed id answers like an unknown one and never reaches the database.
    if len(team_id) > TEAM_ID_MAX or not TEAM_ID.fullmatch(team_id):
        raise HTTPException(404, UNKNOWN_TEAM)
    return team_id


def staff_path(staff_id: str) -> str:
    if not STAFF_ID.fullmatch(staff_id):
        raise HTTPException(404, UNKNOWN_USER)
    return staff_id


def refusal(error: OrgError) -> HTTPException:
    return HTTPException(error.status, error.detail)


async def locked_admin(session: AsyncSession, user: Member) -> None:
    # The gate read the actor before the org lock; a demotion committed meanwhile must win.
    await org_store.lock_org(session)
    record = await org_store.user_record(session, user.id)
    if record is None or not record.active:
        raise HTTPException(403, ACCOUNT_NOT_SET_UP)
    if not record.is_admin:
        raise HTTPException(403, ADMINS_ONLY)


def member_counts(records: Iterable[org_store.TeamRecord]) -> dict[str, int]:
    return {record.node.id: record.active_members for record in records}


def team_view(record: org_store.TeamRecord, tree: OrgTree, counts: Mapping[str, int]) -> TeamView:
    node = record.node
    return TeamView(
        id=node.id,
        parent_id=node.parent_id,
        label=team_label(node),
        department=node.department,
        market=node.market,
        region=node.region,
        function=node.function,
        active_members=record.active_members,
        version=record.version,
        removed=node.removed,
        remove_refusal=validate_remove(tree, node.id, counts),
    )


def org_chart(records: Sequence[org_store.TeamRecord]) -> OrgChart:
    tree = OrgTree.from_nodes(record.node for record in records)
    counts = member_counts(records)
    by_id = {record.node.id: record for record in records}

    def branch(team_id: str) -> OrgTeam:
        view = team_view(by_id[team_id], tree, counts)
        below = [branch(child) for child in tree.children.get(team_id, ())]
        return OrgTeam(**view.model_dump(), children=below)

    return OrgChart(root=branch(tree.root_id))


async def team_answer(session: AsyncSession, team_id: str) -> TeamView:
    records = await org_store.list_teams(session)
    tree = OrgTree.from_nodes(record.node for record in records)
    record = next((record for record in records if record.node.id == team_id), None)
    if record is None:
        raise HTTPException(404, UNKNOWN_TEAM)
    return team_view(record, tree, member_counts(records))


def user_view(record: org_store.UserRecord) -> UserView:
    team = (
        None
        if record.team is None
        else UserTeam(id=record.team.id, label=team_label(record.team), removed=record.team.removed)
    )
    return UserView(
        staff_id=record.staff_id,
        display_name=record.display_name,
        sign_in_email=record.sign_in_email,
        team=team,
        is_admin=record.is_admin,
        active=record.active,
        version=record.version,
    )


def source_items(
    ids: Iterable[str], sources: Sequence[DataSource], tree: OrgTree
) -> list[SourceItem]:
    chosen = frozenset(ids)
    sections = order_sources([source for source in sources if source.id in chosen], tree)
    return [
        SourceItem(id=source_id, label=label)
        for section in sections
        for source_id, label in section.items
    ]


async def access_view(session: AsyncSession, team_id: str) -> TeamAccessView:
    access = await org_store.team_access(session, team_id)
    if access is None:
        raise HTTPException(404, UNKNOWN_TEAM)
    sources = await org_store.list_sources(session)
    records = await org_store.list_teams(session)
    tree = OrgTree.from_nodes(record.node for record in records)
    record = next(record for record in records if record.node.id == team_id)
    sections = order_sources([source for source in sources if source.id != team_id], tree)
    return TeamAccessView(
        team=team_view(record, tree, member_counts(records)),
        own_source=SourceItem(id=team_id, label=team_label(access.team)),
        sections=[
            AccessSection(
                title=section.title,
                items=[
                    AccessItem(id=source_id, label=label, checked=source_id in access.grants)
                    for source_id, label in section.items
                ],
            )
            for section in sections
        ],
        access_version=access.access_version,
    )


def warnings_for(tree: OrgTree, grants: Mapping[str, frozenset[str]], team_id: str) -> list[str]:
    capable = [node for node in ancestors(tree, team_id) if approve_capable(node)]
    if not capable:
        return [NO_APPROVER_ABOVE]
    return [
        APPROVER_CANNOT_READ.format(label=team_label(node))
        for node in capable
        if team_id not in grants.get(node.id, frozenset())
    ]


def create_admin_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/admin")

    async def admin(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            member = await require_member(session, signed, needs_team=False)
        return require_admin(member)

    @router.get("/org")
    async def org(_: Annotated[Member, Depends(admin)]) -> OrgChart:
        async with database.sessions.begin() as session:
            records = await org_store.list_teams(session)
        return org_chart(records)

    @router.post("/teams", status_code=201)
    async def create_team(user: Annotated[Member, Depends(admin)], body: CreateTeam) -> TeamView:
        async with database.sessions.begin() as session:
            await locked_admin(session, user)
            try:
                record = await org_store.create_team(
                    session,
                    user.id,
                    parent_id=body.parent_id,
                    department=body.department,
                    market=body.market,
                    region=body.region,
                    function=body.function,
                )
            except OrgError as error:
                raise refusal(error) from None
            answer = await team_answer(session, record.node.id)
        return answer

    @router.patch("/teams/{team_id}")
    async def update_team(
        user: Annotated[Member, Depends(admin)], team_id: str, body: UpdateTeam
    ) -> TeamView:
        team_id = team_path(team_id)
        async with database.sessions.begin() as session:
            await locked_admin(session, user)
            try:
                await org_store.update_team(
                    session,
                    user.id,
                    team_id,
                    expected_version=body.expected_version,
                    department=body.department,
                    market=body.market,
                    region=body.region,
                    function=body.function,
                    parent_id=body.parent_id,
                )
            except OrgError as error:
                raise refusal(error) from None
            answer = await team_answer(session, team_id)
        return answer

    @router.delete("/teams/{team_id}")
    async def remove_team(
        user: Annotated[Member, Depends(admin)], team_id: str, expected_version: int
    ) -> TeamView:
        team_id = team_path(team_id)
        async with database.sessions.begin() as session:
            await locked_admin(session, user)
            try:
                await org_store.remove_team(
                    session, user.id, team_id, expected_version=expected_version
                )
            except OrgError as error:
                raise refusal(error) from None
            answer = await team_answer(session, team_id)
        return answer

    @router.get("/users")
    async def users(_: Annotated[Member, Depends(admin)]) -> list[UserView]:
        async with database.sessions.begin() as session:
            records = await org_store.list_users(session)
        return [user_view(record) for record in records]

    @router.post("/users", status_code=201)
    async def create_user(user: Annotated[Member, Depends(admin)], body: CreateUser) -> UserView:
        async with database.sessions.begin() as session:
            await locked_admin(session, user)
            try:
                record = await org_store.create_user(
                    session,
                    user.id,
                    staff_id=body.staff_id,
                    display_name=body.display_name,
                    sign_in_email=body.sign_in_email,
                    team_id=body.team_id,
                    is_admin=body.is_admin,
                )
            except OrgError as error:
                raise refusal(error) from None
        return user_view(record)

    @router.patch("/users/{staff_id}")
    async def update_user(
        user: Annotated[Member, Depends(admin)], staff_id: str, body: UpdateUser
    ) -> UserView:
        staff_id = staff_path(staff_id)
        given = body.model_fields_set
        async with database.sessions.begin() as session:
            await locked_admin(session, user)
            try:
                record = await org_store.update_user(
                    session,
                    user.id,
                    staff_id,
                    expected_version=body.expected_version,
                    display_name=KEEP if body.display_name is None else body.display_name,
                    sign_in_email=body.sign_in_email if "sign_in_email" in given else KEEP,
                    team_id=body.team_id if "team_id" in given else KEEP,
                    is_admin=KEEP if body.is_admin is None else body.is_admin,
                    active=KEEP if body.active is None else body.active,
                )
            except OrgError as error:
                raise refusal(error) from None
        return user_view(record)

    @router.get("/teams/{team_id}/access")
    async def access(_: Annotated[Member, Depends(admin)], team_id: str) -> TeamAccessView:
        team_id = team_path(team_id)
        async with database.sessions.begin() as session:
            await org_store.share_lock(session)
            answer = await access_view(session, team_id)
        return answer

    @router.put("/teams/{team_id}/access")
    async def set_access(
        user: Annotated[Member, Depends(admin)], team_id: str, body: SetAccess
    ) -> TeamAccessView:
        team_id = team_path(team_id)
        async with database.sessions.begin() as session:
            await locked_admin(session, user)
            try:
                await org_store.set_team_access(
                    session,
                    user.id,
                    team_id,
                    body.source_ids,
                    expected_access_version=body.expected_access_version,
                )
            except OrgError as error:
                raise refusal(error) from None
            answer = await access_view(session, team_id)
        return answer

    @router.post("/teams/{team_id}/access/replicate")
    async def replicate(
        _: Annotated[Member, Depends(admin)], team_id: str, body: ReplicateRequest
    ) -> ReplicatePreview:
        team_id = team_path(team_id)
        async with database.sessions.begin() as session:
            await org_store.share_lock(session)
            access = await org_store.team_access(session, team_id)
            if access is None:
                raise HTTPException(404, UNKNOWN_TEAM)
            if access.team.removed:
                raise HTTPException(422, REMOVED_TEAM_LOCKED)
            tree = await org_store.load_tree(session)
            grants = await org_store.load_grants(session)
            sources = await org_store.list_sources(session)
        pick = replicate_parent if body.mode == "parent" else replicate_children
        try:
            now = pick(tree, grants, team_id)
        except OrgRuleError as error:
            raise HTTPException(422, str(error)) from None
        was = access.grants - {team_id}
        added, removed = access_diff(was, now)
        return ReplicatePreview(
            was=source_items(was, sources, tree),
            now=source_items(now, sources, tree),
            added=source_items(added, sources, tree),
            removed=source_items(removed, sources, tree),
            access_version=access.access_version,
        )

    @router.get("/teams/{team_id}/warnings")
    async def warnings(_: Annotated[Member, Depends(admin)], team_id: str) -> list[str]:
        team_id = team_path(team_id)
        async with database.sessions.begin() as session:
            await org_store.share_lock(session)
            tree = await org_store.load_tree(session)
            if team_id not in tree.nodes:
                raise HTTPException(404, UNKNOWN_TEAM)
            grants = await org_store.load_grants(session)
        return warnings_for(tree, grants, team_id)

    return router
