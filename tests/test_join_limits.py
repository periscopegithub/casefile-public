import pytest
from test_join_engine import join, reference
from test_pipeline_engine import upload, version

from harbor.dataset_contracts import MappingRecipe
from harbor.dataset_parser import DatasetError
from harbor.pipeline_engine import transform_upload


def test_join_expansion_is_bounded_by_canonical_output_size() -> None:
    ref = reference()
    ref = ref.model_copy(
        update={"rows": [ref.rows[0].model_copy(update={"values": {"name": "x" * 600_000}})]}
    )
    with pytest.raises(DatasetError, match="2 MiB"):
        transform_upload(
            upload([{"id": str(index), "bank_id": "001"} for index in range(4)]),
            MappingRecipe(source_id_field="id"),
            version([join()]).model_copy(update={"engine_version": "2"}),
            reference=ref,
        )


def test_join_outputs_count_toward_working_field_limit() -> None:
    step = join().model_copy(update={"outputs": {f"field{i}": f"value{i}" for i in range(99)}})
    with pytest.raises(DatasetError, match="100 working fields"):
        transform_upload(
            upload([{"id": "A", "bank_id": "001"}]),
            MappingRecipe(source_id_field="id"),
            version([step]).model_copy(update={"engine_version": "2"}),
            reference=reference(),
        )


def test_join_rejects_reference_rows_over_limit() -> None:
    ref = reference()
    ref = ref.model_copy(
        update={"rows": [ref.rows[0].model_copy(update={"source_id": str(i)}) for i in range(1001)]}
    )
    with pytest.raises(DatasetError, match="limits"):
        transform_upload(
            upload([{"id": "A", "bank_id": "001"}]),
            MappingRecipe(source_id_field="id"),
            version([join()]).model_copy(update={"engine_version": "2"}),
            reference=ref,
        )


def test_empty_approved_reference_retains_left_rows_and_excludes_inner_rows() -> None:
    ref = reference().model_copy(update={"rows": []})
    parsed = upload([{"id": "A", "bank_id": "001"}])
    left = transform_upload(
        parsed,
        MappingRecipe(source_id_field="id"),
        version([join()]).model_copy(update={"engine_version": "2"}),
        reference=ref,
    )
    inner = transform_upload(
        parsed,
        MappingRecipe(source_id_field="id"),
        version([join("inner")]).model_copy(update={"engine_version": "2"}),
        reference=ref,
    )
    assert left.parsed.rows == parsed.rows
    assert inner.parsed.rows == []
    assert inner.run.excluded_rows == [7]


def test_unknown_reference_field_is_invalid_even_without_matching_rows() -> None:
    with pytest.raises(DatasetError, match="unavailable"):
        transform_upload(
            upload([{"id": "A", "bank_id": "absent"}]),
            MappingRecipe(source_id_field="id"),
            version([join().model_copy(update={"outputs": {"unknown": "output"}})]).model_copy(
                update={"engine_version": "2"}
            ),
            reference=reference(),
        )


def test_match_with_only_missing_selected_values_does_not_report_a_changed_row() -> None:
    step = join().model_copy(update={"outputs": {"missing": "output"}})
    result = transform_upload(
        upload([{"id": "A", "bank_id": "001"}]),
        MappingRecipe(source_id_field="id"),
        version([step]).model_copy(update={"engine_version": "2"}),
        reference=reference(),
    )
    assert result.run.join is not None
    assert result.run.join.matched_rows == [7]
    assert result.run.steps[0].changed_rows == 0
    assert "output" not in result.parsed.rows[0].values
