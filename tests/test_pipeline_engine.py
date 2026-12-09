import json
from hashlib import sha256
from typing import Literal
from uuid import UUID

import pytest
from pydantic import JsonValue

from harbor.dataset_contracts import MappingRecipe, ParsedUpload, SourceRow
from harbor.dataset_parser import DatasetError
from harbor.pipeline_contracts import (
    ConcatStep,
    FilterStep,
    LookupStep,
    LowercaseStep,
    PipelineStep,
    PipelineVersion,
    TrimStep,
    UppercaseStep,
)
from harbor.pipeline_engine import transform_upload


def version(steps: list[PipelineStep]) -> PipelineVersion:
    return PipelineVersion(
        steps=steps,
        request_id=UUID(int=1),
        pipeline_id="pipeline-1",
        version=1,
        created_by="editor",
        created_at="2026-09-25T00:00:00Z",
    )


def upload(values: list[dict[str, JsonValue]]) -> ParsedUpload:
    return ParsedUpload(
        fields=list(dict.fromkeys(key for row in values for key in row)),
        rows=[
            SourceRow(number=i + 7, locator=f"JSON /{i}", values=row)
            for i, row in enumerate(values)
        ],
    )


def test_chain_when_derived_fields_are_reused() -> None:
    # Given
    parsed = upload([{"id": "001", "name": "  Éloïse ", "code": "fr"}])
    pipeline = version(
        [
            TrimStep(op="trim", field="name", output="clean"),
            UppercaseStep(op="uppercase", field="clean", output="upper"),
            LowercaseStep(op="lowercase", field="upper", output="lower"),
            LookupStep(op="lookup", field="code", output="country", values={"fr": "France"}),
            ConcatStep(
                op="concat", fields=["lower", "country", "name"], separator=" / ", output="label"
            ),
        ]
    )
    # When
    result = transform_upload(
        parsed, MappingRecipe(source_id_field="id", display_name_field="label"), pipeline
    )
    # Then
    row = result.parsed.rows[0]
    assert row.values["label"] == "éloïse / France /   Éloïse "
    assert (row.number, row.locator, row.values["id"]) == (7, "JSON /0", "001")
    assert "clean" not in parsed.rows[0].values
    assert result.run.derivations[-1].input_fields == ["name", "code"]
    assert result.run.derivations[-1].step_indices == [0, 1, 2, 3, 4]
    assert result.consumed_fields == frozenset(
        {"name", "clean", "upper", "code", "lower", "country"}
    )
    assert [stat.changed_rows for stat in result.run.steps] == [1, 1, 1, 1, 1]


@pytest.mark.parametrize(
    "step",
    [
        TrimStep(op="trim", field="name", output="derived"),
        UppercaseStep(op="uppercase", field="name", output="derived"),
        LowercaseStep(op="lowercase", field="name", output="derived"),
        LookupStep(op="lookup", field="name", output="derived", values={"x": "x"}),
    ],
)
def test_presence_when_text_input_is_missing_or_null(step: PipelineStep) -> None:
    # Given
    parsed = upload([{"id": "a"}, {"id": "b", "name": None}, {"id": "c", "name": "x"}])
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([step]))
    # Then
    assert "derived" not in result.parsed.rows[0].values
    assert result.parsed.rows[1].values["derived"] is None
    assert result.run.steps[0].changed_rows == 2


@pytest.mark.parametrize("predicate", ["equals", "in"])
@pytest.mark.parametrize("operand,expected", [(False, "b"), (0, "i"), (0.0, "f"), ("0", "s")])
def test_filter_when_scalars_compare_equal_in_python(
    predicate: Literal["equals", "in"],
    operand: JsonValue,
    expected: str,
) -> None:
    # Given
    parsed = upload(
        [{"id": "b", "v": False}, {"id": "i", "v": 0}, {"id": "f", "v": 0.0}, {"id": "s", "v": "0"}]
    )
    step = FilterStep(
        op="filter", field="v", mode="keep", predicate=predicate, value=operand, values=[operand]
    )
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([step]))
    # Then
    assert [row.values["id"] for row in result.parsed.rows] == [expected]
    assert result.run.steps[0].changed_rows == 3
    assert result.run.steps[0].input_rows == 4
    assert result.run.steps[0].output_rows == 1


@pytest.mark.parametrize("predicate,expected", [("missing", [7]), ("null", [8]), ("equals", [8])])
def test_filter_when_missing_differs_from_null(
    predicate: Literal["missing", "null", "equals"],
    expected: list[int],
) -> None:
    # Given
    parsed = upload([{"id": "a"}, {"id": "b", "v": None}, {"id": "c", "v": ""}])
    step = FilterStep(op="filter", field="v", mode="keep", predicate=predicate)
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([step]))
    # Then
    assert [row.number for row in result.parsed.rows] == expected


def test_statistics_when_filters_remove_rows_in_different_order() -> None:
    # Given
    parsed = upload([{"id": "a", "v": "a"}, {"id": "b", "v": "b"}, {"id": "c", "v": "c"}])
    pipeline = version(
        [
            FilterStep(op="filter", field="v", mode="exclude", predicate="equals", value="c"),
            FilterStep(op="filter", field="v", mode="exclude", predicate="equals", value="a"),
            TrimStep(op="trim", field="v", output="clean"),
        ]
    )
    # When
    result = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)
    # Then
    assert result.run.excluded_rows == [7, 9]
    assert [s.excluded_rows for s in result.run.steps] == [[9], [7], []]
    assert [s.input_rows for s in result.run.steps] == [3, 2, 1]
    assert result.run.output_rows == 1
    assert result.parsed.rows[0].number == 8


def test_hash_when_key_order_changes() -> None:
    # Given
    parsed = upload([{"id": "001", "name": "中文"}])
    reordered = ParsedUpload(
        fields=parsed.fields,
        rows=[
            SourceRow(number=7, locator="JSON /0", values={"name": "中文", "id": "001"}),
        ],
    )
    expected = sha256(
        json.dumps(
            {
                "fields": ["id", "name"],
                "rows": [
                    {"number": 7, "locator": "JSON /0", "values": {"id": "001", "name": "中文"}},
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    # When
    results = [
        transform_upload(p, MappingRecipe(source_id_field="id"), version([]))
        for p in (parsed, reordered)
    ]
    # Then
    assert [r.run.output_sha256 for r in results] == [expected, expected]


@pytest.mark.parametrize("filter_first", [True, False])
def test_lookup_when_an_unmapped_row_is_filtered(filter_first: bool) -> None:
    # Given
    parsed = upload([{"id": "a", "v": "unknown"}, {"id": "b", "v": "ok"}])
    lookup = LookupStep(op="lookup", field="v", output="label", values={"ok": "OK"})
    drop = FilterStep(op="filter", field="v", mode="exclude", predicate="equals", value="unknown")
    pipeline = version([drop, lookup] if filter_first else [lookup, drop])
    # When / Then
    if filter_first:
        result = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)
        assert result.parsed.rows[0].values["label"] == "OK"
    else:
        with pytest.raises(DatasetError):
            _ = transform_upload(parsed, MappingRecipe(source_id_field="id"), pipeline)
