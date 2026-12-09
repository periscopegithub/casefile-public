from collections import Counter
from collections.abc import Sequence
from datetime import datetime

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.action_contracts import DefinitionError
from harbor.import_backup import MaintenanceError
from harbor.ontology_contracts import (
    Interface,
    LinkType,
    ObjectType,
    OntologySnapshot,
    TypeKind,
    TypeStatus,
    ValueType,
)
from harbor.ontology_writes import EMPTY
from harbor.schemas import Contract, Workspace
from harbor.type_changes import conforms, validate_value_type
from harbor.type_rows import TypeStateRow

FORMAT = 24


class BackupTypeState(Contract):
    type_kind: TypeKind
    type_id: str
    status: TypeStatus
    revision: int = Field(ge=0)
    updated_by: str
    updated_at: str


class TypeSchemaArchive(Contract):
    """Type statuses; value types and interfaces travel inside the workspace's ontology."""

    type_states: list[BackupTypeState] = Field(default_factory=list)


async def export_type_states(session: AsyncSession) -> list[BackupTypeState]:
    rows = await session.scalars(
        select(TypeStateRow).order_by(TypeStateRow.type_kind, TypeStateRow.type_id)
    )
    return [
        BackupTypeState(
            type_kind=row.type_kind,  # pyright: ignore[reportArgumentType]
            type_id=row.type_id,
            status=row.status,  # pyright: ignore[reportArgumentType]
            revision=row.revision,
            updated_by=row.updated_by,
            updated_at=row.updated_at.isoformat(),
        )
        for row in rows
    ]


def snapshots(workspaces: Sequence[Workspace]) -> list[OntologySnapshot]:
    return [w.ontology or EMPTY for w in workspaces]


def needs_format(states: Sequence[BackupTypeState], workspaces: Sequence[Workspace]) -> bool:
    return any(s.status != "active" or s.revision > 0 for s in states) or any(
        s.value_types or s.interfaces for s in snapshots(workspaces)
    )


def numbered(definitions: Sequence[ValueType | Interface]) -> bool:
    versions: dict[str, list[int]] = {}
    for definition in definitions:
        versions.setdefault(definition.id, []).append(definition.version)
    return all(sorted(found) == list(range(1, len(found) + 1)) for found in versions.values())


def validate_schema_parts(snapshot: OntologySnapshot) -> None:
    if not numbered(snapshot.value_types) or not numbered(snapshot.interfaces):
        raise MaintenanceError("Value type or interface versions are not numbered from 1")
    for value_type in snapshot.value_types:
        try:
            validate_value_type(value_type)
        except DefinitionError as exc:
            raise MaintenanceError(f"Value type {value_type.id} is invalid: {exc}") from exc
    for interface in snapshot.interfaces:
        if len({p.name for p in interface.properties}) != len(interface.properties):
            raise MaintenanceError(f"Interface {interface.id} repeats a property")
    value_types = {(v.id, v.version): v for v in snapshot.value_types}
    interfaces = {(i.id, i.version): i for i in snapshot.interfaces}
    definitions: list[ObjectType | LinkType] = [*snapshot.object_types, *snapshot.link_types]
    for definition in definitions:
        for prop in definition.properties:
            ref = prop.value_type
            if ref is not None and (ref.id, ref.version) not in value_types:
                raise MaintenanceError(f"{definition.id} names a missing value type version")
    for object_type in snapshot.object_types:
        for ref in object_type.implements:
            interface = interfaces.get((ref.id, ref.version))
            if interface is None:
                raise MaintenanceError(f"{object_type.id} implements a missing interface version")
            if conforms(object_type, interface, value_types):
                raise MaintenanceError(f"{object_type.id} does not conform to {ref.id}")


def validate_type_schema(
    archive: TypeSchemaArchive, version: int, workspaces: Sequence[Workspace]
) -> None:
    if needs_format(archive.type_states, workspaces) and version < FORMAT:
        raise MaintenanceError("Type schema needs backup format 24")
    ontologies = snapshots(workspaces)
    for snapshot in ontologies:
        validate_schema_parts(snapshot)
    repeated = Counter((s.type_kind, s.type_id) for s in archive.type_states)
    if any(n > 1 for n in repeated.values()):
        raise MaintenanceError("A type state is repeated")
    for state in archive.type_states:
        snapshot = ontologies[0] if ontologies else None
        archived = (
            []
            if snapshot is None
            else {
                "object": snapshot.object_types,
                "link": snapshot.link_types,
                "value": snapshot.value_types,
                "interface": snapshot.interfaces,
            }[state.type_kind]
        )
        if all(d.id != state.type_id for d in archived):
            raise MaintenanceError("A type state names a type outside the backup")
        try:
            datetime.fromisoformat(state.updated_at)
        except ValueError as exc:
            raise MaintenanceError("A type state timestamp is invalid") from exc
    for workspace, snapshot in zip(workspaces, ontologies, strict=True):
        archived = {
            (kind, d.id, d.version): d
            for kind, found in (
                ("object", snapshot.object_types),
                ("link", snapshot.link_types),
                ("value", snapshot.value_types),
                ("interface", snapshot.interfaces),
            )
            for d in found
        }
        for proposal in workspace.proposals:
            change = proposal.changes.type_change if proposal.changes else None
            if proposal.status != "approved" or change is None or change.after is None:
                continue
            key = (change.type_kind, change.after.id, change.after.version)
            if archived.get(key) != change.after:
                raise MaintenanceError("An approved type change differs from the archived version")


async def restore_type_states(session: AsyncSession, archive: TypeSchemaArchive) -> None:
    for state in archive.type_states:
        values = {
            "status": state.status,
            "revision": state.revision,
            "updated_by": state.updated_by,
            "updated_at": datetime.fromisoformat(state.updated_at),
        }
        await session.execute(
            insert(TypeStateRow)
            .values(type_kind=state.type_kind, type_id=state.type_id, **values)
            .on_conflict_do_update(index_elements=["type_kind", "type_id"], set_=values)
        )
