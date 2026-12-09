import pytest
from test_summary_backup_result import published_history
from test_summary_engine import record

from harbor.analytical_comparison import comparison_groups, measure_units, summary_references
from harbor.analytical_contracts import SummaryReference
from harbor.ontology_contracts import PropertyDefinition
from harbor.summary_contracts import CountMeasure, SummaryGroupKey, SummaryVersion, SumMeasure
from harbor.summary_engine import calculate_summary
from harbor.summary_run_contracts import SummaryRun


def monetary_run(amount: int | None) -> tuple[SummaryRun, SummaryVersion]:
    archive = published_history()
    definition = archive.summary_versions[0].model_copy(
        update={
            "group_by": ("currency", "settlement"),
            "measures": (
                CountMeasure(op="count", name="Rows"),
                SumMeasure(op="sum", name="Minor", property="amount_minor"),
                SumMeasure(op="sum", name="Balance", property="balance"),
                SumMeasure(op="sum", name="Quantity", property="quantity"),
                SumMeasure(
                    op="sum", name="Custom", property="custom_minor", currency_property="settlement"
                ),
            ),
        }
    )
    properties = [
        PropertyDefinition(name=name, label=name, kind="integer")
        for name in ("amount_minor", "balance", "quantity", "custom_minor")
    ]
    properties.extend(
        PropertyDefinition(name=name, label=name, kind="text")
        for name in ("currency", "settlement")
    )
    rows = (
        []
        if amount is None
        else [
            record(
                "a",
                {
                    "currency": "USD",
                    "settlement": "JPY",
                    "amount_minor": amount,
                    "balance": amount,
                    "quantity": amount,
                    "custom_minor": amount,
                },
            )
        ]
    )
    run = archive.summary_runs[0].run.model_copy(
        update={
            "id": f"run-{amount}",
            "result": calculate_summary(definition, rows, properties),
        }
    )
    return run, definition


def test_summary_reference_units_come_from_pinned_measures() -> None:
    run, definition = monetary_run(13000)
    references = summary_references(run, definition, 0)
    assert [
        (r.measure, r.value, r.unit, r.currency)
        for r in references
        if isinstance(r, SummaryReference)
    ] == [
        ("Rows", 1, "count", None),
        ("Minor", "13000", "minor_units", "USD"),
        ("Balance", "13000", "numeric", "USD"),
        ("Quantity", "13000", "numeric", None),
        ("Custom", "13000", "minor_units", "JPY"),
    ]


@pytest.mark.parametrize(
    "before,after,change",
    [(13000, 15000, "changed"), (None, 13000, "added"), (13000, None, "absent")],
)
def test_comparison_and_supporting_references_keep_measure_units(
    before: int | None,
    after: int | None,
    change: str,
) -> None:
    result = comparison_groups(monetary_run(before), monetary_run(after))[0]
    references = [r for r in result.references if r.kind == "comparison"]
    assert [(r.measure, r.unit, r.currency) for r in references] == [
        ("Rows", "count", None),
        ("Minor", "minor_units", "USD"),
        ("Balance", "numeric", "USD"),
        ("Quantity", "numeric", None),
        ("Custom", "minor_units", "JPY"),
    ]
    minor = next(r for r in references if r.measure == "Minor")
    assert minor.change == change
    assert minor.difference == ("2000" if before is not None and after is not None else None)
    assert all(
        (r.unit, r.currency) == ("minor_units", "USD")
        for r in result.references
        if r.kind == "summary" and r.measure == "Minor"
    )


@pytest.mark.parametrize(
    "key",
    [
        SummaryGroupKey(property="currency", kind="missing"),
        SummaryGroupKey(property="currency", kind="null"),
        SummaryGroupKey(property="currency", kind="number", value="123"),
        SummaryGroupKey(property="currency", kind="boolean", value=True),
        SummaryGroupKey(property="other", kind="string", value="EUR"),
    ],
)
def test_currency_requires_the_matching_typed_string_key(key: SummaryGroupKey) -> None:
    run, definition = monetary_run(13000)
    assert run.result is not None
    group = run.result.groups[0].model_copy(update={"keys": (key,)})
    assert measure_units(definition.measures[1], group) == {"unit": "minor_units", "currency": None}
