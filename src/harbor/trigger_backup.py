from collections.abc import Sequence
from datetime import datetime
from uuid import uuid4

from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.import_backup import MaintenanceError
from harbor.ontology_contracts import OntologyContract
from harbor.schemas import Contract, ProposalOrigin, Workspace
from harbor.trigger_contracts import (
    Outcome,
    PauseReason,
    TriggerDefinition,
    TriggerStatus,
    watched_type,
)
from harbor.trigger_rows import (
    TriggerActivationRow,
    TriggerFiringRow,
    TriggerMemberRow,
    TriggerStateRow,
    TriggerVersionRow,
)
from harbor.type_backup import snapshots

FORMAT = 25


class BackupTriggerVersion(OntologyContract):
    request_id: str
    definition: TriggerDefinition
    created_by: str
    created_at: str


class BackupTriggerState(OntologyContract):
    id: str
    active_version: int | None
    status: TriggerStatus
    paused_reason: PauseReason | None = None
    activated_by: str | None = None
    revision: int = Field(ge=0)


class BackupTriggerActivation(OntologyContract):
    trigger_id: str
    request_id: str
    version: int | None
    previous_version: int | None
    actor: str
    created_at: str


class BackupTriggerFiring(OntologyContract):
    id: str
    trigger_id: str
    version: int
    dedupe_key: str
    change_seq: int
    object_id: str | None = None
    link_id: str | None = None
    outcome: Outcome
    detail: str = ""
    proposal_id: str | None = None
    at: str
    read_sources: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)


class TriggerArchive(Contract):
    trigger_versions: list[BackupTriggerVersion] = Field(default_factory=list)
    trigger_states: list[BackupTriggerState] = Field(default_factory=list)
    trigger_activations: list[BackupTriggerActivation] = Field(default_factory=list)
    trigger_firings: list[BackupTriggerFiring] = Field(default_factory=list)


def has_triggers(archive: TriggerArchive) -> bool:
    return bool(
        archive.trigger_versions
        or archive.trigger_states
        or archive.trigger_activations
        or archive.trigger_firings
    )


async def export_triggers(session: AsyncSession) -> TriggerArchive:
    return TriggerArchive(
        trigger_versions=[
            BackupTriggerVersion(
                request_id=r.request_id,
                definition=TriggerDefinition.model_validate(r.payload),
                created_by=r.created_by,
                created_at=r.created_at.isoformat(),
            )
            for r in await session.scalars(
                select(TriggerVersionRow).order_by(TriggerVersionRow.id, TriggerVersionRow.version)
            )
        ],
        trigger_states=[
            BackupTriggerState(
                id=r.id,
                active_version=r.active_version,
                status=r.status,  # type: ignore[arg-type]
                paused_reason=r.paused_reason,  # type: ignore[arg-type]
                activated_by=r.activated_by,
                revision=r.revision,
            )
            for r in await session.scalars(select(TriggerStateRow).order_by(TriggerStateRow.id))
        ],
        trigger_activations=[
            BackupTriggerActivation(
                trigger_id=r.trigger_id,
                request_id=r.request_id,
                version=r.version,
                previous_version=r.previous_version,
                actor=r.actor,
                created_at=r.created_at.isoformat(),
            )
            for r in await session.scalars(
                select(TriggerActivationRow).order_by(TriggerActivationRow.seq)
            )
        ],
        trigger_firings=[
            BackupTriggerFiring(
                id=r.id,
                trigger_id=r.trigger_id,
                version=r.version,
                dedupe_key=r.dedupe_key,
                change_seq=r.change_seq,
                object_id=r.object_id,
                link_id=r.link_id,
                outcome=r.outcome,  # type: ignore[arg-type]
                detail=r.detail,
                proposal_id=r.proposal_id,
                at=r.at.isoformat(),
                read_sources=r.read_sources,
            )
            for r in await session.scalars(
                select(TriggerFiringRow).order_by(TriggerFiringRow.at, TriggerFiringRow.id)
            )
        ],
    )


def validate_triggers(
    archive: TriggerArchive, version: int, workspaces: Sequence[Workspace]
) -> None:
    if version < FORMAT and has_triggers(archive):
        raise MaintenanceError("Triggers need backup format 25")
    types = {t.id for snapshot in snapshots(workspaces) for t in snapshot.object_types}
    saved: set[tuple[str, int]] = set()
    requests: set[str] = set()
    for entry in archive.trigger_versions:
        definition = entry.definition
        key = (definition.id, definition.version)
        if not workspaces or key in saved:
            raise MaintenanceError("Trigger version is outside the backup or repeated")
        if entry.request_id in requests:
            raise MaintenanceError("Trigger request ID is repeated")
        requests.add(entry.request_id)
        if watched_type(definition) not in types:
            raise MaintenanceError("A trigger watches a type outside the backup")
        if definition.version > 1 and (definition.id, definition.version - 1) not in saved:
            raise MaintenanceError("Trigger versions must be numbered from 1")
        timestamp(entry.created_at)
        saved.add(key)
    active: dict[str, int | None] = {}
    activation_requests: set[str] = set()
    for activation in archive.trigger_activations:
        trigger = activation.trigger_id
        if activation.previous_version != active.get(trigger) or (
            activation.version is not None
            and (activation.trigger_id, activation.version) not in saved
        ):
            raise MaintenanceError("Trigger activation history is inconsistent")
        if activation.request_id in activation_requests:
            raise MaintenanceError("Trigger request ID is repeated")
        activation_requests.add(activation.request_id)
        timestamp(activation.created_at)
        active[trigger] = activation.version
    states = {s.id: s for s in archive.trigger_states}
    if len(states) != len(archive.trigger_states) or set(states) != set(active):
        raise MaintenanceError("Trigger state differs from its activation history")
    for trigger, state in states.items():
        if active[trigger] != state.active_version:
            raise MaintenanceError("Trigger state differs from its activation history")
    origins = {
        p.id: p.origin
        for w in workspaces
        for p in w.proposals
        if isinstance(p.origin, ProposalOrigin)
    }
    firings = {f.id for f in archive.trigger_firings}
    for origin in origins.values():
        if (origin.trigger_id, origin.trigger_version) not in saved:
            raise MaintenanceError("A drafted proposal names a trigger version not in the backup")
        if origin.firing_id not in firings:
            raise MaintenanceError("A drafted proposal names a firing not in the backup")
    keys: set[str] = set()
    for firing in archive.trigger_firings:
        if (firing.trigger_id, firing.version) not in saved:
            raise MaintenanceError("A trigger firing names a version not in the backup")
        if firing.dedupe_key in keys:
            raise MaintenanceError("A trigger firing is repeated")
        keys.add(firing.dedupe_key)
        timestamp(firing.at)
        if firing.proposal_id is not None:
            drafted = origins.get(firing.proposal_id)
            if drafted is None or drafted.firing_id != firing.id:
                raise MaintenanceError("A trigger firing names a proposal it did not draft")


def timestamp(value: str) -> None:
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise MaintenanceError("A trigger timestamp is invalid") from exc


async def restore_triggers(session: AsyncSession, archive: TriggerArchive) -> None:
    for entry in archive.trigger_versions:
        session.add(
            TriggerVersionRow(
                id=entry.definition.id,
                version=entry.definition.version,
                request_id=entry.request_id,
                payload=entry.definition.model_dump(mode="json"),
                created_by=entry.created_by,
                created_at=datetime.fromisoformat(entry.created_at),
            )
        )
    for activation in archive.trigger_activations:
        session.add(
            TriggerActivationRow(
                trigger_id=activation.trigger_id,
                request_id=activation.request_id,
                version=activation.version,
                previous_version=activation.previous_version,
                actor=activation.actor,
                created_at=datetime.fromisoformat(activation.created_at),
            )
        )
    await session.flush()
    for state in archive.trigger_states:
        session.add(
            TriggerStateRow(
                id=state.id,
                active_version=state.active_version,
                status=state.status,
                paused_reason=state.paused_reason,
                activated_by=state.activated_by,
                revision=state.revision,
            )
        )
    for firing in archive.trigger_firings:
        session.add(
            TriggerFiringRow(
                **firing.model_dump(exclude={"at"}), at=datetime.fromisoformat(firing.at)
            )
        )
    await session.flush()
    await stand_down(session, "restore")


async def stand_down(session: AsyncSession, reason: str, trigger_id: str | None = None) -> None:
    """Leave every trigger inactive so a reviewer re-activates it against the restored data."""
    statement = select(TriggerStateRow).where(TriggerStateRow.active_version.is_not(None))
    if trigger_id is not None:
        statement = statement.where(TriggerStateRow.id == trigger_id)
    for state in list(await session.scalars(statement)):
        session.add(
            TriggerActivationRow(
                trigger_id=state.id,
                request_id=f"{reason}-{uuid4()}",
                version=None,
                previous_version=state.active_version,
                actor="system",
            )
        )
        state.active_version = None
        state.status = "inactive"
        state.paused_reason = None
        state.revision += 1
    members = delete(TriggerMemberRow)
    if trigger_id is not None:
        members = members.where(TriggerMemberRow.trigger_id == trigger_id)
    await session.execute(members)
    await session.flush()
