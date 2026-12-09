import pytest

from harbor.ontology import OntologyError, validate_snapshot
from harbor.ontology_contracts import ObjectRecord, ObjectType, OntologySnapshot, PropertyDefinition
from harbor.schemas import Workspace, WorkspaceMeta


def test_nullable_structured_properties_preserve_source_types() -> None:
    # Given imported null, array and JSON fields with explicit schema types.
    definition = ObjectType(
        id="person",
        label="Person",
        properties=[
            PropertyDefinition(name="aliases", label="Aliases", kind="json"),
            PropertyDefinition(name="notes", label="Notes", kind="text", nullable=True),
        ],
    )
    record = ObjectRecord(
        id="p1",
        type_id="person",
        name="Synthetic Person",
        properties={"aliases": ["Alpha", "Beta"], "notes": None},
    )
    snapshot = OntologySnapshot(
        object_types=[definition], link_types=[], objects=[record], assertions=[], links=[]
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title="Test", description="Synthetic"),
        evidence=[],
        hypotheses=[],
    )
    # When validating the imported record.
    validate_snapshot(snapshot, workspace)
    # Then typed values survive serialization without stringifying or dropping nulls.
    assert ObjectRecord.model_validate_json(record.model_dump_json()).properties == {
        "aliases": ["Alpha", "Beta"],
        "notes": None,
    }


def test_null_requires_nullable_property_definition() -> None:
    # Given a non-nullable schema and a null input.
    record = ObjectRecord(id="p1", type_id="person", name="Synthetic", properties={"alias": None})
    snapshot = OntologySnapshot(
        object_types=[
            ObjectType(
                id="person",
                label="Person",
                properties=[
                    PropertyDefinition(name="alias", label="Alias", kind="text"),
                ],
            )
        ],
        link_types=[],
        objects=[record],
        assertions=[],
        links=[],
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title="Test", description="Synthetic"),
        evidence=[],
        hypotheses=[],
    )
    # When validating, then the schema rejects null rather than weakening all properties.
    with pytest.raises(OntologyError, match="Property requires text"):
        validate_snapshot(snapshot, workspace)
