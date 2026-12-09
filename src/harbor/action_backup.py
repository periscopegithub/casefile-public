from collections.abc import Mapping, Sequence
from datetime import datetime

from pydantic import Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.action_contracts import (
    ActionTypeDefinition,
    DefinitionError,
    upgrade_definition,
    validate_definition,
)
from harbor.action_registry import BUILTINS
from harbor.action_rows import ActionTypeActivationRow, ActionTypeStateRow, ActionTypeVersionRow
from harbor.import_backup import MaintenanceError
from harbor.ontology_contracts import OntologyContract, RecordVersion
from harbor.schemas import Contract, Workspace


class BackupActionTypeVersion(OntologyContract):
    request_id: str
    definition: ActionTypeDefinition
    created_by: str
    created_at: str

    @field_validator("definition", mode="before")
    @classmethod
    def upgraded(cls, value: object) -> object:
        return upgrade_definition(value) if isinstance(value, Mapping) else value


class BackupActionTypeState(OntologyContract):
    id: str
    active_version: int | None
    revision: int


class BackupActionTypeActivation(OntologyContract):
    action_type_id: str
    request_id: str
    version: int | None
    previous_version: int | None
    actor: str
    created_at: str


class ActionTypeArchive(Contract):
    action_type_versions: list[BackupActionTypeVersion] = Field(default_factory=list)
    action_type_states: list[BackupActionTypeState] = Field(default_factory=list)
    action_type_activations: list[BackupActionTypeActivation] = Field(default_factory=list)


async def has_action_types(session: AsyncSession) -> bool:
    return True


async def export_action_types(session: AsyncSession) -> ActionTypeArchive:
    if not await has_action_types(session):
        return ActionTypeArchive()
    return ActionTypeArchive(
        action_type_versions=[
            BackupActionTypeVersion(
                request_id=r.request_id,
                definition=ActionTypeDefinition.stored(r.payload),
                created_by=r.created_by,
                created_at=r.created_at.isoformat(),
            )
            for r in await session.scalars(
                select(ActionTypeVersionRow).order_by(
                    ActionTypeVersionRow.id,
                    ActionTypeVersionRow.version,
                )
            )
        ],
        action_type_states=[
            BackupActionTypeState(id=r.id, active_version=r.active_version, revision=r.revision)
            for r in await session.scalars(
                select(ActionTypeStateRow).order_by(ActionTypeStateRow.id)
            )
        ],
        action_type_activations=[
            BackupActionTypeActivation(
                action_type_id=r.action_type_id,
                request_id=r.request_id,
                version=r.version,
                previous_version=r.previous_version,
                actor=r.actor,
                created_at=r.created_at.isoformat(),
            )
            for r in await session.scalars(
                select(ActionTypeActivationRow).order_by(ActionTypeActivationRow.seq)
            )
        ],
    )


def validate_action_types(
    archive: ActionTypeArchive,
    version: int,
    workspaces: Sequence[Workspace],
    record_versions: Sequence[RecordVersion],
) -> None:
    if version < 21 and (
        archive.action_type_versions
        or archive.action_type_states
        or archive.action_type_activations
    ):
        raise MaintenanceError("Action types require backup format 21")
    saved: dict[tuple[str, int], ActionTypeDefinition] = {}
    requests: set[str] = set()
    for entry in archive.action_type_versions:
        definition = entry.definition
        key = (definition.id, definition.version)
        if not workspaces or definition.id in BUILTINS or key in saved:
            raise MaintenanceError("Action type version is outside the backup or repeated")
        if entry.request_id in requests:
            raise MaintenanceError("Action type request ID is repeated")
        requests.add(entry.request_id)
        if definition.version > 1 and (definition.id, definition.version - 1) not in saved:
            raise MaintenanceError("Action type versions must be numbered from 1")
        try:
            datetime.fromisoformat(entry.created_at)
            # Older versions may predate the workspace's current types, so only their
            # structure is checked; activation checks fit against the types of the day.
            validate_definition(definition, {}, {}, structural=True)
        except (ValueError, DefinitionError) as exc:
            raise MaintenanceError(f"Action type definition is invalid: {exc}") from exc
        saved[key] = definition
    active: dict[str, int | None] = {}
    activation_requests: set[str] = set()
    for activation in archive.action_type_activations:
        key2 = activation.action_type_id
        if activation.previous_version != active.get(key2) or (
            activation.version is not None
            and (activation.action_type_id, activation.version) not in saved
        ):
            raise MaintenanceError("Action type activation history is inconsistent")
        if activation.request_id in activation_requests:
            raise MaintenanceError("Action type request ID is repeated")
        activation_requests.add(activation.request_id)
        active[key2] = activation.version
    states = {s.id: s for s in archive.action_type_states}
    if len(states) != len(archive.action_type_states):
        raise MaintenanceError("Action type state is repeated")
    for key2, state in states.items():
        if active.get(key2) != state.active_version or state.revision < 1:
            raise MaintenanceError("Action type state differs from its activation history")
    if set(states) != set(active):
        raise MaintenanceError("Action type state differs from its activation history")
    for workspace in workspaces:
        for proposal in workspace.proposals:
            builtin = BUILTINS.get(proposal.action)
            if builtin is not None:
                if proposal.action_version != builtin.version:
                    raise MaintenanceError("Proposal cites an unknown built-in version")
            elif (proposal.action, proposal.action_version) not in saved:
                raise MaintenanceError("Proposal cites an action type version not in the backup")
    if not record_versions:
        return
    history = {(e.kind, e.record_id, e.operation, e.cause_id) for e in record_versions}
    for workspace in workspaces:
        for proposal in workspace.proposals:
            changes = proposal.changes
            if proposal.status != "approved" or changes is None:
                continue
            expected = (
                [("object", o.id, "created") for o in changes.objects]
                + [("link", link.id, "created") for link in changes.links]
                + [("link", link.id, "deleted") for link in changes.retire]
            )
            if any((kind, record, op, proposal.id) not in history for kind, record, op in expected):
                raise MaintenanceError("Approved proposal changes are missing from record history")


async def restore_action_types(session: AsyncSession, archive: ActionTypeArchive) -> None:
    for entry in archive.action_type_versions:
        session.add(
            ActionTypeVersionRow(
                id=entry.definition.id,
                version=entry.definition.version,
                request_id=entry.request_id,
                payload=entry.definition.model_dump(mode="json"),
                created_by=entry.created_by,
                created_at=datetime.fromisoformat(entry.created_at),
            )
        )
    await session.flush()
    for state in archive.action_type_states:
        session.add(
            ActionTypeStateRow(
                id=state.id,
                active_version=state.active_version,
                revision=state.revision,
            )
        )
    for activation in archive.action_type_activations:
        session.add(
            ActionTypeActivationRow(
                action_type_id=activation.action_type_id,
                request_id=activation.request_id,
                version=activation.version,
                previous_version=activation.previous_version,
                actor=activation.actor,
                created_at=datetime.fromisoformat(activation.created_at),
            )
        )
    await session.flush()
