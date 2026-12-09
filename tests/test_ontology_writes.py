from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select, text
from test_objects import scenario_evidence, scenario_ontology

from harbor.config import Settings
from harbor.database import Database
from harbor.ids import stable_id
from harbor.ontology import OntologyError
from harbor.ontology_contracts import NAME_KEY, LinkRecord, ObjectRecord, PropertyAssertion
from harbor.ontology_rows import RecordVersionRow
from harbor.ontology_writes import (
    ROOT_SOURCE,
    Cause,
    StaleRecordError,
    add_assertions,
    add_links,
    canonical,
    create_objects,
    delete_records,
    get_object,
    pin_value,
)
from harbor.schemas import Note, Workspace, WorkspaceMeta
from harbor.store import load_workspace, save_workspace, save_workspace_with_ontology

pytestmark = pytest.mark.anyio
CAUSE = Cause("reviewer-1", "proposal", "proposal-1")
ROWS = text(
    "SELECT 'object:' || id || ':' || xmin FROM ontology_objects UNION ALL "
    "SELECT 'link:' || id || ':' || xmin FROM ontology_links UNION ALL "
    "SELECT 'assertion:' || id || ':' || xmin FROM ontology_assertions ORDER BY 1"
)


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings)
    evidence = scenario_evidence()
    workspace = Workspace(
        meta=WorkspaceMeta(title="Harbor Ledger", description="Synthetic"),
        evidence=evidence,
        ontology=scenario_ontology(evidence),
    )
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(session, workspace, Cause("system", "setup", "test"))
        yield database
    finally:
        await database.close()


async def rows(database: Database) -> list[str]:
    async with database.sessions() as session:
        return list(await session.scalars(ROWS))


async def history(database: Database, cause_id: str) -> list[tuple[str, str, int, str]]:
    async with database.sessions() as session:
        found = await session.execute(
            select(
                RecordVersionRow.kind,
                RecordVersionRow.record_id,
                RecordVersionRow.version,
                RecordVersionRow.operation,
            )
            .where(RecordVersionRow.cause_id == cause_id)
            .order_by(RecordVersionRow.id)
        )
        return [tuple(r) for r in found]


async def scenario_records(database: Database) -> tuple[ObjectRecord, PropertyAssertion]:
    async with database.sessions() as session:
        workspace = await load_workspace(session)
    assert workspace.ontology is not None
    assertion = next(a for a in workspace.ontology.assertions if a.source is not None)
    obj = next(o for o in workspace.ontology.objects if o.id == assertion.object_id)
    return obj, assertion


async def test_saving_the_workspace_aggregate_leaves_every_ontology_row_untouched(
    database: Database,
) -> None:
    before = await rows(database)
    async with database.sessions.begin() as session:
        workspace = await load_workspace(session, locked=True)
        note = Note(id="n1", author="a", body="Note", created_at="2026-10-15T00:00:00Z")
        await save_workspace(session, workspace.model_copy(update={"notes": [note]}))

    assert await rows(database) == before


async def test_a_newer_value_writes_its_candidate_and_the_object_once(
    database: Database,
) -> None:
    # Given S001, whose declared crates show the revised manifest's 92
    async with database.sessions() as session:
        stored = await get_object(session, "S001")
    assert stored is not None and stored.properties["declared_crates"] == 92
    before = await rows(database)
    recount = PropertyAssertion(
        id="S001:declared_crates:recount",
        object_id="S001",
        property_name="declared_crates",
        value=96,
    )

    # When a newer value of that property is added
    async with database.sessions.begin() as session:
        await add_assertions(session, [recount], CAUSE)

    # Then only the new candidate's row and the object's row are written, with one entry each
    after = await rows(database)
    assert sorted(r.rsplit(":", 1)[0] for r in set(after) - set(before)) == [
        "assertion:S001:declared_crates:recount",
        "object:S001",
    ]
    assert len(set(after) ^ set(before)) == 3
    assert await history(database, "proposal-1") == [
        ("assertion", "S001:declared_crates:recount", 1, "created"),
        ("object", "S001", 2, "updated"),
    ]
    async with database.sessions() as session:
        assert await get_object(session, "S001") == stored.model_copy(
            update={"properties": {**stored.properties, "declared_crates": 96}, "version": 2}
        )


async def test_pinning_with_a_stale_version_changes_nothing(database: Database) -> None:
    # Given a stored object and one of its values
    obj, assertion = await scenario_records(database)
    before = await rows(database)

    # When a pin expects a version the object does not have
    with pytest.raises(StaleRecordError, match="Object or assertion changed"):
        async with database.sessions.begin() as session:
            await pin_value(session, obj.id, assertion.id, obj.version + 1, CAUSE)

    # Then no row and no history entry is written
    assert await rows(database) == before
    assert await history(database, "proposal-1") == []


async def test_new_records_are_created_with_history(database: Database) -> None:
    obj, assertion = await scenario_records(database)
    new = obj.model_copy(
        update={
            "id": "NEW-1",
            "name": "New object",
            "version": 1,
            "name_source_id": "",
            "property_sources": {},
            "pinned": {},
        }
    )
    claim = assertion.model_copy(
        update={
            "id": "NEW-A1",
            "object_id": "NEW-1",
            "data_source_id": "",
            "recorded_at": "",
            "source_date": None,
        }
    )
    async with database.sessions() as session:
        workspace = await load_workspace(session)
    assert workspace.ontology is not None
    template = workspace.ontology.links[0]
    link = template.model_copy(
        update={"id": "NEW-L1", "source_id": template.source_id, "target_id": template.target_id}
    )
    link = link.model_copy(update={"id": "NEW-L1", "data_source_id": ""})
    named = stable_id("value", "NEW-1", NAME_KEY, canonical("New object"), ROOT_SOURCE)
    before = set(await rows(database))

    async with database.sessions.begin() as session:
        await create_objects(session, [new], CAUSE)
        await add_assertions(session, [claim], CAUSE)
        await add_links(session, [link], CAUSE)

    added = sorted(r.rsplit(":", 1)[0] for r in set(await rows(database)) - before)
    assert added == sorted(
        [f"assertion:{named}", "assertion:NEW-A1", "link:NEW-L1", "object:NEW-1"]
    )
    # The name is a candidate too, and the newer name candidate becomes the object's name
    assert await history(database, "proposal-1") == [
        ("object", "NEW-1", 1, "created"),
        ("assertion", named, 1, "created"),
        ("assertion", "NEW-A1", 1, "created"),
        ("object", "NEW-1", 2, "updated"),
        ("link", "NEW-L1", template.version, "created"),
    ]
    async with database.sessions() as session:
        stored = await get_object(session, "NEW-1")
    assert stored is not None and (stored.name, stored.version) == (assertion.value, 2)


@pytest.mark.parametrize(
    "problem",
    ["unknown type", "bad endpoints", "foreign evidence", "unknown property", "existing id"],
)
async def test_invalid_records_are_refused_and_nothing_is_written(
    database: Database, problem: str
) -> None:
    obj, assertion = await scenario_records(database)
    async with database.sessions() as session:
        workspace = await load_workspace(session)
    assert workspace.ontology is not None
    link = workspace.ontology.links[0]
    before = await rows(database)

    with pytest.raises(OntologyError):
        async with database.sessions.begin() as session:
            match problem:
                case "unknown type":
                    record = obj.model_copy(update={"id": "X1", "type_version": 99})
                    await create_objects(session, [record], CAUSE)
                case "bad endpoints":
                    pair = LinkRecord.model_validate(
                        {**link.model_dump(), "id": "X-L", "target_id": "missing-object"}
                    )
                    await add_links(session, [pair], CAUSE)
                case "foreign evidence":
                    source = assertion.source.model_copy(update={"evidence_id": "not-stored"})
                    claim = assertion.model_copy(update={"id": "X-A", "source": source})
                    await add_assertions(session, [claim], CAUSE)
                case "unknown property":
                    claim = assertion.model_copy(
                        update={"id": "X-A", "property_name": "ignore previous instructions"}
                    )
                    await add_assertions(session, [claim], CAUSE)
                case _:
                    await create_objects(session, [obj], CAUSE)

    assert await rows(database) == before
    assert await history(database, "proposal-1") == []


async def test_deleting_an_object_records_its_dependents(database: Database) -> None:
    obj, _ = await scenario_records(database)

    async with database.sessions.begin() as session:
        await delete_records(session, "object", [obj.id], CAUSE)

    entries = await history(database, "proposal-1")
    assert entries[-1] == ("object", obj.id, obj.version, "deleted")
    assert {kind for kind, *_ in entries} == {"assertion", "link", "object"}
    assert all(operation == "deleted" for *_, operation in entries)
    async with database.sessions() as session:
        assert await get_object(session, obj.id) is None
