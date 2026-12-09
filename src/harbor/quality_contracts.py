from typing import Annotated, Literal, Self, TypeAlias
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

from harbor.schemas import Contract

QualitySeverity: TypeAlias = Literal["blocking", "warning"]
QualityStatus: TypeAlias = Literal["passed", "failed", "not_evaluable"]
QualityScalar: TypeAlias = StrictStr | StrictBool | StrictInt | StrictFloat | None
QualityName: TypeAlias = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
QualityNumber: TypeAlias = StrictInt | StrictFloat


class QualityContract(Contract):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class QualityCheckBase(QualityContract):
    id: QualityName
    name: QualityName
    severity: QualitySeverity


class RequiredCheck(QualityCheckBase):
    kind: Literal["required"] = "required"
    property_name: QualityName


class AllowedValuesCheck(QualityCheckBase):
    kind: Literal["allowed_values"] = "allowed_values"
    property_name: QualityName
    values: tuple[QualityScalar, ...] = Field(min_length=1, max_length=100)


class NumericRangeCheck(QualityCheckBase):
    kind: Literal["numeric_range"] = "numeric_range"
    property_name: QualityName
    minimum: QualityNumber | None = None
    maximum: QualityNumber | None = None

    @model_validator(mode="after")
    def ordered_bounds(self) -> Self:
        validate_bounds(self.minimum, self.maximum)
        return self


class RowCountCheck(QualityCheckBase):
    kind: Literal["row_count"] = "row_count"
    minimum: Annotated[int, Field(strict=True, ge=0)] | None = None
    maximum: Annotated[int, Field(strict=True, ge=0)] | None = None

    @model_validator(mode="after")
    def ordered_bounds(self) -> Self:
        validate_bounds(self.minimum, self.maximum)
        return self


def validate_bounds(minimum: QualityNumber | None, maximum: QualityNumber | None) -> None:
    if minimum is None and maximum is None:
        message = "At least one inclusive bound is required"
        raise ValueError(message)
    if minimum is not None and maximum is not None and minimum > maximum:
        message = "Minimum must not exceed maximum"
        raise ValueError(message)


class JoinMatchCheck(QualityCheckBase):
    kind: Literal["join_match"] = "join_match"
    minimum_percent: Annotated[QualityNumber, Field(ge=0, le=100)]


QualityCheck: TypeAlias = Annotated[
    RequiredCheck | AllowedValuesCheck | NumericRangeCheck | RowCountCheck | JoinMatchCheck,
    Field(discriminator="kind"),
]


class SaveQualityPolicy(QualityContract):
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    checks: tuple[QualityCheck, ...] = Field(min_length=1, max_length=20)
    request_id: UUID

    @model_validator(mode="after")
    def unique_check_ids(self) -> Self:
        if len({check.id for check in self.checks}) != len(self.checks):
            message = "Quality check IDs must be unique within a policy"
            raise ValueError(message)
        return self


class QualityPolicyVersion(SaveQualityPolicy):
    dataset_id: str
    version: int = Field(strict=True, ge=1)
    created_by: str
    created_at: str


class ActivateQualityPolicy(QualityContract):
    request_id: UUID
    expected_version: int = Field(strict=True, ge=1)
    expected_active_version: Annotated[int, Field(strict=True, ge=1)] | None
    acknowledged: Literal[True]


class ActiveQualityPolicy(QualityContract):
    active_version: int | None


class QualityPolicyActivation(ActivateQualityPolicy):
    dataset_id: str
    version: int = Field(strict=True, ge=1)
    activated_by: str
    activated_at: str
    applied_version: int = Field(strict=True, ge=1)


class QualityAffectedRow(QualityContract):
    row_number: int
    locator: str
    source_id: str | None
    value: JsonValue = None
    present: bool | None = None


class QualityCheckResult(QualityContract):
    check_id: str
    name: str
    severity: QualitySeverity
    status: QualityStatus
    message: str
    expected: JsonValue
    observed: JsonValue
    affected_rows: tuple[QualityAffectedRow, ...] = ()


class QualityReport(QualityContract):
    policy_version: int = Field(ge=1)
    evaluator_version: str
    results: tuple[QualityCheckResult, ...]
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
