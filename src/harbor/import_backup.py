from base64 import b64encode
from collections.abc import Mapping, Sequence
from hashlib import sha256

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.config import Settings
from harbor.evidence_files import write_payload
from harbor.import_contracts import BackupImport, ExternalIdentity, ImportBatch
from harbor.import_rows import ExternalIdentityRow, ImportBatchRow
from harbor.ontograph_seed_source import SourceError, SourceSnapshot, parse_snapshot
from harbor.schemas import Contract, Workspace


class MaintenanceError(RuntimeError):
    pass


class ImportArchive(Contract):
    imports: list[BackupImport] = Field(default_factory=list)
    external_identities: list[ExternalIdentity] = Field(default_factory=list)


async def export_imports(session: AsyncSession) -> ImportArchive:
    imports = [
        BackupImport(
            batch=ImportBatch.model_validate_json(row.payload_json),
            source_json=row.source_json,
            applied_fingerprint=row.applied_fingerprint,
            applied_version=row.applied_version,
        )
        for row in await session.scalars(select(ImportBatchRow).order_by(ImportBatchRow.id))
    ]
    identities = [
        ExternalIdentity.model_validate(row, from_attributes=True)
        for row in await session.scalars(
            select(ExternalIdentityRow).order_by(
                ExternalIdentityRow.dataset,
                ExternalIdentityRow.source_type,
                ExternalIdentityRow.source_id,
            )
        )
    ]
    return ImportArchive(imports=imports, external_identities=identities)


def backup_files(
    settings: Settings,
    workspaces: list[Workspace],
    imports: Sequence[BackupImport] = (),
) -> dict[str, str]:
    digests = {item.file_sha256 for workspace in workspaces for item in workspace.evidence}
    digests.update(item.batch.source_sha256 for item in imports)
    files: dict[str, str] = {}
    for digest in sorted(digests):
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise MaintenanceError("Invalid original source digest")
        payload = (settings.data_dir / "evidence" / digest).read_bytes()
        if sha256(payload).hexdigest() != digest:
            raise MaintenanceError("Source integrity check failed; backup not written")
        files[digest] = b64encode(payload).decode("ascii")
    return files


def validate_imports(
    archive: ImportArchive,
    workspaces: Sequence[Workspace],
    files: Mapping[str, bytes],
) -> None:
    objects = {
        item.id
        for workspace in workspaces
        for item in (workspace.ontology.objects if workspace.ontology else [])
    }
    batches: set[str] = set()
    for imported in archive.imports:
        batch = imported.batch
        if not workspaces or batch.id in batches:
            raise MaintenanceError("Import batch workspace is missing or batch is duplicated")
        batches.add(batch.id)
        payload = files.get(batch.source_sha256)
        if payload is None or sha256(payload).hexdigest() != batch.source_sha256:
            raise MaintenanceError("Staged source missing or checksum mismatch")
        try:
            source = parse_snapshot(payload)
        except SourceError as exc:
            raise MaintenanceError("Invalid staged import source") from exc
        if source.model_dump_json() != imported.source_json:
            raise MaintenanceError("Staged canonical source mismatch")
    for identity in archive.external_identities:
        if identity.batch_id not in batches or identity.object_id not in objects:
            raise MaintenanceError("External identity references a missing object or batch")


async def restore_imports(
    session: AsyncSession,
    archive: ImportArchive,
    settings: Settings,
) -> None:
    """Restore validated imports after the workspace; flush batches before identity foreign keys."""
    for imported in archive.imports:
        batch = imported.batch
        source = SourceSnapshot.model_validate_json(imported.source_json)
        write_payload(settings.data_dir, source.raw_sql.encode())
        session.add(
            ImportBatchRow(
                id=batch.id,
                source_sha256=batch.source_sha256,
                mapping_version=batch.mapping_version,
                expected_version=batch.expected_version,
                payload_json=batch.model_dump_json(),
                source_json=imported.source_json,
                applied_fingerprint=imported.applied_fingerprint,
                applied_version=imported.applied_version,
            )
        )
    await session.flush()
    for identity in archive.external_identities:
        session.add(ExternalIdentityRow(**identity.model_dump()))
