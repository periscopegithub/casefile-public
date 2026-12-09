import json
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_type_migration import crate_limit
from type_change_support import BASE, approved, shipping

from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import Envelope, export_backup, import_backup

pytestmark = pytest.mark.anyio
_ = shipping
PARTY = {
    "id": "party",
    "version": 1,
    "label": "Party",
    "properties": [{"name": "country", "label": "Country", "kind": "text", "nullable": True}],
}
TABLES = (
    "SELECT type_kind || ':' || type_id || ':' || status || ':' || revision "
    "FROM ontology_type_states ORDER BY 1",
    "SELECT id || ':' || version || ':' || md5(payload::text) FROM ontology_value_types ORDER BY 1",
    "SELECT id || ':' || version || ':' || md5(payload::text) FROM ontology_interfaces ORDER BY 1",
    "SELECT record_id || ':' || property || ':' || rule FROM ontology_violations ORDER BY 1",
    "SELECT id || ':' || type_version || ':' || version FROM ontology_objects ORDER BY 1",
)


async def dump(settings: Settings) -> list[list[str]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return [list(await session.scalars(text(sql))) for sql in TABLES]
    finally:
        await database.close()


async def evolved(client: httpx.AsyncClient) -> None:
    await crate_limit(client)
    await approved(
        client,
        type_kind="interface",
        subject="interface",
        type_id="party",
        base_version=0,
        after=PARTY,
        reason="People and organisations are parties",
    )
    registry = (await client.get(f"{BASE}/types")).json()
    person = next(e for e in registry["object_types"] if e["id"] == "person")["definition"]
    await approved(
        client,
        type_id="person",
        after={**person, "version": 2, "implements": [{"id": "party", "version": 1}]},
        reason="People are parties",
    )
    organization = next(e for e in registry["object_types"] if e["id"] == "organization")
    await approved(
        client,
        type_id="organization",
        subject="status",
        status="deprecated",
        base_version=organization["latest_version"],
        reason="Retire organisations",
    )


async def test_round_trip_restores_the_type_schema(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    await evolved(client)
    destination = tmp_path / "format24.json"
    await export_backup(settings, destination)
    assert read_backup(destination).version == 24
    before = await dump(settings)
    assert "object:organization:deprecated:1" in before[0]
    assert before[3] == ["S2:received_crates:range"]
    await import_backup(restore_settings, destination)
    assert await dump(restore_settings) == before


async def test_downgraded_archive_is_refused_before_anything_is_written(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    await evolved(client)
    destination = tmp_path / "format24.json"
    await export_backup(settings, destination)
    archive = read_backup(destination)
    rewrite(destination, archive.model_copy(update={"version": 23}))
    with pytest.raises(Exception, match="format 24"):
        await import_backup(restore_settings, destination)
    database = Database(restore_settings)
    try:
        async with database.engine.begin() as connection:
            assert await connection.scalar(text("SELECT to_regclass('workspace_meta')")) is None
    finally:
        await database.close()


@pytest.mark.parametrize(
    ("tamper", "message"),
    [("implements", "missing interface version"), ("after", "differs from the archived version")],
)
async def test_tampered_schema_is_refused(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    tmp_path: Path,
    tamper: str,
    message: str,
) -> None:
    await evolved(client)
    destination = tmp_path / "format24.json"
    await export_backup(settings, destination)
    raw = json.loads(json.loads(destination.read_text())["payload"])
    [workspace] = raw["workspaces"]
    if tamper == "implements":
        person = next(t for t in workspace["ontology"]["object_types"] if t.get("implements"))
        person["implements"] = [{"id": "party", "version": 9}]
    else:
        proposal = next(
            p
            for p in workspace["proposals"]
            if (p.get("changes") or {}).get("type_change", {}).get("type_id") == "person"
        )
        proposal["changes"]["type_change"]["after"]["label"] = "Forged"
    payload = json.dumps(raw)
    destination.write_text(
        Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest()).model_dump_json()
    )
    with pytest.raises(Exception, match=message):
        await import_backup(restore_settings, destination)


async def test_format_23_archive_restores_with_active_states(
    shipping: None, settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    destination = tmp_path / "plain.json"
    await export_backup(settings, destination)
    assert read_backup(destination).version <= 23
    await import_backup(restore_settings, destination)
    states = (await dump(restore_settings))[0]
    assert states and all(s.endswith(":active:0") for s in states)
