import hashlib
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store, source_policy, trigger_store
from harbor.action_contracts import DefinitionError
from harbor.auth import Identity, require_member
from harbor.change_feed import next_change
from harbor.change_rows import ChangeHeadRow, ChangeSetRow
from harbor.database import SessionFactory, lock_workspace, now
from harbor.ontology_contracts import PropertyAssertion
from harbor.ontology_rows import RecordVersionRow
from harbor.org_rules import approve_capable
from harbor.proposal_service import submit_proposal
from harbor.requests import ProposalRequest
from harbor.schemas import ProposalOrigin
from harbor.source_policy import Visibility, visibility_for
from harbor.store import load_workspace
from harbor.trigger_backup import stand_down
from harbor.trigger_contracts import (
    LINK,
    OBJECT,
    LinkCreated,
    PauseReason,
    PropertyChanged,
    TriggerDefinition,
)
from harbor.trigger_rows import TriggerFiringRow, TriggerMemberRow, TriggerStateRow

logger = logging.getLogger(__name__)
BATCH = 50
PER_CHANGE = 25
REFUSALS = 3
QUIET_CAUSES = frozenset({"migration", "restore", "reset", "setup", "seed"})
# SQLSTATE classes and codes worth another pass: lost connections (08), serialization failures
# and deadlocks (40), exhausted resources (53), lock timeouts (55P03), statement timeouts (57014)
# and server shutdown (57P).
TRANSIENT_STATES = ("08", "40", "53", "55P03", "57014", "57P")


def transient(error: DBAPIError) -> bool:
    state = str(getattr(error.orig, "sqlstate", "") or "")
    return error.connection_invalidated or state.startswith(TRANSIENT_STATES)


@dataclass(frozen=True)
class Change:
    seq: int
    topics: frozenset[str]
    cause_kind: str


@dataclass(frozen=True)
class Candidate:
    record: str
    object_id: str
    link_id: str | None
    source: dict[str, Any] | None
    sources: frozenset[str] = frozenset()


ObjectProperty = tuple[str, str]


@dataclass(frozen=True)
class View:
    values: dict[str, object]
    unread: frozenset[str]


def field(payload: Mapping[str, Any] | None, key: str) -> object:
    return (payload or {}).get(key)


def text_of(payload: Mapping[str, Any] | None, key: str) -> str | None:
    value = field(payload, key)
    return value if isinstance(value, str) else None


def mapping_of(payload: Mapping[str, Any] | None, key: str) -> dict[str, Any] | None:
    value = field(payload, key)
    return value if isinstance(value, dict) else None


async def evaluate_triggers(sessions: SessionFactory, *, batch: int = BATCH) -> int:
    async with sessions() as session:
        keys = list(
            await session.scalars(
                select(TriggerStateRow.id)
                .where(TriggerStateRow.status == "active")
                .order_by(TriggerStateRow.id)
            )
        )
    fired = 0
    for trigger_id in keys:
        try:
            async with sessions.begin() as session:
                fired += await evaluate(session, trigger_id, batch)
        except Exception as exc:  # noqa: BLE001 -- one broken trigger must not stop the others
            if isinstance(exc, DBAPIError) and transient(exc):
                logger.warning("Trigger evaluation will retry: %s", type(exc).__name__)
                continue
            logger.warning("Trigger evaluation failed: %s", type(exc).__name__)
            async with sessions.begin() as session:
                await fail(session, trigger_id)
    return fired


async def fail(session: AsyncSession, trigger_id: str) -> None:
    await lock_workspace(session)
    paused = await session.scalar(
        update(TriggerStateRow)
        .where(
            TriggerStateRow.id == trigger_id,
            TriggerStateRow.status == "active",
        )
        .values(status="paused", paused_reason="effect-failed")
        .returning(TriggerStateRow.id)
        .execution_options(synchronize_session=False)
    )
    if paused is None:
        return
    await next_change(
        session, "triggers", actor="system", cause_kind="trigger", cause_id=trigger_id
    )


@dataclass
class Progress:
    trigger_id: str
    version: int
    activator: str
    cursor_seq: int
    hour_started: datetime | None
    fired_in_hour: int
    refused_in_row: int
    status: str = "active"
    paused_reason: str | None = None
    readable: frozenset[str] = frozenset()


async def evaluate(session: AsyncSession, trigger_id: str, batch: int) -> int:
    behind = await session.scalar(
        select(TriggerStateRow.id)
        .join(ChangeHeadRow, ChangeHeadRow.id == 1)
        .where(
            TriggerStateRow.id == trigger_id,
            (TriggerStateRow.cursor_seq < ChangeHeadRow.seq)
            | (TriggerStateRow.epoch != ChangeHeadRow.epoch),
        )
    )
    if behind is None:
        return 0
    await lock_workspace(session)
    state = await session.scalar(
        select(TriggerStateRow)
        .where(TriggerStateRow.id == trigger_id)
        .with_for_update(skip_locked=True)
    )
    if state is None or state.status != "active" or state.active_version is None:
        return 0
    readable_at_activation = set(state.readable_sources)
    progress = Progress(
        trigger_id=trigger_id,
        version=state.active_version,
        activator=state.activated_by or "",
        cursor_seq=state.cursor_seq,
        hour_started=state.hour_started,
        fired_in_hour=state.fired_in_hour,
        refused_in_row=state.refused_in_row,
    )
    head = await session.get(ChangeHeadRow, 1)
    if head is None or head.epoch != state.epoch:
        await stand_down(session, "restart", trigger_id)
        return 0
    fired = await run(session, progress, readable_at_activation, batch)
    await save(session, progress)
    return fired


async def run(
    session: AsyncSession, progress: Progress, readable_at_activation: set[str], batch: int
) -> int:
    trigger_id = progress.trigger_id
    sets = [
        Change(row.seq, frozenset(row.topics), row.cause_kind)
        for row in await session.scalars(
            select(ChangeSetRow)
            .where(ChangeSetRow.seq > progress.cursor_seq)
            .order_by(ChangeSetRow.seq)
            .limit(batch)
        )
    ]
    if not sets:
        return 0
    definition = await trigger_store.stored(session, trigger_id, progress.version)
    identity = Identity(id=progress.activator)
    await org_store.share_lock(session)
    try:
        member = await require_member(session, identity)
    except HTTPException:
        member = None
    readable = await source_policy.readable_for(session, identity)
    progress.readable = readable
    if definition is None or member is None or not readable_at_activation <= readable:
        return await pause(session, progress, "activator-lost")
    if member.team is None or not approve_capable(member.team):
        return await pause(session, progress, "effect-failed")
    try:
        await trigger_store.check(session, definition)
    except DefinitionError:
        return await pause(session, progress, "definition-invalid")
    visibility = await visibility_for(session, identity)
    fired = 0
    for change in sets:
        progress.cursor_seq = change.seq
        quiet = change.cause_kind in QUIET_CAUSES or "types" in change.topics
        if quiet or change.topics <= {"triggers"}:
            if quiet:
                await trigger_store.replace_members(
                    session,
                    trigger_id,
                    await trigger_store.members(session, definition.watch, visibility),
                )
            continue
        candidates = await candidates_for(session, definition, visibility, change, readable)
        if not candidates:
            continue
        if not within_limits(progress, definition, len(candidates)):
            await record(session, progress, change, None, "skipped", "Paused: too many firings")
            return fired + await pause(session, progress, "flood")
        for candidate in candidates:
            fired += await fire(session, progress, definition, identity, change, candidate)
            if progress.status != "active":
                return fired
    return fired


async def save(session: AsyncSession, progress: Progress, **extra: object) -> None:
    await session.execute(
        update(TriggerStateRow)
        .where(TriggerStateRow.id == progress.trigger_id)
        .values(
            cursor_seq=progress.cursor_seq,
            hour_started=progress.hour_started,
            fired_in_hour=progress.fired_in_hour,
            refused_in_row=progress.refused_in_row,
            status=progress.status,
            paused_reason=progress.paused_reason,
            **extra,
        )
        .execution_options(synchronize_session=False)
    )


async def candidates_for(
    session: AsyncSession,
    definition: TriggerDefinition,
    visibility: Visibility,
    change: Change,
    readable: frozenset[str],
) -> list[Candidate]:
    found = await raw_candidates(session, definition, visibility, change)
    return await with_sources(session, change.seq, found, readable)


async def raw_candidates(
    session: AsyncSession,
    definition: TriggerDefinition,
    visibility: Visibility,
    change: Change,
) -> tuple[list[Candidate], list[RecordVersionRow]]:
    trigger_id = definition.id
    rows = list(
        await session.scalars(
            select(RecordVersionRow)
            .where(RecordVersionRow.change_seq == change.seq)
            .order_by(RecordVersionRow.id)
        )
    )
    touched: dict[str, RecordVersionRow] = {}
    endpoints: set[str] = set()
    for row in rows:
        if row.kind == "object":
            touched[row.record_id] = row
        elif row.kind == "assertion" and (owner := text_of(row.payload, "object_id")):
            endpoints.add(owner)
        elif row.kind == "link":
            endpoints |= {
                end
                for end in (text_of(row.payload, "source_id"), text_of(row.payload, "target_id"))
                if end
            }
    changed = set(touched) | endpoints
    if not changed:
        return [], rows
    now_in = await trigger_store.members(session, definition.watch, visibility, changed)
    before = set(
        await session.scalars(
            select(TriggerMemberRow.object_id).where(
                TriggerMemberRow.trigger_id == trigger_id,
                TriggerMemberRow.object_id.in_(list(changed)),
            )
        )
    )
    await refresh_members(session, trigger_id, changed, now_in)
    proofs = await citable(session, visibility, rows) if definition.effect.cite_source else {}
    condition = definition.condition
    if isinstance(condition, LinkCreated):
        links = await new_links(session, visibility, rows, condition.link_type, now_in, proofs)
        return links, rows
    sources = owner_proofs(rows, proofs)
    if isinstance(condition, PropertyChanged):
        watched = {i: row for i, row in touched.items() if i in now_in}
        moved = await displayed_moves(
            session, visibility, change.seq, watched, condition.properties
        )
        return [Candidate(i, i, None, sources.get(i)) for i in sorted(moved)], rows
    return [Candidate(i, i, None, sources.get(i)) for i in sorted(now_in - before)], rows


def belongs(row: RecordVersionRow, candidate: Candidate) -> bool:
    match row.kind:
        case "object":
            return row.record_id == candidate.object_id
        case "assertion":
            return text_of(row.payload, "object_id") == candidate.object_id
        case "link":
            ends = {text_of(row.payload, "source_id"), text_of(row.payload, "target_id")}
            return row.record_id == candidate.link_id or candidate.object_id in ends
        case _:
            return False


async def with_sources(
    session: AsyncSession,
    seq: int,
    found: tuple[list[Candidate], list[RecordVersionRow]],
    readable: frozenset[str],
) -> list[Candidate]:
    """Each candidate with the activator's sources its condition could have read (D-14)."""
    candidates, rows = found
    if not candidates:
        return []
    earlier = await earlier_versions(session, seq, {c.object_id for c in candidates})
    result: list[Candidate] = []
    for candidate in candidates:
        read = source_policy.payload_sources(earlier.get(candidate.object_id) or {})
        for row in rows:
            if belongs(row, candidate):
                read |= source_policy.payload_sources(row.payload or {})
        result.append(replace(candidate, sources=frozenset(read) & readable))
    return result


async def citable(
    session: AsyncSession, visibility: Visibility, rows: list[RecordVersionRow]
) -> dict[int, dict[str, Any]]:
    """The change's proofs the activator may cite: readable evidence, of a value she reads."""
    proofs = {row.id: p for row in rows if (p := mapping_of(row.payload, "source")) is not None}
    if visibility.readable is None or not proofs:
        return proofs
    cited = {
        str(p["evidence_id"]) for p in proofs.values() if isinstance(p.get("evidence_id"), str)
    }
    readable = await source_policy.readable_evidence_ids(session, visibility, cited)
    kinds = {row.id: row for row in rows}
    return {
        row_id: proof
        for row_id, proof in proofs.items()
        if proof.get("evidence_id") in readable
        and (
            kinds[row_id].kind != "assertion"
            or visibility.reads(text_of(kinds[row_id].payload, "data_source_id"))
        )
    }


def owner_proofs(
    rows: list[RecordVersionRow], proofs: Mapping[int, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    sources: dict[str, dict[str, Any]] = {}
    for row in rows:
        proof = proofs.get(row.id)
        if proof is None:
            continue
        if row.kind == "object":
            sources.setdefault(row.record_id, proof)
        elif row.kind == "assertion" and (owner := text_of(row.payload, "object_id")):
            sources[owner] = proof
    return sources


async def refresh_members(
    session: AsyncSession, trigger_id: str, changed: Collection[str], now_in: set[str]
) -> None:
    await session.execute(
        delete(TriggerMemberRow).where(
            TriggerMemberRow.trigger_id == trigger_id,
            TriggerMemberRow.object_id.in_(list(changed)),
        )
    )
    if now_in:
        await session.execute(
            insert(TriggerMemberRow),
            [{"trigger_id": trigger_id, "object_id": i} for i in now_in],
        )


def primaries(
    payload: Mapping[str, Any] | None, properties: list[str], visibility: Visibility
) -> View:
    values = mapping_of(payload, "properties") or {}
    sources = mapping_of(payload, "property_sources") or {}
    unread = frozenset(
        name
        for name in properties
        if name in values and not visibility.reads(text_of(sources, name))
    )
    return View({name: values.get(name) for name in properties if name not in unread}, unread)


async def earlier_versions(
    session: AsyncSession, seq: int, object_ids: Collection[str]
) -> dict[str, dict[str, Any] | None]:
    rows = await session.execute(
        select(RecordVersionRow.record_id, RecordVersionRow.payload)
        .where(
            RecordVersionRow.kind == "object",
            RecordVersionRow.record_id.in_(list(object_ids)),
            or_(RecordVersionRow.change_seq.is_(None), RecordVersionRow.change_seq < seq),
        )
        .order_by(
            RecordVersionRow.record_id,
            RecordVersionRow.change_seq.desc().nulls_last(),
            RecordVersionRow.id.desc(),
        )
        .distinct(RecordVersionRow.record_id)
    )
    return {record_id: payload for record_id, payload in rows.tuples()}


def held_candidates(
    state: Mapping[str, dict[str, Any] | None], wanted: Collection[ObjectProperty]
) -> dict[ObjectProperty, list[PropertyAssertion]]:
    held: dict[ObjectProperty, list[PropertyAssertion]] = {}
    for payload in state.values():
        if payload is None:
            continue
        candidate = PropertyAssertion.model_validate(payload)
        key = (candidate.object_id, candidate.property_name)
        if key in wanted:
            held.setdefault(key, []).append(candidate)
    return held


async def candidate_states(
    session: AsyncSession, seq: int, wanted: Collection[ObjectProperty]
) -> tuple[
    dict[ObjectProperty, list[PropertyAssertion]], dict[ObjectProperty, list[PropertyAssertion]]
]:
    """Each wanted key's candidates before, then after, the change set, rebuilt from history."""
    payload = RecordVersionRow.payload
    own = select(RecordVersionRow.record_id).where(
        RecordVersionRow.kind == "assertion",
        payload["object_id"].astext.in_(sorted({object_id for object_id, _ in wanted})),
        payload["property_name"].astext.in_(sorted({name for _, name in wanted})),
    )
    rows = await session.execute(
        select(RecordVersionRow.record_id, RecordVersionRow.change_seq, RecordVersionRow.payload)
        .where(
            RecordVersionRow.kind == "assertion",
            RecordVersionRow.record_id.in_(own),
            or_(RecordVersionRow.change_seq.is_(None), RecordVersionRow.change_seq <= seq),
        )
        .order_by(RecordVersionRow.change_seq.asc().nulls_first(), RecordVersionRow.id)
    )
    before: dict[str, dict[str, Any] | None] = {}
    after: dict[str, dict[str, Any] | None] = {}
    for record_id, change_seq, value in rows.tuples():
        after[record_id] = value
        if change_seq is None or change_seq < seq:
            before[record_id] = value
    return held_candidates(before, wanted), held_candidates(after, wanted)


def displayed_values(
    view: View,
    payload: Mapping[str, Any] | None,
    held: Mapping[ObjectProperty, list[PropertyAssertion]],
    object_id: str,
    visibility: Visibility,
) -> dict[str, object]:
    values = dict(view.values)
    pinned = mapping_of(payload, "pinned") or {}
    for name in view.unread:
        shown = source_policy.displayed(held.get((object_id, name), []), pinned, visibility)
        values[name] = None if shown is None else shown.value
    return values


async def displayed_moves(
    session: AsyncSession,
    visibility: Visibility,
    seq: int,
    after: Mapping[str, RecordVersionRow],
    properties: list[str],
) -> set[str]:
    """Objects whose watched values, as the activator reads them (D7), differ across the change."""
    if not after:
        return set()
    earlier = await earlier_versions(session, seq, after)
    views = {
        object_id: (
            primaries(earlier.get(object_id), properties, visibility),
            primaries(row.payload, properties, visibility),
        )
        for object_id, row in after.items()
    }
    wanted = {
        (object_id, name)
        for object_id, pair in views.items()
        for view in pair
        for name in view.unread
    }
    held_before, held_after = await candidate_states(session, seq, wanted) if wanted else ({}, {})
    return {
        object_id
        for object_id, (old, new) in views.items()
        if displayed_values(old, earlier.get(object_id), held_before, object_id, visibility)
        != displayed_values(new, after[object_id].payload, held_after, object_id, visibility)
    }


async def new_links(
    session: AsyncSession,
    visibility: Visibility,
    rows: list[RecordVersionRow],
    link_type: str,
    now_in: set[str],
    proofs: Mapping[int, dict[str, Any]],
) -> list[Candidate]:
    created = [
        r
        for r in rows
        if r.kind == "link"
        and r.operation == "created"
        and text_of(r.payload, "type_id") == link_type
    ]
    if not created:
        return []
    shown = await trigger_store.visible_links(session, visibility, {r.record_id for r in created})
    found: list[Candidate] = []
    for row in created:
        ends = [
            end
            for end in (text_of(row.payload, "source_id"), text_of(row.payload, "target_id"))
            if end in now_in
        ]
        if row.record_id in shown and ends:
            found.append(Candidate(row.record_id, str(ends[0]), row.record_id, proofs.get(row.id)))
    return found


def within_limits(progress: Progress, definition: TriggerDefinition, count: int) -> bool:
    current = now()
    if progress.hour_started is None or current - progress.hour_started >= timedelta(hours=1):
        progress.hour_started, progress.fired_in_hour = current, 0
    return count <= PER_CHANGE and progress.fired_in_hour + count <= definition.max_per_hour


async def fire(
    session: AsyncSession,
    progress: Progress,
    definition: TriggerDefinition,
    identity: Identity,
    change: Change,
    candidate: Candidate,
) -> int:
    key = f"{progress.trigger_id}:{definition.version}:{change.seq}:{candidate.record}"
    firing = await record(session, progress, change, candidate, "proposed", "", key)
    if firing is None:
        return 0
    effect = definition.effect
    parameters = {
        name: candidate.object_id
        if binding == OBJECT
        else (candidate.link_id or "")
        if binding == LINK
        else binding
        for name, binding in effect.parameters.items()
    }
    evidence: list[str] = []
    quote: str | None = None
    if effect.cite_source:
        source = candidate.source or {}
        if not isinstance(source.get("evidence_id"), str) or not source.get("quote"):
            await settle(session, firing, "skipped", "No source to cite")
            return 0
        evidence, quote = [str(source["evidence_id"])], str(source["quote"])
    workspace = await load_workspace(session, ontology=False)
    request = ProposalRequest(
        title=effect.title,
        action=effect.action,
        parameters=parameters,
        expected_version=workspace.meta.version,
        idempotency_key=hashlib.sha256(key.encode()).hexdigest()[:40],
        evidence_ids=evidence,
        quote=quote,
    )
    origin = ProposalOrigin(
        trigger_id=definition.id,
        trigger_version=definition.version,
        firing_id=firing,
        on_behalf_of=identity.id,
    )
    try:
        async with session.begin_nested():
            proposal = await submit_proposal(session, user=identity, request=request, origin=origin)
    except HTTPException:
        await settle(session, firing, "refused", "The action refused this change")
        progress.refused_in_row += 1
        if progress.refused_in_row >= REFUSALS:
            await pause(session, progress, "effect-failed")
        return 0
    outcome = "approved" if proposal.status == "approved" else "proposed"
    await settle(session, firing, outcome, "", proposal.id)
    progress.refused_in_row = 0
    progress.fired_in_hour += 1
    return 1


async def settle(
    session: AsyncSession, firing: str, outcome: str, detail: str, proposal: str | None = None
) -> None:
    await session.execute(
        update(TriggerFiringRow)
        .where(TriggerFiringRow.id == firing)
        .values(outcome=outcome, detail=detail, proposal_id=proposal)
        .execution_options(synchronize_session=False)
    )


async def record(
    session: AsyncSession,
    progress: Progress,
    change: Change,
    candidate: Candidate | None,
    outcome: str,
    detail: str,
    key: str | None = None,
) -> str | None:
    return await session.scalar(
        insert(TriggerFiringRow)
        .values(
            id=str(uuid4()),
            trigger_id=progress.trigger_id,
            version=progress.version,
            dedupe_key=key or f"{progress.trigger_id}:{progress.version}:{change.seq}:paused",
            change_seq=change.seq,
            object_id=candidate.object_id if candidate else None,
            link_id=candidate.link_id if candidate else None,
            outcome=outcome,
            detail=detail,
            read_sources=sorted(candidate.sources if candidate else progress.readable),
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(TriggerFiringRow.id)
    )


async def pause(session: AsyncSession, progress: Progress, reason: PauseReason) -> int:
    progress.status, progress.paused_reason = "paused", reason
    await next_change(
        session,
        "triggers",
        actor="system",
        cause_kind="trigger",
        cause_id=progress.trigger_id,
    )
    logger.info("Trigger paused: %s", reason)
    return 0
