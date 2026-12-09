from typing import Literal

import pytest
from pydantic import JsonValue, ValidationError
from test_pipeline_engine import upload, version

from harbor.dataset_contracts import MappingRecipe
from harbor.dataset_parser import DatasetError
from harbor.join_contracts import (
    JoinReference,
    JoinStep,
    ReferenceManifest,
    ReferenceRecord,
    ReferenceSnapshot,
)
from harbor.pipeline_contracts import FilterStep, TrimStep
from harbor.pipeline_engine import transform_upload


def reference() -> ReferenceSnapshot:
    return ReferenceSnapshot(
        manifest=ReferenceManifest(
            dataset_id="banks",
            revision_id="v1",
            source_sha256="a" * 64,
            mapping_version=1,
            snapshot_sha256="b" * 64,
        ),
        fields=["name", "nullable", "missing", "flag", "count"],
        rows=[
            ReferenceRecord(
                source_id="001",
                row_number=1,
                locator="CSV record 1",
                values={"name": " Bank A ", "nullable": None, "flag": False, "count": 0},
                raw_values={"bank_id": "001", "name": " Bank A "},
            )
        ],
    )


def join(mode: Literal["left", "inner"] = "left") -> JoinStep:
    return JoinStep(
        op="join",
        field="bank_id",
        reference=JoinReference(dataset_id="banks", revision_id="v1"),
        mode=mode,
        outputs={"name": "institution"},
    )


@pytest.mark.parametrize("mode,expected", [("left", [7, 8, 9]), ("inner", [7, 8])])
def test_join_preserves_primary_identity_and_many_to_one_matches(
    mode: Literal["left", "inner"], expected: list[int]
) -> None:
    parsed = upload(
        [
            {"id": "A", "bank_id": "001"},
            {"id": "B", "bank_id": "001"},
            {"id": "C", "bank_id": "001 "},
        ]
    )
    pipeline = version([join(mode)]).model_copy(update={"engine_version": "2"})
    result = transform_upload(
        parsed, MappingRecipe(source_id_field="id"), pipeline, reference=reference()
    )
    assert [r.number for r in result.parsed.rows] == expected
    assert result.parsed.rows[0].values == {"id": "A", "bank_id": "001", "institution": " Bank A "}
    assert result.parsed.rows[0].locator == "JSON /0"
    assert result.run.join is not None
    assert result.run.join.matched_rows == [7, 8]
    assert result.run.join.unmatched_rows == [9]
    assert result.run.excluded_rows == ([9] if mode == "inner" else [])


def test_join_keeps_missing_null_false_zero_and_empty_keys_distinct() -> None:
    step = join().model_copy(
        update={"outputs": {"nullable": "n", "missing": "m", "flag": "f", "count": "z"}}
    )
    parsed = upload(
        [
            {"id": "A", "bank_id": "001"},
            {"id": "B"},
            {"id": "C", "bank_id": None},
            {"id": "D", "bank_id": ""},
        ]
    )
    result = transform_upload(
        parsed,
        MappingRecipe(source_id_field="id"),
        version([step]).model_copy(update={"engine_version": "2"}),
        reference=reference(),
    )
    assert result.parsed.rows[0].values == {
        "id": "A",
        "bank_id": "001",
        "n": None,
        "f": False,
        "z": 0,
    }
    assert result.parsed.rows[1:] == parsed.rows[1:]


@pytest.mark.parametrize("invalid", [False, 0, 1.0, [], {}])
def test_join_rejects_invalid_keys_before_filtering(invalid: JsonValue) -> None:
    parsed = upload([{"id": "A", "bank_id": invalid}])
    plan = version(
        [FilterStep(op="filter", field="id", mode="exclude", predicate="equals", value="A"), join()]
    )
    with pytest.raises(DatasetError, match="join key"):
        transform_upload(
            parsed,
            MappingRecipe(source_id_field="id"),
            plan.model_copy(update={"engine_version": "2"}),
            reference=reference(),
        )


def test_join_output_can_feed_later_step_with_transitive_lineage() -> None:
    plan = version([join(), TrimStep(op="trim", field="institution", output="clean")])
    result = transform_upload(
        upload([{"id": "A", "bank_id": "001"}]),
        MappingRecipe(source_id_field="id"),
        plan.model_copy(update={"engine_version": "2"}),
        reference=reference(),
    )
    assert result.parsed.rows[0].values["clean"] == "Bank A"
    assert result.run.derivations[-1].step_indices == [0, 1]
    assert result.run.derivations[-1].input_fields == ["bank_id"]


def test_join_rejects_duplicate_reference_identifiers() -> None:
    ref = reference()
    with pytest.raises(DatasetError, match="unique"):
        transform_upload(
            upload([{"id": "A", "bank_id": "001"}]),
            MappingRecipe(source_id_field="id"),
            version([join()]).model_copy(update={"engine_version": "2"}),
            reference=ref.model_copy(update={"rows": ref.rows + ref.rows}),
        )


@pytest.mark.parametrize("output", ["id", "bank_id"])
def test_join_cannot_overwrite_raw_fields(output: str) -> None:
    with pytest.raises((DatasetError, ValidationError)):
        transform_upload(
            upload([{"id": "A", "bank_id": "001"}]),
            MappingRecipe(source_id_field="id"),
            version([join().model_copy(update={"outputs": {"name": output}})]).model_copy(
                update={"engine_version": "2"}
            ),
            reference=reference(),
        )


def test_join_requires_raw_key_even_when_derived_key_would_match() -> None:
    plan = version(
        [
            TrimStep(op="trim", field="bank_id", output="clean_key"),
            join().model_copy(update={"field": "clean_key"}),
        ]
    )
    with pytest.raises(DatasetError, match="raw"):
        transform_upload(
            upload([{"id": "A", "bank_id": "001"}]),
            MappingRecipe(source_id_field="id"),
            plan.model_copy(update={"engine_version": "2"}),
            reference=reference(),
        )


def test_join_rejects_multiple_joins() -> None:
    with pytest.raises(ValidationError, match="one join"):
        version([join(), join().model_copy(update={"outputs": {"name": "other"}})])


def test_join_keeps_engine_one_output_reproducible() -> None:
    parsed = upload([{"id": "A", "bank_id": "001"}])
    with pytest.raises(DatasetError, match="engine version 2"):
        transform_upload(
            parsed, MappingRecipe(source_id_field="id"), version([join()]), reference=reference()
        )
    a = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
    b = transform_upload(parsed, MappingRecipe(source_id_field="id"), version([]))
    assert a.run == b.run
    assert a.run.engine_version == "1"
