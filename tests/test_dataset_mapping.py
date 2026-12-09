from uuid import uuid4

import pytest

from harbor.dataset_contracts import Dataset, MappingRecipe
from harbor.dataset_parser import DatasetError
from harbor.ontology_contracts import ObjectType, OntologySnapshot, PropertyDefinition


def test_mapping_rejects_unaccounted_fields() -> None:
    # Given an existing person definition and an unused uploaded field.
    from harbor import dataset_mapping

    dataset = Dataset(
        id="people",
        name="People",
        kind="object",
        type_id="person",
        request_id=uuid4(),
        created_by="a",
        created_at="now",
    )
    ontology = OntologySnapshot(
        object_types=[ObjectType(id="person", label="Person", properties=[])],
        link_types=[],
        objects=[],
        assertions=[],
        links=[],
    )
    recipe = MappingRecipe(source_id_field="id", display_name_field="name")
    # When mapping an upload with an undisposed field, then reject the whole mapping.
    with pytest.raises(DatasetError, match="unmapped"):
        dataset_mapping.validate_mapping(dataset, recipe, ontology)
        dataset_mapping.validate_fields(recipe, ["id", "name", "secret"])


def test_a_mapping_into_the_objects_name_is_refused() -> None:
    # Given a person type that, like a legacy type, still declares a name property.
    from harbor import dataset_mapping

    dataset = Dataset(
        id="people",
        name="People",
        kind="object",
        type_id="person",
        request_id=uuid4(),
        created_by="a",
        created_at="now",
    )
    ontology = OntologySnapshot(
        object_types=[
            ObjectType(
                id="person",
                label="Person",
                properties=[PropertyDefinition(name="name", label="Name", kind="text")],
            )
        ],
        link_types=[],
        objects=[],
        assertions=[],
        links=[],
    )
    recipe = MappingRecipe(
        source_id_field="id", display_name_field="full_name", properties={"alias": "name"}
    )
    # When a mapping sends an upload field into name, then it is refused before any preview.
    with pytest.raises(
        DatasetError, match="An object's name comes from the display name field, not a property"
    ):
        dataset_mapping.validate_mapping(dataset, recipe, ontology)


def test_mapping_preserves_null_and_converts_declared_csv_integer() -> None:
    # Given a nullable integer property with a CSV numeric string.
    from harbor import dataset_mapping

    definition = PropertyDefinition(name="age", label="Age", kind="integer", nullable=True)
    # When converting explicit source values.
    number = dataset_mapping.convert_value("0042", definition, "csv")
    null = dataset_mapping.convert_value(None, definition, "json")
    # Then declared numbers convert while null remains null.
    assert number == 42
    assert null is None


@pytest.mark.parametrize("value", [True, 2.2, "2.2", "", "null"])
def test_integer_rejects_lossy_conversion(value: bool | float | str) -> None:
    # Given a value which cannot represent a declared integer exactly.
    from harbor import dataset_mapping

    definition = PropertyDefinition(name="age", label="Age", kind="integer")
    # When converting it, then reject instead of silently truncating or coercing.
    with pytest.raises(DatasetError):
        dataset_mapping.convert_value(value, definition, "csv")


def test_csv_nullable_json_accepts_literal_null() -> None:
    from harbor.dataset_mapping import convert_value

    definition = PropertyDefinition(name="metadata", label="Metadata", kind="json", nullable=True)
    assert convert_value("null", definition, "csv") is None


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"n":NaN}', '{"n":1e400}'])
def test_embedded_csv_json_rejects_ambiguous_values(raw: str) -> None:
    from harbor.dataset_mapping import convert_value

    definition = PropertyDefinition(name="metadata", label="Metadata", kind="json", nullable=True)
    with pytest.raises(DatasetError):
        convert_value(raw, definition, "csv")
