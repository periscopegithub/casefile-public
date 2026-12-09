from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, type_store
from harbor.action_contracts import (
    ActionTypeActivation,
    ActionTypeDefinition,
    ActionTypeEntry,
    ActivateActionType,
    DefinitionError,
    SaveActionType,
    validate_definition,
)
from harbor.action_registry import BUILTINS
from harbor.action_rows import ActionTypeActivationRow, ActionTypeStateRow, ActionTypeVersionRow
from harbor.auth import Member
from harbor.change_feed import next_change
from harbor.ontology_contracts import LinkType, ObjectType
from harbor.ontology_rows import LinkTypeRow, ObjectTypeRow
from harbor.store import append_audit, audit, load_workspace, save_workspace


async def current_types(session: AsyncSession) -> tuple[dict[str, ObjectType], dict[str, LinkType]]:
    object_types: dict[str, ObjectType] = {}
    for row in await session.scalars(select(ObjectTypeRow).order_by(ObjectTypeRow.version)):
        object_types[row.id] = ObjectType.model_validate(row.payload)
    link_types: dict[str, LinkType] = {}
    for row in await session.scalars(select(LinkTypeRow).order_by(LinkTypeRow.version)):
        link_types[row.id] = LinkType.model_validate(row.payload)
    return object_types, link_types


async def deprecated_types(session: AsyncSession) -> frozenset[str]:
    states = await type_store.statuses(session)
    return frozenset(
        type_id
        for (kind, type_id), status in states.items()
        if kind in {"object", "link"} and status == "deprecated"
    )


async def list_types(session: AsyncSession, *, drafts: bool = True) -> list[ActionTypeEntry]:
    entries = [
        ActionTypeEntry(definition=d, builtin=True, active_version=1, latest_version=1)
        for d in BUILTINS.values()
    ]
    states = {
        row.id: row.active_version for row in await session.scalars(select(ActionTypeStateRow))
    }
    latest = dict(
        (
            await session.execute(
                select(ActionTypeVersionRow.id, func.max(ActionTypeVersionRow.version)).group_by(
                    ActionTypeVersionRow.id
                )
            )
        )
        .tuples()
        .all()
    )
    for action_id in sorted(latest):
        active = states.get(action_id)
        if active is None and not drafts:
            continue
        # Proposals always run against the active version; a newer saved version is
        # shown to editors separately so the proposal form never follows a draft.
        shown = active if active is not None else latest[action_id]
        row = await session.get(ActionTypeVersionRow, (action_id, shown))
        if row is None:
            continue
        draft = None
        if drafts and shown != latest[action_id]:
            newest = await session.get(ActionTypeVersionRow, (action_id, latest[action_id]))
            draft = newest and ActionTypeDefinition.stored(newest.payload)
        entries.append(
            ActionTypeEntry(
                definition=ActionTypeDefinition.stored(row.payload),
                draft=draft,
                builtin=False,
                active_version=active,
                latest_version=latest[action_id],
            )
        )
    return entries


async def versions(session: AsyncSession, action_id: str) -> list[ActionTypeDefinition]:
    if action_id in BUILTINS:
        return [BUILTINS[action_id]]
    return [
        ActionTypeDefinition.stored(row.payload)
        for row in await session.scalars(
            select(ActionTypeVersionRow)
            .where(ActionTypeVersionRow.id == action_id)
            .order_by(ActionTypeVersionRow.version.desc())
        )
    ]


async def resolve(
    session: AsyncSession, action_id: str, version: int | None = None
) -> ActionTypeDefinition:
    builtin = BUILTINS.get(action_id)
    if builtin is not None:
        if version not in (None, builtin.version):
            raise HTTPException(409, "Action type version is not active")
        return builtin
    state = await session.get(ActionTypeStateRow, action_id)
    if state is None or state.active_version is None:
        raise HTTPException(422, "Action type is not active")
    if version is not None and version != state.active_version:
        raise HTTPException(409, "Action type version is not active")
    row = await session.get(ActionTypeVersionRow, (action_id, state.active_version))
    if row is None:
        raise HTTPException(409, "Active action type version is missing")
    return ActionTypeDefinition.stored(row.payload)


async def stored_version(
    session: AsyncSession, action_id: str, version: int
) -> ActionTypeDefinition | None:
    if action_id in BUILTINS:
        return BUILTINS[action_id] if version == 1 else None
    row = await session.get(ActionTypeVersionRow, (action_id, version))
    return None if row is None else ActionTypeDefinition.stored(row.payload)


async def save_version(
    session: AsyncSession, action_id: str, request: SaveActionType, actor: str
) -> ActionTypeDefinition:
    if action_id in BUILTINS:
        raise HTTPException(409, "Built-in action types cannot be redefined")
    if request.definition.id != action_id:
        raise HTTPException(422, {"path": "definition.id", "message": "Must match the address"})
    workspace = await load_workspace(session, locked=True, ontology=False)
    replay = await session.scalar(
        select(ActionTypeVersionRow).where(ActionTypeVersionRow.request_id == request.request_id)
    )
    if replay is not None:
        saved = ActionTypeDefinition.stored(replay.payload)
        if replay.id != action_id or saved.model_copy(update={"version": 1}) != (
            request.definition.model_copy(update={"version": 1})
        ):
            raise HTTPException(409, "Request ID already used for another definition")
        return saved
    object_types, link_types = await current_types(session)
    try:
        validate_definition(
            request.definition,
            object_types,
            link_types,
            deprecated=await deprecated_types(session),
        )
    except DefinitionError as exc:
        raise HTTPException(
            422, {"path": f"definition.{exc.path}", "message": exc.message}
        ) from exc
    current = await session.scalar(
        select(func.max(ActionTypeVersionRow.version)).where(ActionTypeVersionRow.id == action_id)
    )
    definition = request.definition.model_copy(update={"version": (current or 0) + 1})
    session.add(
        ActionTypeVersionRow(
            id=action_id,
            version=definition.version,
            request_id=request.request_id,
            payload=definition.model_dump(mode="json"),
            created_by=actor,
        )
    )
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Another version was saved at the same time") from exc
    await save_workspace(
        session,
        append_audit(
            workspace, audit(actor, "action_type.saved", f"{action_id}:{definition.version}")
        ),
    )
    await next_change(session, "actions", actor=actor, cause_kind="action_type", cause_id=action_id)
    return definition


async def version_item(
    session: AsyncSession, action_id: str, request: ActivateActionType
) -> approval.ApprovalItem | None:
    """The version an activation judges, read without a lock; the locked decision re-reads it."""
    if action_id in BUILTINS:
        return None
    version = request.version
    if version is None:
        version = await session.scalar(
            select(ActionTypeStateRow.active_version).where(ActionTypeStateRow.id == action_id)
        )
    if version is None:
        return None
    author = await session.scalar(
        select(ActionTypeVersionRow.created_by).where(
            ActionTypeVersionRow.id == action_id, ActionTypeVersionRow.version == version
        )
    )
    if author is None:
        return None
    return approval.creator_item("action_type_version", f"{action_id}:{version}", author)


async def activations(session: AsyncSession, action_id: str) -> list[ActionTypeActivation]:
    if action_id in BUILTINS:
        return []
    authors = dict(
        (
            await session.execute(
                select(ActionTypeVersionRow.version, ActionTypeVersionRow.created_by).where(
                    ActionTypeVersionRow.id == action_id
                )
            )
        )
        .tuples()
        .all()
    )
    if not authors:
        raise HTTPException(404, "Action type not found")
    rows = await session.scalars(
        select(ActionTypeActivationRow)
        .where(ActionTypeActivationRow.action_type_id == action_id)
        .order_by(ActionTypeActivationRow.seq.desc())
    )
    return [
        ActionTypeActivation(
            version=row.version,
            previous_version=row.previous_version,
            proposed_by=authors.get(row.version or row.previous_version or 0),
            approved_by=row.actor,
            at=row.created_at.isoformat(),
        )
        for row in rows
    ]


async def judge(session: AsyncSession, member: Member, action_id: str, version: int | None) -> None:
    """D9 on the judged version, its author as proposer; definitions name no record (D-21)."""
    author = await session.scalar(
        select(ActionTypeVersionRow.created_by).where(
            ActionTypeVersionRow.id == action_id, ActionTypeVersionRow.version == version
        )
    )
    if author is None:
        raise HTTPException(404, "Action type version not found")
    await approval.require_approver(
        session,
        member,
        approval.creator_item("action_type_version", f"{action_id}:{version}", author),
        reads_all=True,
    )


async def activate(
    session: AsyncSession, action_id: str, request: ActivateActionType, member: Member
) -> ActionTypeEntry:
    await approval.require_capable(
        session, member, await version_item(session, action_id, request), shown=True
    )
    if action_id in BUILTINS:
        raise HTTPException(409, "Built-in action types are always active")
    workspace = await load_workspace(session, locked=True, ontology=False)
    replay = await session.scalar(
        select(ActionTypeActivationRow).where(
            ActionTypeActivationRow.request_id == request.request_id
        )
    )
    state = await session.get(ActionTypeStateRow, action_id, with_for_update=True)
    member = await approval.lock_approver(session, member)
    actor = member.id
    if replay is not None:
        await judge(session, member, action_id, replay.version or replay.previous_version)
        if (
            replay.action_type_id != action_id
            or replay.version != request.version
            or replay.actor != actor
        ):
            raise HTTPException(409, "Request ID already used for another activation")
    else:
        active = state.active_version if state else None
        if request.expected_active_version != active:
            raise HTTPException(409, "Active version changed; reload before activating")
        if request.version == active:
            raise HTTPException(409, "That version is already active")
        await judge(session, member, action_id, request.version or active)
        if request.version is not None:
            definition = await stored_version(session, action_id, request.version)
            if definition is None:
                raise HTTPException(404, "Action type version not found")
            object_types, link_types = await current_types(session)
            try:
                validate_definition(
                    definition,
                    object_types,
                    link_types,
                    deprecated=await deprecated_types(session),
                )
            except DefinitionError as exc:
                raise HTTPException(
                    409, f"This version no longer fits the current types: {exc}"
                ) from exc
        if state is None:
            state = ActionTypeStateRow(id=action_id, revision=0)
            session.add(state)
        state.active_version = request.version
        state.revision = (state.revision or 0) + 1
        session.add(
            ActionTypeActivationRow(
                action_type_id=action_id,
                request_id=request.request_id,
                version=request.version,
                previous_version=active,
                actor=actor,
            )
        )
        await session.flush()
        operation = "action_type.activated" if request.version else "action_type.deactivated"
        await save_workspace(
            session,
            append_audit(workspace, audit(actor, operation, f"{action_id}:{request.version or 0}")),
        )
        await next_change(
            session, "actions", actor=actor, cause_kind="action_type", cause_id=action_id
        )
    entries = await list_types(session)
    return next(e for e in entries if e.definition.id == action_id)
