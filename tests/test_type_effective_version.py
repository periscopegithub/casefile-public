from pathlib import Path
from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import text
from test_chat_backup import restore_settings as restore_settings
from test_dataset_relationships import relationship_fixture
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    finish_preview,
    upload_csv,
)
from test_summary_api_support import publish_summary, ready_summary, summary_fixture

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import MappingVersion
from harbor.maintenance import export_backup, import_backup

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
API = "/api"


async def change(
    client: httpx.AsyncClient,
    kind: str,
    type_id: str,
    update: dict | None = None,
    *,
    definition: dict | None = None,
    subject: str | None = None,
) -> dict:
    registry = (await client.get(f"{API}/types")).json()
    group = {"object": "object_types", "link": "link_types", "value": "value_types"}[kind]
    current = next((e for e in registry[group] if e["id"] == type_id), None)
    base = current["latest_version"] if current else 0
    after = definition or {**current["definition"], "version": base + 1, **(update or {})}
    version = (await client.get(f"{API}/workspace")).json()["meta"]["version"]
    proposed = await client.post(
        f"{API}/proposals",
        json={
            "title": f"Change {type_id}",
            "action": "change_type",
            "idempotency_key": str(uuid4()),
            "expected_version": version,
            "evidence_ids": [],
            "type_change": {
                "subject": subject
                or {"object": "object_type", "link": "link_type", "value": "value_type"}[kind],
                "type_kind": kind,
                "type_id": type_id,
                "base_version": base,
                "definition": after,
                "reason": "Evolve the schema",
            },
        },
    )
    assert proposed.status_code == 200, proposed.text
    reviewed = await client.post(
        f"{API}/proposals/{proposed.json()['id']}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert reviewed.status_code == 200, reviewed.text
    return reviewed.json()


async def person_properties(client: httpx.AsyncClient) -> list[dict]:
    registry = (await client.get(f"{API}/types")).json()
    return next(e for e in registry["object_types"] if e["id"] == "person")["definition"][
        "properties"
    ]


async def versions(settings: Settings, type_id: str, table: str = "ontology_objects") -> list[int]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            rows = await session.execute(
                text(
                    f"SELECT DISTINCT type_version FROM {table} "  # noqa: S608
                    "WHERE type_id = :type ORDER BY 1"
                ),
                {"type": type_id},
            )
            return [r[0] for r in rows]
    finally:
        await database.close()


async def test_pinned_dataset_writes_the_latest_version(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    people = await create_people(client)
    await approve(client, await finish_preview(client, settings, people))
    nickname = {"name": "nickname", "label": "Nickname", "kind": "text", "nullable": True}
    await change(
        client, "object", "person", {"properties": [*await person_properties(client), nickname]}
    )
    assert await versions(settings, "person") == [2]
    upload = await upload_csv(
        client, people.dataset, b"id,name,country\n001,Ada,GB\n002,Bea,US\n003,Cy,HK\n"
    )
    revision = await finish_preview(
        client, settings, DatasetFixture(people.dataset, people.mapping, upload)
    )
    assert revision.status == "ready", revision
    await approve(client, revision)
    assert await versions(settings, "person") == [2]
    assert people.dataset.type_version == 1


async def test_preview_reports_value_type_violations_as_row_errors(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    await change(
        client,
        "value",
        "country_code",
        definition={
            "id": "country_code",
            "version": 1,
            "label": "Country code",
            "base": "text",
            "enum_values": ["GB", "US"],
        },
    )
    properties = await person_properties(client)
    country = next(i for i, p in enumerate(properties) if p["name"] == "country")
    properties[country] = {
        **properties[country],
        "value_type": {"id": "country_code", "version": 1},
    }
    await change(client, "object", "person", {"properties": properties})
    people = await create_people(client, b"id,name,country\n001,Ada,GB\n002,Bea,FR\n")
    revision = await finish_preview(client, settings, people)
    messages = [e.message for e in revision.errors]
    assert any("FR is not one of GB, US" in m for m in messages), messages


async def test_relationship_dataset_maps_link_properties(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    since = {"name": "since", "label": "Since", "kind": "date", "nullable": True}
    await change(
        client,
        "link",
        "employed",
        {
            "properties": [since],
            "cardinality": "many_to_one",
            "source_label": "works at",
            "target_label": "employs",
        },
    )
    fixture = await relationship_fixture(client, settings)
    mapping = await client.post(
        f"{PREFIX}/{fixture.dataset.id}/mappings",
        json={
            "source_id_field": "id",
            "source": {"dataset_id": fixture.mapping.source.dataset_id, "field": "person"},
            "target": {"dataset_id": fixture.mapping.target.dataset_id, "field": "org"},
            "properties": {"since": "since"},
            "request_id": str(uuid4()),
        },
    )
    assert mapping.status_code == 201, mapping.text
    version = MappingVersion.model_validate(mapping.json())
    upload = await upload_csv(
        client,
        fixture.dataset,
        b"id,person,org,since\nrel1,001,org1,2020-01-01\nrel2,001,org2,2021-01-01\n",
    )
    revision = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, version, upload)
    )
    assert [e.message for e in revision.errors] == ["This link type allows one target per source"]
    upload = await upload_csv(
        client, fixture.dataset, b"id,person,org,since\nrel1,001,org1,2020-01-01\n"
    )
    revision = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, version, upload)
    )
    assert revision.status == "ready", revision
    await approve(client, revision)
    links = (await client.get(f"{API}/ontology")).json()["links"]
    assert [link["properties"] for link in links] == [{"since": "2020-01-01"}]
    assert await versions(settings, "employed", "ontology_links") == [2]


async def test_new_mapping_refuses_retired_properties(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    people = await create_people(client)
    properties = [
        {**p, "deprecated": p["name"] == "country"} for p in await person_properties(client)
    ]
    await change(client, "object", "person", {"properties": properties})
    response = await client.post(
        f"{PREFIX}/{people.dataset.id}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {"country": "country"},
            "request_id": str(uuid4()),
        },
    )
    assert (response.status_code, response.json()) == (422, {"detail": "This property is retired"})
    revision = await finish_preview(client, settings, people)
    assert revision.status == "ready", revision


async def test_summary_replays_identically_after_a_migration(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await summary_fixture(client, settings)
    before = await ready_summary(client, settings, fixture)
    nickname = {"name": "nickname", "label": "Nickname", "kind": "text", "nullable": True}
    await change(
        client, "object", "person", {"properties": [*await person_properties(client), nickname]}
    )
    after = await publish_summary(client, await ready_summary(client, settings, fixture))
    assert after.result_sha256 == before.result_sha256
    assert after.source_lineage_sha256 == before.source_lineage_sha256
    assert after.definition_sha256 == before.definition_sha256


async def test_backup_replays_revisions_with_their_own_type_version(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    people = await create_people(client)
    await approve(client, await finish_preview(client, settings, people))
    await change(
        client,
        "value",
        "country_code",
        definition={
            "id": "country_code",
            "version": 1,
            "label": "Country code",
            "base": "text",
            "enum_values": ["GB"],
        },
    )
    properties = await person_properties(client)
    country = next(i for i, p in enumerate(properties) if p["name"] == "country")
    properties[country] = {
        **properties[country],
        "value_type": {"id": "country_code", "version": 1},
    }
    await change(client, "object", "person", {"properties": properties})
    destination = tmp_path / "evolved.json"
    await export_backup(settings, destination)
    await import_backup(restore_settings, destination)
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            rows = await session.execute(
                text(
                    "SELECT o.name, v.rule FROM ontology_violations v JOIN ontology_objects o "
                    "ON o.id = v.record_id ORDER BY 1"
                )
            )
            assert [tuple(r) for r in rows] == [("Bea", "enum")]
    finally:
        await database.close()
