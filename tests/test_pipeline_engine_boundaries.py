from dataclasses import FrozenInstanceError

import pytest
from pydantic import JsonValue
from test_pipeline_engine import upload, version

from harbor.dataset_contracts import MappingRecipe, MappingVersion, ParsedUpload, SourceRow
from harbor.dataset_parser import MAX_BYTES, DatasetError, parse_upload
from harbor.pipeline_contracts import ConcatStep, FilterStep, TrimStep
from harbor.pipeline_engine import transform_upload


@pytest.mark.parametrize("excess", [0, 1])
def test_canonical_bytes_when_exactly_at_limit(excess: int) -> None:
    # Given
    envelope = (
        b'{"fields":["id","v"],"rows":[{"locator":"JSON /0",'
        + b'"number":7,"values":{"id":"a","v":""}}]}'
    )
    parsed = upload([{"id": "a", "v": "x" * (MAX_BYTES - len(envelope) + excess)}])
    # When
    if excess:
        with pytest.raises(DatasetError):
            _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
    else:
        result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
        # Then
        assert result.run.output_rows == 1


def test_intermediate_size_when_later_filter_would_remove_expansion() -> None:
    # Given
    parsed = upload([{"id": "a", "v": "x" * 30000}])
    pipeline = version(
        [
            ConcatStep(op="concat", fields=["v"] * 100, separator="", output="large"),
            FilterStep(op="filter", field="id", mode="keep", predicate="missing"),
        ]
    )
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize(
    "parsed",
    [
        ParsedUpload(
            fields=["id"],
            rows=[SourceRow(number=1, locator="r", values={"id": "a", "hidden": "x"})],
        ),
        ParsedUpload(fields=["id"], rows=[SourceRow(number=0, locator="r", values={"id": "a"})]),
        ParsedUpload(fields=["id"], rows=[SourceRow(number=1, locator=" ", values={"id": "a"})]),
        ParsedUpload(
            fields=["id"],
            rows=[
                SourceRow(number=1, locator="r", values={"id": "a"}),
                SourceRow(number=1, locator="s", values={"id": "b"}),
            ],
        ),
        upload([{"id": "a", **{f"v{i}": "x" for i in range(100)}}]),
    ],
)
def test_direct_upload_when_metadata_is_inconsistent(parsed: ParsedUpload) -> None:
    # Given
    mapping = MappingRecipe(source_id_field="id")
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, mapping, version([]))


def test_version_when_engine_is_unsupported() -> None:
    # Given
    pipeline = version([]).model_copy(update={"engine_version": "999"})
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(upload([{"id": "a"}]), MappingRecipe(source_id_field="id"), pipeline)


def test_identifiers_when_whitespace_and_leading_zeroes_are_meaningful() -> None:
    # Given
    parsed = upload([{"id": "001"}, {"id": "1"}, {"id": " 1 "}, {"id": "x" * 500}])
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
    # Then
    assert [row.values["id"] for row in result.parsed.rows] == ["001", "1", " 1 ", "x" * 500]


def test_output_when_every_row_is_filtered() -> None:
    # Given
    parsed = upload([{"id": "a", "v": "x"}])
    pipeline = version(
        [
            FilterStep(op="filter", field="id", mode="keep", predicate="missing"),
            TrimStep(op="trim", field="v", output="clean"),
        ]
    )
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)
    # Then
    assert result.parsed.rows == []
    assert result.run.fields == ["id", "v", "clean"]
    assert result.run.steps[1].changed_rows == 0
    assert result.run.excluded_rows == [7]
    assert result.run.derivations[0].input_fields == ["v"]


def test_output_when_nested_value_is_mutated_by_consumer() -> None:
    # Given
    parsed = upload([{"id": "a", "nested": {"v": ["original"]}}])
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
    # When
    nested = result.parsed.rows[0].values["nested"]
    assert isinstance(nested, dict)
    nested["v"] = "changed"
    # Then
    assert parsed.rows[0].values["nested"] == {"v": ["original"]}


@pytest.mark.parametrize("field", ["parsed", "run", "consumed_fields"])
def test_result_when_attribute_is_reassigned(field: str) -> None:
    # Given
    result = transform_upload(
        upload([{"id": "a"}]), MappingRecipe(source_id_field="id"), version([])
    )
    # When
    with pytest.raises(FrozenInstanceError):
        setattr(result, field, None)


@pytest.mark.parametrize("value", [False, 0, 0.0, None, ""])
def test_hash_when_scalar_value_changes(value: JsonValue) -> None:
    # Given
    missing = ParsedUpload(fields=["id", "v"], rows=upload([{"id": "a"}]).rows)
    baseline = transform_upload(missing, MappingRecipe(source_id_field="id"), version([]))
    parsed = upload([{"id": "a", "v": value}])
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
    # Then
    assert result.run.output_sha256 != baseline.run.output_sha256


def test_public_driver_when_csv_is_transformed() -> None:
    # Given
    parsed = parse_upload(b"id,name,keep\n001, Ada ,yes\n002, Grace ,no\n", "csv")
    pipeline = version(
        [
            TrimStep(op="trim", field="name", output="clean_name"),
            FilterStep(op="filter", field="keep", mode="keep", predicate="equals", value="yes"),
        ]
    )
    # When
    result = transform_upload(
        parsed, MappingRecipe(source_id_field="id", display_name_field="clean_name"), pipeline
    )
    # Then
    assert result.parsed.rows[0].values["clean_name"] == "Ada"
    assert result.parsed.rows[0].locator == "CSV row 2"
    assert result.run.excluded_rows == [2]


def test_mapping_when_version_subclass_contains_persistence_metadata() -> None:
    # Given
    pipeline = version([TrimStep(op="trim", field="name", output="clean")])
    mapping = MappingVersion(
        source_id_field="id",
        display_name_field="clean",
        dataset_id="dataset-1",
        version=1,
        request_id=pipeline.request_id,
        created_by="editor",
        created_at="now",
    )
    parsed = upload([{"id": "001", "name": " Ada "}])
    # When
    result = transform_upload(parsed, mapping, pipeline)
    # Then
    assert result.parsed.rows[0].values["clean"] == "Ada"
