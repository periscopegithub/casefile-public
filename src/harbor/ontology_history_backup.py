from collections.abc import Sequence
from datetime import datetime
from typing import Final

from pydantic import Field, JsonValue, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import stamping
from harbor.import_backup import MaintenanceError
from harbor.ontology_contracts import (
    LinkRecord,
    ObjectRecord,
    OntologySnapshot,
    PropertyAssertion,
    RecordVersion,
)
from harbor.ontology_rows import AssertionRow, LinkRow, ObjectRow, RecordVersionRow
from harbor.ontology_writes import EMPTY, RecordKind, record_history, record_stamped
from harbor.schemas import Contract, Workspace

RecordContract = type[ObjectRecord] | type[LinkRecord] | type[PropertyAssertion]
RECORDS: Final[dict[RecordKind, RecordContract]] = {
    "object": ObjectRecord,
    "link": LinkRecord,
    "assertion": PropertyAssertion,
}


class BackupRecordVersion(RecordVersion):
    pass


class RecordVersionArchive(Contract):
    record_versions: list[BackupRecordVersion] = Field(default_factory=list)


def version_record(entry: RecordVersion) -> ObjectRecord | LinkRecord | PropertyAssertion | None:
    return None if entry.payload is None else RECORDS[entry.kind].model_validate(entry.payload)


def well_formed(entry: RecordVersion) -> bool:
    # Every version restores verbatim and is read for its sources, not only the latest one.
    try:
        record = version_record(entry)
    except ValidationError:
        return False
    return record is None or record.id == entry.record_id


def history_stamped(archive: RecordVersionArchive) -> bool:
    try:
        records = [version_record(entry) for entry in archive.record_versions]
    except ValidationError:
        return False
    return all(record is None or record_stamped(record) for record in records)


async def export_record_versions(session: AsyncSession) -> list[BackupRecordVersion]:
    rows = await session.scalars(select(RecordVersionRow).order_by(RecordVersionRow.id))
    return [
        BackupRecordVersion.model_validate(
            {
                "kind": r.kind,
                "record_id": r.record_id,
                "version": r.version,
                "operation": r.operation,
                "payload": r.payload,
                "actor": r.actor,
                "cause_kind": r.cause_kind,
                "cause_id": r.cause_id,
                "recorded_at": r.recorded_at.isoformat(),
            }
        )
        for r in rows
    ]


def current_records(
    snapshot: OntologySnapshot,
) -> dict[tuple[RecordKind, str], tuple[int, dict[str, JsonValue]]]:
    records: dict[tuple[RecordKind, str], tuple[int, dict[str, JsonValue]]] = {}
    for obj in snapshot.objects:
        records[("object", obj.id)] = (obj.version, obj.model_dump(mode="json"))
    for link in snapshot.links:
        records[("link", link.id)] = (link.version, link.model_dump(mode="json"))
    for assertion in snapshot.assertions:
        records[("assertion", assertion.id)] = (1, assertion.model_dump(mode="json"))
    return records


def same_record(
    kind: RecordKind, stored: dict[str, JsonValue], current: dict[str, JsonValue]
) -> bool:
    contract = RECORDS[kind]
    try:
        return contract.model_validate(stored) == contract.model_validate(current)
    except ValidationError:
        return False


def validate_record_versions(
    archive: RecordVersionArchive, version: int, workspaces: Sequence[Workspace]
) -> None:
    if version < 20:
        if archive.record_versions:
            raise MaintenanceError("Ontology record history requires backup format 20")
        return
    snapshots = [w.ontology or EMPTY for w in workspaces]
    latest: dict[tuple[RecordKind, str], BackupRecordVersion] = {}
    for entry in archive.record_versions:
        if not snapshots:
            raise MaintenanceError("Ontology history belongs to a workspace outside the backup")
        try:
            recorded = datetime.fromisoformat(entry.recorded_at)
        except ValueError as exc:
            raise MaintenanceError("Ontology history timestamp is invalid") from exc
        key = (entry.kind, entry.record_id)
        previous = latest.get(key)
        if (entry.operation == "deleted") != (entry.payload is None):
            raise MaintenanceError("Ontology history payload does not match its operation")
        if (
            (entry.kind == "assertion" and entry.version != 1)
            or (
                entry.kind != "assertion"
                and entry.payload is not None
                and entry.payload.get("version") != entry.version
            )
            or (previous is not None and recorded < datetime.fromisoformat(previous.recorded_at))
            or not well_formed(entry)
        ):
            raise MaintenanceError("Ontology history entry is inconsistent")
        if previous is None or previous.operation == "deleted":
            valid = entry.operation in {"created", "restored"}
        elif entry.operation == "updated":
            valid = entry.kind != "assertion" and entry.version == previous.version + 1
        else:
            valid = entry.operation == "deleted" and entry.version == previous.version
        if not valid:
            raise MaintenanceError("Ontology history sequence is invalid")
        latest[key] = entry
    for snapshot in snapshots:
        records = current_records(snapshot)
        for (kind, record_id), (record_version, payload) in records.items():
            entry = latest.get((kind, record_id))
            if (
                entry is None
                or entry.operation == "deleted"
                or entry.version != record_version
                or entry.payload is None
                or not same_record(kind, entry.payload, payload)
            ):
                raise MaintenanceError("Ontology history differs from the current record")
        for (kind, record_id), entry in latest.items():
            if entry.operation != "deleted" and (kind, record_id) not in records:
                raise MaintenanceError("Ontology history keeps a record the backup does not")


async def restore_record_versions(
    session: AsyncSession,
    archive: RecordVersionArchive,
    version: int,
    workspaces: Sequence[Workspace],
    source: str,
) -> None:
    if version >= 20:
        for entry in archive.record_versions:
            session.add(
                RecordVersionRow(
                    kind=entry.kind,
                    record_id=entry.record_id,
                    version=entry.version,
                    operation=entry.operation,
                    payload=entry.payload,
                    actor=entry.actor,
                    cause_kind=entry.cause_kind,
                    cause_id=entry.cause_id,
                    recorded_at=datetime.fromisoformat(entry.recorded_at),
                )
            )
        return
    # Older archives restore normalized (candidates stamped and added), so their history is the
    # stored rows, never the archived payloads.
    cause = stamping.restore_cause(source)
    for row in await session.scalars(
        select(ObjectRow).order_by(ObjectRow.id).execution_options(populate_existing=True)
    ):
        record_history(session, "object", row.id, row.version, "restored", row.payload, cause)
    for row in await session.scalars(
        select(LinkRow).order_by(LinkRow.id).execution_options(populate_existing=True)
    ):
        record_history(session, "link", row.id, row.version, "restored", row.payload, cause)
    for row in await session.scalars(
        select(AssertionRow).order_by(AssertionRow.id).execution_options(populate_existing=True)
    ):
        record_history(session, "assertion", row.id, 1, "restored", row.payload, cause)
