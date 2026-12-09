from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_objects import seed

from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import Backup, MaintenanceError, export_backup, import_backup
from harbor.ontology_contracts import NAME_KEY

pytestmark = pytest.mark.anyio
SAVED = "/api/object-sets/saved"
DUMP = (
    "SELECT user_id||'|'||id||'|'||name||'|'||version||'|'||md5(payload::text) "
    "FROM saved_object_sets ORDER BY 1"
)


async def rows(settings: Settings) -> list[str]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return list(await session.scalars(text(DUMP)))
    finally:
        await database.close()


async def a_filter(client: httpx.AsyncClient) -> dict[str, Any]:
    fields = (await client.get("/api/object-sets/fields")).json()
    kind, prop = next(
        (t["id"], p["name"])
        for t in fields["object_types"]
        for p in t["properties"]
        if p["name"] != NAME_KEY
    )
    return {"kind": "base", "types": [kind], "filters": [{"property": prop, "op": "missing"}]}


@pytest.fixture
async def exported(client: httpx.AsyncClient, settings: Settings) -> Path:
    await seed(client, settings)
    raw = await a_filter(client)
    for name in ["Missing values", "Everything"]:
        body = {"name": name, "set": raw if name != "Everything" else {"kind": "base"}}
        assert (await client.put(f"{SAVED}/{uuid4()}", json=body)).status_code == 200
    path = settings.data_dir / "sets.json"
    await export_backup(settings, path)
    return path


async def test_saved_sets_round_trip_in_format_22(
    exported: Path, settings: Settings, restore_settings: Settings
) -> None:
    snapshot = read_backup(exported)
    assert snapshot.version == 22
    assert sorted(s.name for s in snapshot.saved_object_sets) == ["Everything", "Missing values"]
    await import_backup(restore_settings, exported)
    assert await rows(restore_settings) == await rows(settings)
    assert len(await rows(settings)) == 2


async def test_backups_without_saved_sets_keep_the_current_format(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    path = settings.data_dir / "plain.json"
    await export_backup(settings, path)
    snapshot = read_backup(path)
    assert snapshot.version == 21 and snapshot.saved_object_sets == []


def rejected(snapshot: Backup, reason: str) -> None:
    with pytest.raises((MaintenanceError, ValidationError), match=reason):
        Backup.model_validate(snapshot.model_dump())


async def test_tampered_saved_sets_are_rejected(exported: Path) -> None:
    snapshot = read_backup(exported)
    first, second = snapshot.saved_object_sets
    rejected(snapshot.model_copy(update={"version": 21}), "Saved object sets need backup format 22")
    rejected(
        snapshot.model_copy(
            update={"saved_object_sets": [first, first.model_copy(update={"id": str(uuid4())})]}
        ),
        "repeated",
    )
    rejected(
        snapshot.model_copy(
            update={"saved_object_sets": [first, second.model_copy(update={"id": first.id})]}
        ),
        "repeated",
    )
    rejected(
        snapshot.model_copy(update={"workspaces": [], "record_versions": []}),
        "Saved object set is outside the backup",
    )
    many = [first.model_copy(update={"id": str(uuid4()), "name": f"n{i}"}) for i in range(21)]
    rejected(snapshot.model_copy(update={"saved_object_sets": many}), "at most 20")


async def test_a_stale_saved_set_still_restores(
    exported: Path, settings: Settings, restore_settings: Settings
) -> None:
    snapshot = read_backup(exported)
    sets = {s.name: s for s in snapshot.saved_object_sets}
    target = sets["Missing values"]
    retired = target.set.model_copy(
        update={"filters": [target.set.filters[0].model_copy(update={"property": "retired"})]}
    )
    changed = [target.model_copy(update={"set": retired}), sets["Everything"]]
    rewrite(exported, snapshot.model_copy(update={"saved_object_sets": changed}))
    await import_backup(restore_settings, exported)
    assert len(await rows(restore_settings)) == 2


async def test_saved_sets_of_unknown_owners_or_bad_ids_are_rejected(exported: Path) -> None:
    snapshot = read_backup(exported)
    first = snapshot.saved_object_sets[0]
    rejected(
        snapshot.model_copy(
            update={"saved_object_sets": [first.model_copy(update={"user_id": "nobody"})]}
        ),
        "Saved object set owner is not a member",
    )
    rejected(
        snapshot.model_copy(
            update={"saved_object_sets": [first.model_copy(update={"id": "not-a-uuid"})]}
        ),
        "identifier is not a UUID",
    )
