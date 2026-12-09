from uuid import uuid4

import pytest

from harbor.dashboard_contracts import SummaryBarPanel
from harbor.dashboard_resolution import publication_order, validate_bar_reference
from harbor.summary_contracts import SummaryVersion, SumMeasure
from harbor.summary_run_contracts import SummaryRun


def monetary_reference() -> tuple[SummaryBarPanel, SummaryVersion, SummaryRun]:
    panel = SummaryBarPanel(
        id=str(uuid4()),
        title="Amount",
        kind="summary_bar",
        summary_id="summary",
        run_id="run",
        measure="Total",
        currency="USD",
    )
    definition = SummaryVersion.model_validate(
        {
            "summary_id": "summary",
            "version": 1,
            "dataset_id": "dataset",
            "group_by": ["currency"],
            "measures": [{"op": "sum", "name": "Total", "property": "amount"}],
            "request_id": str(uuid4()),
            "created_by": "actor",
            "created_at": "2026-09-30",
        }
    )
    run = SummaryRun.model_validate(
        {
            "id": "run",
            "job_id": "run",
            "summary_id": "summary",
            "dataset_id": "dataset",
            "definition_version": 1,
            "input_revision_id": "revision",
            "expected_version": 1,
            "request_id": str(uuid4()),
            "status": "published",
            "definition_sha256": "a" * 64,
            "engine_version": "1",
            "created_by": "actor",
            "created_at": "2026-09-30",
            "result": {
                "input_rows": 1,
                "result_sha256": "b" * 64,
                "lineage_sha256": "c" * 64,
                "groups": [
                    {
                        "keys": [{"property": "currency", "kind": "string", "value": "USD"}],
                        "input_rows": 1,
                        "source_ids": [],
                        "measures": [
                            {
                                "op": "sum",
                                "name": "Total",
                                "value": None,
                                "source_ids": [],
                                "null_count": 1,
                            }
                        ],
                    }
                ],
            },
        }
    )
    return panel, definition, run


def test_monetary_all_null_groups_remain_available() -> None:
    panel, definition, run = monetary_reference()
    validate_bar_reference(panel, definition, run)
    assert run.result and run.result.groups[0].measures[0].value is None


@pytest.mark.parametrize("currency", [None, "EUR"])
def test_monetary_chart_requires_existing_currency(currency: str | None) -> None:
    panel, definition, run = monetary_reference()
    with pytest.raises(ValueError):
        validate_bar_reference(panel.model_copy(update={"currency": currency}), definition, run)


def test_bar_requires_defined_measure() -> None:
    panel, definition, run = monetary_reference()
    with pytest.raises(ValueError):
        validate_bar_reference(panel.model_copy(update={"measure": "Unknown"}), definition, run)


def test_currency_grouped_sum_requires_currency_even_without_monetary_property_name() -> None:
    panel, definition, run = monetary_reference()
    definition = definition.model_copy(
        update={"measures": (SumMeasure(op="sum", name="Total", property="value"),)}
    )
    validate_bar_reference(panel, definition, run)
    with pytest.raises(ValueError):
        validate_bar_reference(panel.model_copy(update={"currency": None}), definition, run)


def test_newer_run_uses_publication_not_creation_order() -> None:
    _, _, run = monetary_reference()
    early_created = run.model_copy(
        update={
            "created_at": "2026-01-01",
            "reviewed_at": "2026-09-30",
            "applied_version": 3,
        }
    )
    late_created = run.model_copy(
        update={
            "created_at": "2026-09-01",
            "reviewed_at": "2026-09-29",
            "applied_version": 2,
        }
    )
    assert publication_order(early_created) > publication_order(late_created)
