from decimal import localcontext

import pytest
from fastapi import HTTPException
from test_summary_backup_result import published_history
from test_summary_engine import definition, properties, record

from harbor.analytical_comparison import comparison_groups
from harbor.analytical_contracts import ComparisonReference
from harbor.dataset_contracts import MappedRecord
from harbor.ontology_contracts import PropertyDefinition
from harbor.summary_contracts import SummaryDefinition, SummaryVersion
from harbor.summary_engine import calculate_summary
from harbor.summary_run_contracts import SummaryRun


def versions(
    before: list[MappedRecord],
    after: list[MappedRecord],
    spec: SummaryDefinition,
) -> tuple[tuple[SummaryRun, SummaryVersion], tuple[SummaryRun, SummaryVersion]]:
    archive = published_history()
    definition_version = SummaryVersion.model_validate(
        {
            **archive.summary_versions[0].model_dump(),
            **spec.model_dump(),
        }
    )
    run = archive.summary_runs[0].run
    declared = properties()
    if "currency" in spec.group_by:
        declared.append(PropertyDefinition(name="currency", label="Currency", kind="text"))
    return (
        (
            run.model_copy(update={"result": calculate_summary(spec, before, declared)}),
            definition_version,
        ),
        (
            run.model_copy(
                update={"id": "later", "result": calculate_summary(spec, after, declared)}
            ),
            definition_version,
        ),
    )


def test_delta_is_exact_under_low_decimal_precision() -> None:
    before, after = versions(
        [record("a", {"value": 10**60}), record("b", {"value": 0.001})],
        [record("a", {"value": 10**60}), record("b", {"value": 0.002})],
        definition(),
    )
    with localcontext() as context:
        context.prec = 2
        result = comparison_groups(before, after)
    deltas = [r for r in result[0].references if isinstance(r, ComparisonReference)]
    assert [(r.measure, r.difference, r.change) for r in deltas] == [
        ("rows", "0", "unchanged"),
        ("total", "0.001", "changed"),
    ]


def test_typed_keys_missing_null_and_added_absent_groups() -> None:
    before, after = versions(
        [
            record("m", {}),
            record("n", {"key": None}),
            record("b", {"key": False}),
            record("num", {"key": 0}),
            record("text", {"key": "0"}),
        ],
        [
            record("m", {}),
            record("n", {"key": None}),
            record("b", {"key": False}),
            record("num", {"key": 0}),
            record("empty", {"key": ""}),
        ],
        definition(("key",)),
    )
    result = comparison_groups(before, after)
    references = [
        r for item in result for r in item.references if isinstance(r, ComparisonReference)
    ]
    assert len(result) == 6 and len({r.group_key for r in references}) == 6
    sums = [r for r in references if r.measure == "total"]
    assert all(r.difference is None for r in sums)
    assert [r.change for r in sums].count("added") == 1
    assert [r.change for r in sums].count("absent") == 1


def test_currency_groups_never_cross_compare() -> None:
    spec = definition(("currency",))
    before, after = versions(
        [
            record("usd", {"currency": "USD", "value": 0.1}),
            record("eur", {"currency": "EUR", "value": 0.2}),
        ],
        [
            record("usd", {"currency": "USD", "value": 0.3}),
            record("eur", {"currency": "EUR", "value": 0.1}),
        ],
        spec,
    )
    references = [
        r
        for item in comparison_groups(before, after)
        for r in item.references
        if isinstance(r, ComparisonReference) and r.measure == "total"
    ]
    assert [(r.earlier, r.later, r.difference) for r in references] == [
        ("0.2", "0.1", "-0.1"),
        ("0.1", "0.3", "0.2"),
    ]


def test_missing_and_null_counts_survive_zero_sum() -> None:
    before, after = versions(
        [record("m", {}), record("n", {"value": None})],
        [record("m", {}), record("n", {"value": None}), record("z", {"value": 0})],
        definition(),
    )
    result = comparison_groups(before, after)[0]
    sums = [
        r for r in result.references if isinstance(r, ComparisonReference) and r.measure == "total"
    ]
    assert [(r.earlier, r.later, r.difference, r.change) for r in sums] == [
        (None, "0", None, "changed"),
    ]
    assert {r.kind for r in result.references} == {"summary", "comparison"}


@pytest.mark.parametrize("fault", ["summary", "groups", "measures", "dataset", "same_run"])
def test_incompatible_comparisons_are_denied(fault: str) -> None:
    before, after = versions([], [], definition())
    run, version = after
    match fault:
        case "summary":
            run = run.model_copy(update={"summary_id": "other"})
        case "groups":
            version = version.model_copy(update={"group_by": ("key",)})
        case "measures":
            version = version.model_copy(update={"measures": version.measures[:1]})
        case "dataset":
            version = version.model_copy(update={"dataset_id": "other"})
        case "same_run":
            run = run.model_copy(update={"id": before[0].id})
    with pytest.raises(HTTPException) as error:
        comparison_groups(before, (run, version))
    assert error.value.status_code == 404


def test_reference_ids_are_stable() -> None:
    before, after = versions([record("a", {"value": 1})], [], definition())
    result = comparison_groups(before, after)
    repeated = comparison_groups(before, after)
    assert result == repeated


def test_named_measure_limits_comparison_and_supporting_references() -> None:
    before, after = versions(
        [record("a", {"value": 10}), record("b", {"value": 5})],
        [record("a", {"value": 12})],
        definition(),
    )
    every = comparison_groups(before, after)
    assert {getattr(r, "measure", None) for g in every for r in g.references} == {"rows", "total"}
    named = comparison_groups(before, after, "total")
    assert {getattr(r, "measure", None) for g in named for r in g.references} == {"total"}
    assert all(
        isinstance(g.data, dict)
        and isinstance(g.data["comparisons"], list)
        and all(isinstance(c, dict) and c["measure"] == "total" for c in g.data["comparisons"])
        for g in named
    )
    with pytest.raises(HTTPException) as error:
        comparison_groups(before, after, "combined total")
    assert error.value.status_code == 404
