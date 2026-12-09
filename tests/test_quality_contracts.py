from uuid import uuid4

import pytest
from pydantic import JsonValue, ValidationError


def test_policy_bounds_and_immutable_typed_checks() -> None:
    from harbor.quality_contracts import AllowedValuesCheck, SaveQualityPolicy

    check = {
        "kind": "allowed_values",
        "id": "types",
        "name": "Types",
        "severity": "blocking",
        "property_name": "value",
        "values": [True, 1, "1"],
    }
    value = SaveQualityPolicy.model_validate(
        {"name": "Policy", "checks": [check], "request_id": str(uuid4())}
    )
    assert isinstance(value.checks[0], AllowedValuesCheck)
    assert tuple(type(v) for v in value.checks[0].values) == (bool, int, str)
    assert isinstance(value.checks, tuple)
    assert isinstance(value.checks[0].values, tuple)
    with pytest.raises(ValidationError):
        value.name = "Changed"
    for checks in ([], [check, check], [dict(check, id=str(n)) for n in range(21)]):
        with pytest.raises(ValidationError):
            SaveQualityPolicy.model_validate(
                {"name": "Policy", "checks": checks, "request_id": str(uuid4())}
            )


@pytest.mark.parametrize(
    "check",
    [
        {"kind": "numeric_range", "property_name": "x"},
        {"kind": "numeric_range", "property_name": "x", "minimum": 2, "maximum": 1},
        {"kind": "numeric_range", "property_name": "x", "minimum": True},
        {"kind": "numeric_range", "property_name": "x", "maximum": float("inf")},
        {"kind": "row_count", "minimum": -1},
        {"kind": "row_count", "minimum": 1.5},
        {"kind": "join_match", "minimum_percent": 101},
        {"kind": "allowed_values", "property_name": "x", "values": [{}]},
    ],
)
def test_invalid_check_rejected(check: dict[str, JsonValue]) -> None:
    from harbor.quality_contracts import SaveQualityPolicy

    with pytest.raises(ValidationError):
        SaveQualityPolicy.model_validate(
            {
                "name": "Policy",
                "request_id": str(uuid4()),
                "checks": [dict(check, id="c", name="Check", severity="warning")],
            }
        )
