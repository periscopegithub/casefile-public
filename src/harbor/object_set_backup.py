from collections import Counter
from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from pydantic import Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.import_backup import MaintenanceError
from harbor.object_set_contracts import BackupSavedObjectSet, ObjectSet
from harbor.object_set_rows import SavedObjectSetRow
from harbor.schemas import Contract, Workspace

SETS: TypeAdapter[Any] = TypeAdapter(ObjectSet)
MAX_PER_USER = 20


class SavedObjectSetArchive(Contract):
    saved_object_sets: list[BackupSavedObjectSet] = Field(default_factory=list)


async def export_saved_sets(session: AsyncSession) -> list[BackupSavedObjectSet]:
    rows = await session.scalars(
        select(SavedObjectSetRow).order_by(SavedObjectSetRow.user_id, SavedObjectSetRow.name)
    )
    return [
        BackupSavedObjectSet(
            user_id=row.user_id,
            id=row.id,
            name=row.name,
            version=row.version,
            set=SETS.validate_python(row.payload),
        )
        for row in rows
    ]


def validate_saved_sets(
    archive: SavedObjectSetArchive,
    version: int,
    workspaces: Sequence[Workspace],
    members: Collection[str],
) -> None:
    sets = archive.saved_object_sets
    if sets and version < 22:
        raise MaintenanceError("Saved object sets need backup format 22")
    if sets and not workspaces:
        raise MaintenanceError("Saved object set is outside the backup")
    if any(s.user_id not in members for s in sets):
        raise MaintenanceError("Saved object set owner is not a member")
    for saved in sets:
        try:
            UUID(saved.id)
        except ValueError:
            raise MaintenanceError("Saved object set identifier is not a UUID") from None
    ids = Counter((s.user_id, s.id) for s in sets)
    names = Counter((s.user_id, s.name.strip()) for s in sets)
    if any(n > 1 for n in [*ids.values(), *names.values()]):
        raise MaintenanceError("Saved object set id or name is repeated")
    owners = Counter(s.user_id for s in sets)
    if any(n > MAX_PER_USER for n in owners.values()):
        raise MaintenanceError(f"Each member may keep at most {MAX_PER_USER} saved sets")


def restore_saved_sets(session: AsyncSession, archive: SavedObjectSetArchive) -> None:
    for saved in archive.saved_object_sets:
        session.add(
            SavedObjectSetRow(
                user_id=saved.user_id,
                id=saved.id,
                name=saved.name,
                version=saved.version,
                payload=SETS.dump_python(saved.set, mode="json"),
            )
        )
