from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from harbor.pipeline_contracts import FilterStep, PipelineStep, SavePipelineVersion, TrimStep


@pytest.mark.parametrize(
    "steps",
    [
        [
            {"op": "trim", "field": "raw", "output": "x"},
            {"op": "trim", "field": "raw", "output": "x"},
        ],
        [
            {"op": "trim", "field": "later", "output": "x"},
            {"op": "trim", "field": "raw", "output": "later"},
        ],
        [
            {"op": "filter", "field": "later", "mode": "keep", "predicate": "missing"},
            {"op": "trim", "field": "raw", "output": "later"},
        ],
        [{"op": "concat", "fields": ["x"], "separator": "", "output": "x"}],
    ],
)
def test_save_when_plan_has_duplicate_outputs_or_forward_references(
    steps: list[dict[str, JsonValue]],
) -> None:
    # Given
    payload = {"request_id": str(UUID(int=1)), "steps": steps}
    # When
    with pytest.raises(ValidationError):
        _ = SavePipelineVersion.model_validate(payload)


@pytest.mark.parametrize("operand", [[], {}, float("nan"), float("inf")])
def test_filter_contract_when_operand_is_not_a_finite_scalar(operand: JsonValue) -> None:
    # Given
    payload = {
        "op": "filter",
        "field": "x",
        "mode": "keep",
        "predicate": "equals",
        "value": operand,
    }
    # When
    with pytest.raises(ValidationError):
        _ = FilterStep.model_validate(payload)


def test_save_when_plan_has_twenty_one_steps() -> None:
    # Given
    steps: list[PipelineStep] = [
        TrimStep(op="trim", field="raw", output=f"x{i}") for i in range(21)
    ]
    # When
    with pytest.raises(ValidationError):
        _ = SavePipelineVersion(steps=steps, request_id=UUID(int=1))
