from collections.abc import Collection
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, object_sets, source_policy
from harbor.action_contracts import ActionTypeDefinition, DefinitionError
from harbor.action_store import current_types, deprecated_types, resolve
from harbor.auth import Identity, Member
from harbor.change_feed import next_change
from harbor.change_rows import ChangeHeadRow
from harbor.object_set_contracts import BaseSet, ObjectSet
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.source_policy import Visibility, visibility_for
from harbor.store import append_audit, audit, load_workspace, save_workspace
from harbor.trigger_contracts import (
    ActivateTrigger,
    SaveTrigger,
    TriggerDefinition,
    TriggerEntry,
    TriggerFiring,
    validate_trigger,
)
from harbor.trigger_rows import (
    TriggerActivationRow,
    TriggerFiringRow,
    TriggerMemberRow,
    TriggerStateRow,
    TriggerVersionRow,
)
from harbor.viewer_workspace import lineage, proposal_visible

SCAN = 1000


async def effect_action(session: AsyncSession, action_id: str) -> ActionTypeDefinition | None:
    try:
        return await resolve(session, action_id)
    except HTTPException:
        return None


async def check(session: AsyncSession, definition: TriggerDefinition) -> None:
    object_types, link_types = await current_types(session)
    validate_trigger(
        definition,
        object_types=object_types,
        link_types=link_types,
        deprecated=await deprecated_types(session),
        action=await effect_action(session, definition.effect.action),
    )


async def members(
    session: AsyncSession,
    watch: ObjectSet,
    visibility: Visibility,
    among: Collection[str] | None = None,
) -> set[str]:
    maps = await object_sets.type_maps(session)
    ids = object_sets.compile_set(watch, maps.object_types, visibility).subquery()
    statement = select(ids.c.id)
    if among is not None:
        statement = statement.where(ids.c.id.in_(list(among)))
    return set(await session.scalars(statement))


async def replace_members(
    session: AsyncSession, trigger_id: str, object_ids: Collection[str]
) -> None:
    await session.execute(delete(TriggerMemberRow).where(TriggerMemberRow.trigger_id == trigger_id))
    if object_ids:
        await session.execute(
            insert(TriggerMemberRow),
            [{"trigger_id": trigger_id, "object_id": i} for i in object_ids],
        )


async def stored(session: AsyncSession, trigger_id: str, version: int) -> TriggerDefinition | None:
    row = await session.get(TriggerVersionRow, (trigger_id, version))
    return None if row is None else TriggerDefinition.model_validate(row.payload)


async def visible_objects(
    session: AsyncSession, visibility: Visibility, ids: Collection[str]
) -> set[str]:
    if not ids:
        return set()
    statement = select(ObjectRow.id).where(ObjectRow.id.in_(ids))
    return set(await session.scalars(visibility.objects(statement, ObjectRow)))


async def visible_links(
    session: AsyncSession, visibility: Visibility, ids: Collection[str]
) -> set[str]:
    if not ids:
        return set()
    statement = select(LinkRow.id).where(LinkRow.id.in_(ids))
    return set(await session.scalars(visibility.links(statement, LinkRow)))


async def redact(
    session: AsyncSession, visibility: Visibility, definition: TriggerDefinition
) -> TriggerDefinition:
    """The definition without the linked objects the reader can't see (D-52); display only."""
    watch = definition.watch
    if not isinstance(watch, BaseSet) or not watch.linked_to:
        return definition
    named = {item.object_id for item in watch.linked_to}
    shown = await visible_objects(session, visibility, named)
    linked = [item for item in watch.linked_to if item.object_id in shown]
    return definition.model_copy(update={"watch": watch.model_copy(update={"linked_to": linked})})


async def list_triggers(session: AsyncSession, visibility: Visibility) -> list[TriggerEntry]:
    states = {row.id: row for row in await session.scalars(select(TriggerStateRow))}
    latest = dict(
        (
            await session.execute(
                select(TriggerVersionRow.id, func.max(TriggerVersionRow.version)).group_by(
                    TriggerVersionRow.id
                )
            )
        )
        .tuples()
        .all()
    )
    fired: dict[str, datetime] = {}
    for trigger_id in latest:
        rows = await readable_firings(session, visibility, trigger_id)
        if rows:
            fired[trigger_id] = rows[0].at
    entries: list[TriggerEntry] = []
    for trigger_id in sorted(latest):
        state = states.get(trigger_id)
        active = state.active_version if state else None
        shown = await stored(session, trigger_id, active or latest[trigger_id])
        if shown is None:
            continue
        draft = None
        if active is not None and active != latest[trigger_id]:
            draft = await stored(session, trigger_id, latest[trigger_id])
        entries.append(
            TriggerEntry(
                definition=await redact(session, visibility, shown),
                draft=draft and await redact(session, visibility, draft),
                active_version=active,
                latest_version=latest[trigger_id],
                status=state.status if state else "inactive",  # type: ignore[arg-type]
                paused_reason=state.paused_reason if state else None,  # type: ignore[arg-type]
                activated_by=state.activated_by if state else None,
                revision=state.revision if state else 0,
                last_fired_at=fired[trigger_id].isoformat() if trigger_id in fired else None,
            )
        )
    return entries


async def versions(
    session: AsyncSession, trigger_id: str, visibility: Visibility
) -> list[TriggerDefinition]:
    rows = await session.scalars(
        select(TriggerVersionRow)
        .where(TriggerVersionRow.id == trigger_id)
        .order_by(TriggerVersionRow.version.desc())
    )
    return [
        await redact(session, visibility, TriggerDefinition.model_validate(row.payload))
        for row in rows
    ]


async def save_version(
    session: AsyncSession, trigger_id: str, request: SaveTrigger, actor: str
) -> TriggerDefinition:
    if request.definition.id != trigger_id:
        raise HTTPException(422, {"path": "definition.id", "message": "Must match the address"})
    workspace = await load_workspace(session, locked=True, ontology=False)
    replay = await session.scalar(
        select(TriggerVersionRow).where(TriggerVersionRow.request_id == request.request_id)
    )
    if replay is not None:
        saved = TriggerDefinition.model_validate(replay.payload)
        if (
            replay.id != trigger_id
            or replay.created_by != actor
            or saved.model_copy(update={"version": 1})
            != request.definition.model_copy(update={"version": 1})
        ):
            raise HTTPException(409, "Request ID already used for another definition")
        return saved
    try:
        await check(session, request.definition)
    except DefinitionError as exc:
        raise HTTPException(
            422, {"path": f"definition.{exc.path}", "message": exc.message}
        ) from exc
    current = await session.scalar(
        select(func.max(TriggerVersionRow.version)).where(TriggerVersionRow.id == trigger_id)
    )
    definition = request.definition.model_copy(update={"version": (current or 0) + 1})
    session.add(
        TriggerVersionRow(
            id=trigger_id,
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
            workspace, audit(actor, "trigger.saved", f"{trigger_id}:{definition.version}")
        ),
    )
    await next_change(session, "triggers", actor=actor, cause_kind="trigger", cause_id=trigger_id)
    return definition


async def version_author(session: AsyncSession, trigger_id: str, version: int) -> str | None:
    return await session.scalar(
        select(TriggerVersionRow.created_by).where(
            TriggerVersionRow.id == trigger_id, TriggerVersionRow.version == version
        )
    )


async def version_item(
    session: AsyncSession, trigger_id: str, request: ActivateTrigger
) -> approval.ApprovalItem | None:
    """The version an activation judges, read without a lock; the locked decision re-reads it."""
    version = request.version
    if version is None:
        version = await session.scalar(
            select(TriggerStateRow.active_version).where(TriggerStateRow.id == trigger_id)
        )
    if version is None:
        return None
    author = await version_author(session, trigger_id, version)
    if author is None:
        return None
    return approval.creator_item("trigger_version", f"{trigger_id}:{version}", author)


async def reads_named(session: AsyncSession, member: Member, definition: TriggerDefinition) -> bool:
    """Whether the member reads every record the definition names, an unknown id counting as
    unread, so a hidden id and an unknown id get the same decision (the D9 read rule, D-58)."""
    watch = definition.watch
    if not isinstance(watch, BaseSet) or not watch.linked_to:
        return True
    named = {item.object_id for item in watch.linked_to}
    return named <= await visible_objects(session, await visibility_for(session, member), named)


async def judge(
    session: AsyncSession, member: Member, trigger_id: str, version: int | None
) -> None:
    """D9 on the judged version, its author as proposer; with nothing judged, capability only."""
    if version is None:
        await approval.require_capable(session, member, None, shown=True)
        return
    author = await version_author(session, trigger_id, version)
    definition = await stored(session, trigger_id, version)
    if author is None or definition is None:
        raise HTTPException(404, "Trigger version not found")
    await approval.require_approver(
        session,
        member,
        approval.creator_item("trigger_version", f"{trigger_id}:{version}", author),
        reads_all=await reads_named(session, member, definition),
    )


async def activate(
    session: AsyncSession, trigger_id: str, request: ActivateTrigger, member: Member
) -> None:
    await approval.require_capable(
        session, member, await version_item(session, trigger_id, request), shown=True
    )
    workspace = await load_workspace(session, locked=True, ontology=False)
    replay = await session.scalar(
        select(TriggerActivationRow).where(TriggerActivationRow.request_id == request.request_id)
    )
    if replay is not None:
        await judge(session, member, trigger_id, replay.version or replay.previous_version)
        if (
            replay.trigger_id != trigger_id
            or replay.version != request.version
            or replay.actor != member.id
        ):
            raise HTTPException(409, "Request ID already used for another activation")
        return
    state = await session.get(TriggerStateRow, trigger_id, with_for_update=True)
    member = await approval.lock_approver(session, member)
    actor = member.id
    active = state.active_version if state else None
    if request.expected_active_version != active:
        raise HTTPException(409, "The trigger changed; reload")
    paused = state is not None and state.status == "paused"
    if request.version is not None and request.version == active and not paused:
        raise HTTPException(409, "That version is already active")
    await judge(
        session, member, trigger_id, request.version if request.version is not None else active
    )
    seq = await next_change(
        session, "triggers", actor=actor, cause_kind="trigger", cause_id=trigger_id
    )
    if state is None:
        state = TriggerStateRow(id=trigger_id, revision=0)
        session.add(state)
    if request.version is None:
        state.active_version = None
        state.status = "inactive"
        state.paused_reason = None
        await replace_members(session, trigger_id, [])
    else:
        definition = await stored(session, trigger_id, request.version)
        if definition is None:
            raise HTTPException(404, "Trigger version not found")
        try:
            await check(session, definition)
        except DefinitionError as exc:
            raise HTTPException(
                409, f"This version no longer fits the current schema: {exc.message}"
            ) from exc
        visibility = await visibility_for(session, member)
        head = await session.get(ChangeHeadRow, 1)
        state.active_version = request.version
        state.status = "active"
        state.paused_reason = None
        state.activated_by = actor
        state.cursor_seq = seq or 0
        state.epoch = head.epoch if head else ""
        state.readable_sources = sorted(await source_policy.readable_for(session, member))
        state.hour_started = None
        state.fired_in_hour = 0
        state.refused_in_row = 0
        await replace_members(
            session,
            trigger_id,
            await members(session, definition.watch, visibility),
        )
    state.revision = (state.revision or 0) + 1
    session.add(
        TriggerActivationRow(
            trigger_id=trigger_id,
            request_id=request.request_id,
            version=request.version,
            previous_version=active,
            actor=actor,
        )
    )
    await session.flush()
    operation = "trigger.activated" if request.version else "trigger.deactivated"
    await save_workspace(
        session,
        append_audit(workspace, audit(actor, operation, f"{trigger_id}:{request.version or 0}")),
    )


async def readable_firings(
    session: AsyncSession,
    visibility: Visibility,
    trigger_id: str | None = None,
) -> list[TriggerFiringRow]:
    """Recent firings the reader may see: a source-policy reader needs the firing's records and
    every source its condition read (D-14); record-less ones (floods) show to full readers only."""
    statement = select(TriggerFiringRow)
    if trigger_id is not None:
        statement = statement.where(TriggerFiringRow.trigger_id == trigger_id)
    rows = list(
        await session.scalars(
            statement.order_by(TriggerFiringRow.at.desc(), TriggerFiringRow.id).limit(SCAN)
        )
    )
    if visibility.readable is None:
        return rows
    objects = await visible_objects(session, visibility, {r.object_id for r in rows if r.object_id})
    links = await visible_links(session, visibility, {r.link_id for r in rows if r.link_id})
    return [
        row
        for row in rows
        if (row.object_id is None or row.object_id in objects)
        and (row.link_id is None or row.link_id in links)
        and (row.object_id or row.link_id)
        and row.read_sources is not None
        and visibility.allows(row.read_sources)
    ]


async def firings(
    session: AsyncSession, trigger_id: str, visibility: Visibility, limit: int, reader: Identity
) -> list[TriggerFiring]:
    rows = (await readable_firings(session, visibility, trigger_id))[:limit]
    shown: set[str] = {r.proposal_id for r in rows if r.proposal_id}
    if visibility.readable is not None and shown:
        workspace = await load_workspace(session, ontology=False)
        seen = await lineage(session, visibility, reader)
        shown = {p.id for p in workspace.proposals if p.id in shown and proposal_visible(p, seen)}
    return [
        TriggerFiring(
            id=row.id,
            trigger_id=row.trigger_id,
            version=row.version,
            at=row.at.isoformat(),
            object_id=row.object_id,
            link_id=row.link_id,
            outcome=row.outcome,  # type: ignore[arg-type]
            detail=row.detail,
            proposal_id=row.proposal_id if row.proposal_id in shown else None,
        )
        for row in rows
    ]
