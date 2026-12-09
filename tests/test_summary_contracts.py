from importlib.util import find_spec
from uuid import uuid4

import pytest
from pydantic import JsonValue, ValidationError


def test_summary_contracts_exist_and_round_trip() -> None:
    assert find_spec("harbor.summary_contracts") is not None
    from harbor.summary_contracts import SaveSummaryVersion, Summary, SummaryVersion

    saved = SaveSummaryVersion.model_validate(
        {
            "dataset_id": "accounts",
            "group_by": ["currency"],
            "measures": [{"op": "sum", "name": "total", "property": "balance"}],
            "request_id": str(uuid4()),
        }
    )
    version = SummaryVersion(
        **saved.model_dump(),
        summary_id="summary",
        version=1,
        created_by="editor",
        created_at="2026-09-26T00:00:00Z",
    )
    summary = Summary(
        id="summary",
        name="Balances",
        request_id=uuid4(),
        created_by="editor",
        created_at="2026-09-26T00:00:00Z",
    )
    assert SummaryVersion.model_validate_json(version.model_dump_json()) == version
    assert summary.name == "Balances"
    assert saved.group_by == ("currency",)
    with pytest.raises(ValidationError):
        version.version = 2
    with pytest.raises(ValidationError):
        saved.measures[0].name = "edited"


@pytest.mark.parametrize(
    "changes",
    [
        {"group_by": ["a", "b", "c", "d"]},
        {"group_by": ["a", "a"]},
        {"group_by": [""]},
        {"measures": []},
        {"measures": [{"op": "count", "name": str(i)} for i in range(11)]},
        {"measures": [{"op": "count", "name": "n"}] * 2},
        {"measures": [{"op": "average", "name": "n"}]},
        {"measures": [{"op": "sum", "name": "n", "property": "amount"}]},
        {"measures": [{"op": "sum", "name": "n", "property": "fee_minor"}]},
        {
            "measures": [
                {"op": "sum", "name": "n", "property": "weight", "currency_property": "unit"}
            ]
        },
        {"dataset_id": " "},
        {"surprise": True},
    ],
)
def test_definition_rejects_invalid_configuration(changes: dict[str, JsonValue]) -> None:
    from harbor.summary_contracts import SummaryDefinition

    payload = {"dataset_id": "d", "measures": [{"op": "count", "name": "n"}]}
    with pytest.raises(ValidationError):
        SummaryDefinition.model_validate(payload | changes)


def test_definition_accepts_maximum_dimensions_and_measures() -> None:
    from harbor.summary_contracts import SummaryDefinition

    saved = SummaryDefinition.model_validate(
        {
            "dataset_id": "d",
            "group_by": ["a", "b", "c"],
            "measures": [{"op": "count", "name": str(i)} for i in range(10)],
        }
    )
    assert (len(saved.group_by), len(saved.measures)) == (3, 10)


@pytest.mark.parametrize("field", ["value", "missing_count", "null_count"])
def test_measure_counts_reject_booleans(field: str) -> None:
    from harbor.summary_contracts import SummaryMeasureResult

    payload: dict[str, JsonValue] = {"name": "n", "op": "count", "value": 1, "source_ids": []}
    with pytest.raises(ValidationError):
        SummaryMeasureResult.model_validate(payload | {field: True})


def test_result_input_rows_rejects_boolean() -> None:
    from harbor.summary_contracts import SummaryResult

    with pytest.raises(ValidationError):
        SummaryResult.model_validate(
            {
                "input_rows": True,
                "groups": [],
                "result_sha256": "a" * 64,
                "lineage_sha256": "b" * 64,
            }
        )
