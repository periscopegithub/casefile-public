from typing import Literal

import pytest
from pydantic import JsonValue, TypeAdapter
from test_pipeline_engine import upload, version

from harbor.dataset_contracts import EndpointMapping, MappingRecipe, ParsedUpload, SourceRow
from harbor.dataset_parser import MAX_BYTES, DatasetError
from harbor.pipeline_contracts import ConcatStep, FilterStep, LookupStep, PipelineStep, TrimStep
from harbor.pipeline_engine import transform_upload


@pytest.mark.parametrize("value", [None, "", "  ", 42, False, "x" * 501])
@pytest.mark.parametrize("field", ["id", "source", "target"])
def test_identity_when_invalid_row_would_be_filtered(value: JsonValue, field: str) -> None:
    # Given
    values: dict[str, JsonValue] = {"id": "r1", "source": "a", "target": "b"}
    values[field] = value
    parsed = upload([values])
    mapping = MappingRecipe(
        source_id_field="id",
        source=EndpointMapping(dataset_id="a", field="source"),
        target=EndpointMapping(dataset_id="b", field="target"),
    )
    pipeline = version([FilterStep(op="filter", field="id", mode="keep", predicate="missing")])
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, mapping, pipeline)


def test_duplicate_identity_when_only_one_row_would_survive() -> None:
    # Given
    parsed = upload([{"id": "001", "v": "keep"}, {"id": "001", "v": "drop"}])
    pipeline = version(
        [FilterStep(op="filter", field="v", mode="keep", predicate="equals", value="keep")]
    )
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize("role", ["id", "source", "target"])
def test_identity_when_mapping_references_derived_field(role: str) -> None:
    # Given
    parsed = upload([{"id": "001", "source": "s", "target": "t"}])
    mapping = MappingRecipe(
        source_id_field="derived" if role == "id" else "id",
        source=EndpointMapping(dataset_id="s", field="derived" if role == "source" else "source"),
        target=EndpointMapping(dataset_id="t", field="derived" if role == "target" else "target"),
    )
    pipeline = version([TrimStep(op="trim", field="id", output="derived")])
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, mapping, pipeline)


@pytest.mark.parametrize(
    "steps",
    [
        [TrimStep(op="trim", field="v", output="id")],
        [TrimStep(op="trim", field="v", output="v")],
        [
            TrimStep(op="trim", field="v", output="out"),
            TrimStep(op="trim", field="v", output="out"),
        ],
        [
            TrimStep(op="trim", field="later", output="first"),
            TrimStep(op="trim", field="v", output="later"),
        ],
        [FilterStep(op="filter", field="later", mode="keep", predicate="missing")],
        [ConcatStep(op="concat", fields=["v", "absent"], separator="", output="out")],
    ],
)
def test_plan_when_fields_collide_or_are_unavailable(steps: list[PipelineStep]) -> None:
    # Given
    parsed = upload([{"id": "a", "v": "x"}])
    pipeline = version([]).model_copy(update={"steps": steps})
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize("value", [None, 0, False, ["x"], {"x": "y"}])
def test_concat_when_input_is_not_a_present_string(value: JsonValue) -> None:
    # Given
    parsed = upload([{"id": "a", "v": value}])
    pipeline = version([ConcatStep(op="concat", fields=["id", "v"], separator="", output="out")])
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


def test_concat_when_row_is_missing_a_declared_field() -> None:
    # Given
    parsed = upload([{"id": "a"}, {"id": "b", "v": "yes"}])
    pipeline = version([ConcatStep(op="concat", fields=["v"], separator="", output="out")])
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize("op", ["trim", "uppercase", "lowercase", "lookup"])
@pytest.mark.parametrize("value", [42, False, [], {}])
def test_text_operation_when_input_has_wrong_type(op: str, value: JsonValue) -> None:
    # Given
    parsed = upload([{"id": "a", "v": value}])
    step = TypeAdapter[PipelineStep](PipelineStep).validate_python(
        {"op": op, "field": "v", "output": "out", **({"values": {}} if op == "lookup" else {})}
    )
    pipeline = version([step])
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize("count", [0, 1001])
def test_raw_rows_when_count_is_outside_limits(count: int) -> None:
    # Given
    parsed = ParsedUpload(
        fields=["id"],
        rows=[
            SourceRow(number=i + 1, locator=f"JSON /{i}", values={"id": str(i)})
            for i in range(count)
        ],
    )
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))


@pytest.mark.parametrize("fields", [["id", "id"], ["id", " "], ["id", "x" * 201], []])
def test_raw_fields_when_metadata_is_invalid(fields: list[str]) -> None:
    # Given
    parsed = ParsedUpload(fields=fields, rows=upload([{"id": "a"}]).rows)
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))


@pytest.mark.parametrize("value", [float("inf"), float("nan"), "\ud800", "nul\x00value"])
def test_raw_value_when_not_supported_json(value: JsonValue) -> None:
    # Given
    parsed = upload([{"id": "a", "v": {"nested": [value]}}])
    pipeline = version([FilterStep(op="filter", field="id", mode="keep", predicate="missing")])
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize("kind", ["raw", "transformed"])
def test_bytes_when_limit_is_exceeded(kind: Literal["raw", "transformed"]) -> None:
    # Given
    size = MAX_BYTES if kind == "raw" else 1
    parsed = upload([{"id": "a", "v": "é" * size}])
    pipeline = version(
        [LookupStep(op="lookup", field="id", output="out", values={"a": "x" * MAX_BYTES})]
        if kind == "transformed"
        else []
    )
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


@pytest.mark.parametrize("count", [100, 101])
def test_working_fields_when_at_or_over_limit(count: int) -> None:
    # Given
    parsed = upload([{"id": "a", **{f"v{i}": "x" for i in range(98)}}])
    pipeline = version(
        [TrimStep(op="trim", field="id", output=f"derived{i}") for i in range(count - 99)]
    )
    # When
    if count == 100:
        result = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)
        # Then
        assert len(result.run.fields) == 100
    else:
        with pytest.raises(DatasetError):
            _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)


def test_step_count_when_mutated_version_exceeds_limit() -> None:
    # Given
    pipeline = version([])
    pipeline.steps.extend(TrimStep(op="trim", field="id", output=f"v{i}") for i in range(21))
    # When
    with pytest.raises(DatasetError):
        _ = transform_upload(upload([{"id": "a"}]), MappingRecipe(source_id_field="id"), pipeline)


def test_boundaries_when_1000_rows_and_20_steps_are_valid() -> None:
    # Given
    parsed = upload([{"id": str(i)} for i in range(1000)])
    pipeline = version([TrimStep(op="trim", field="id", output=f"v{i}") for i in range(20)])
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)
    # Then
    assert result.run.output_rows == 1000
    assert len(result.run.steps) == 20
