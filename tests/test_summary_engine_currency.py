import pytest
from test_summary_engine import record

from harbor.ontology_contracts import PropertyDefinition, PropertyValue
from harbor.summary_contracts import SummaryDefinition
from harbor.summary_engine import SummaryError, calculate_summary


def declared_currency() -> list[PropertyDefinition]:
    return [
        PropertyDefinition(name="net_balance", label="Net", kind="number"),
        PropertyDefinition(name="currency", label="Currency", kind="text"),
        PropertyDefinition(name="label", label="Label", kind="text"),
    ]


@pytest.mark.parametrize("override", [None, "label"])
def test_source_currency_cannot_be_bypassed(override: str | None) -> None:
    definition = SummaryDefinition.model_validate(
        {
            "dataset_id": "accounts",
            "group_by": ["label"] if override else [],
            "measures": [
                {
                    "op": "sum",
                    "name": "total",
                    "property": "net_balance",
                    "currency_property": override,
                }
            ],
        }
    )
    rows = [
        record("a", {"net_balance": 1, "currency": "USD", "label": "same"}),
        record("b", {"net_balance": 2, "currency": "EUR", "label": "same"}),
    ]
    with pytest.raises(SummaryError, match="currency"):
        calculate_summary(definition, rows, declared_currency())


@pytest.mark.parametrize("currency", [None, "", " ", False, 0])
def test_source_currency_requires_valid_values_despite_override(currency: PropertyValue) -> None:
    definition = SummaryDefinition.model_validate(
        {
            "dataset_id": "accounts",
            "group_by": ["currency", "label"],
            "measures": [
                {
                    "op": "sum",
                    "name": "total",
                    "property": "net_balance",
                    "currency_property": "label",
                }
            ],
        }
    )
    rows = [record("a", {"net_balance": 1, "currency": currency, "label": "USD"})]
    with pytest.raises(SummaryError, match="currency"):
        calculate_summary(definition, rows, declared_currency())


def test_custom_numeric_field_uses_declared_source_currency() -> None:
    definition = SummaryDefinition.model_validate(
        {
            "dataset_id": "accounts",
            "group_by": ["currency"],
            "measures": [{"op": "sum", "name": "total", "property": "net_balance"}],
        }
    )
    rows = [
        record("a", {"net_balance": 1, "currency": "USD"}),
        record("b", {"net_balance": 2, "currency": "EUR"}),
    ]
    result = calculate_summary(definition, rows, declared_currency())
    assert {g.keys[0].value: g.measures[0].value for g in result.groups} == {"USD": "1", "EUR": "2"}
