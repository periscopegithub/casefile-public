from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_dataset_support import dataset_lab as dataset_lab
from test_import_api import approved as approved
from test_import_api import jade as jade
from test_objects import seed

from harbor.config import Settings
from harbor.database import Database
from harbor.import_contracts import ImportBatch
from harbor.maintenance import export_backup, import_backup
from harbor.ontology_contracts import (
    Interface,
    LinkRecord,
    LinkType,
    ObjectType,
    PropertyDefinition,
    TypeRef,
    ValueType,
)
from harbor.ontology_rows import LinkRow, LinkTypeRow, ObjectRow, ObjectTypeRow
from harbor.ontology_writes import Cause, replace_ontology, replace_types
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio
CAUSE = Cause("test", "reset", "test")


async def stored_payloads(settings: Settings) -> list[tuple[type, dict]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            out: list[tuple[type, dict]] = []
            for row_model, contract in [
                (ObjectTypeRow, ObjectType),
                (LinkTypeRow, LinkType),
                (ObjectRow, None),
                (LinkRow, LinkRecord),
            ]:
                rows = await session.scalars(select(row_model))
                out += [(contract, r.payload) for r in rows if contract is not None]
            return out
    finally:
        await database.close()


async def test_legacy_seed_payloads_round_trip_unchanged(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    payloads = await stored_payloads(settings)
    assert any(contract is ObjectType for contract, _ in payloads)
    for contract, payload in payloads:
        assert contract.model_validate(payload).model_dump(mode="json") == payload


async def test_dataset_lab_payloads_round_trip_unchanged(
    dataset_lab: None, settings: Settings
) -> None:
    payloads = await stored_payloads(settings)
    assert {contract for contract, _ in payloads} == {ObjectType, LinkType}
    for contract, payload in payloads:
        assert contract.model_validate(payload).model_dump(mode="json") == payload


async def test_jade_import_payloads_round_trip_unchanged(
    approved: ImportBatch, settings: Settings
) -> None:
    payloads = await stored_payloads(settings)
    assert payloads
    for contract, payload in payloads:
        assert contract.model_validate(payload).model_dump(mode="json") == payload


def test_new_fields_default_and_stay_out_of_old_dumps() -> None:
    definition = ObjectType(
        id="shipment",
        label="Shipment",
        properties=[PropertyDefinition(name="name", label="Name", kind="text")],
    )
    assert definition.description == ""
    assert definition.implements == []
    assert definition.properties[0].value_type is None
    assert definition.properties[0].deprecated is False
    assert "implements" not in definition.model_dump(mode="json")
    link_type = LinkType(id="ships", label="Ships", allowed_pairs=[])
    assert link_type.cardinality == "many_to_many"
    assert link_type.source_label == link_type.target_label == ""
    assert link_type.properties == []
    link = LinkRecord.model_validate(
        {"id": "L1", "type_id": "ships", "source_id": "a", "target_id": "b", "evidence_ids": ["E"]}
    )
    assert link.properties == {}
    assert "properties" not in link.model_dump(mode="json")
    changed = definition.model_copy(update={"implements": [TypeRef(id="party", version=1)]})
    assert changed.model_dump(mode="json")["implements"] == [{"id": "party", "version": 1}]


@pytest.mark.parametrize(
    ("base", "facets", "field"),
    [
        ("boolean", {"pattern": "^x$"}, "pattern"),
        ("integer", {"enum_values": ["a"]}, "enum_values"),
        ("text", {"minimum": 1}, "minimum"),
        ("date", {"unit": "kg"}, "unit"),
        ("json", {"min_length": 1}, "min_length"),
    ],
)
def test_value_type_refuses_facets_that_do_not_fit_its_base(
    base: str, facets: dict, field: str
) -> None:
    with pytest.raises(ValidationError, match=field):
        ValueType.model_validate({"id": "facet", "label": "V", "base": base, **facets})


def test_value_type_and_interface_accept_fitting_facets() -> None:
    assert ValueType(
        id="crate_count", label="Crates", base="integer", minimum=0, maximum=100, unit="crates"
    )
    assert ValueType(id="incoterm", label="Incoterm", base="text", enum_values=["FOB", "CIF"])
    assert ValueType(id="day", label="Day", base="date", minimum=None, maximum=None)
    party = Interface(
        id="party",
        label="Party",
        properties=[
            PropertyDefinition(name="country", label="Country", kind="text", nullable=True)
        ],
    )
    assert party.version == 1
    with pytest.raises(ValidationError):
        Interface(id="empty", label="Empty", properties=[])


async def test_stored_payload_with_explicit_defaults_is_not_a_new_version(
    dataset_lab: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session)
            assert workspace.ontology is not None
            person = next(t for t in workspace.ontology.object_types if t.id == "person")
            following = person.model_copy(update={"version": 2})
            session.add(
                ObjectTypeRow(
                    id="person",
                    version=2,
                    payload={
                        **following.model_dump(mode="json"),
                        "description": "",
                        "implements": [],
                    },
                )
            )
            await session.flush()
            snapshot = workspace.ontology.model_copy(
                update={"object_types": [*workspace.ontology.object_types, following]}
            )
            await replace_types(session, snapshot)
    finally:
        await database.close()


async def test_format23_restore_then_replace_ontology(
    client: httpx.AsyncClient, settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    await seed(client, settings)
    destination = tmp_path / "format23.json"
    await export_backup(settings, destination)
    assert read_backup(destination).version <= 23
    await import_backup(restore_settings, destination)
    database = Database(restore_settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, locked=True)
            await replace_ontology(session, workspace, CAUSE)
        async with database.sessions() as session:
            links = await session.scalars(select(LinkRow))
            assert all(r.version == 1 for r in links)
    finally:
        await database.close()
