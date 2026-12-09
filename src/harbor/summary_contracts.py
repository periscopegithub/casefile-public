from typing import Annotated, Final, Literal, Self, TypeAlias, assert_never
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StrictStr, model_validator

from harbor.schemas import Contract

SUMMARY_ENGINE_VERSION: Final = "1"
MAX_SUMMARY_ROWS: Final = 1000
MAX_SUMMARY_GROUPS: Final = 1000
MAX_SUMMARY_BYTES: Final = 2 * 1024 * 1024
PropertyName: TypeAlias = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
Digest: TypeAlias = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class CountMeasure(Contract):
    op: Literal["count"]
    name: PropertyName


class SumMeasure(Contract):
    op: Literal["sum"]
    name: PropertyName
    property: PropertyName
    currency_property: PropertyName | None = None


SummaryMeasure: TypeAlias = Annotated[CountMeasure | SumMeasure, Field(discriminator="op")]


def currency_property(measure: SumMeasure) -> str | None:
    """Monetary property names require currency even without an explicit override."""
    if measure.currency_property is not None:
        return measure.currency_property
    name = measure.property.lower()
    return "currency" if name in {"balance", "amount"} or name.endswith("_minor") else None


class SummaryDefinition(Contract):
    dataset_id: str = Field(min_length=1, max_length=200, pattern=r"\S")
    group_by: tuple[PropertyName, ...] = Field(default=(), max_length=3)
    measures: tuple[SummaryMeasure, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_names_and_currency(self) -> Self:
        if len(set(self.group_by)) != len(self.group_by):
            message = "Grouping properties must be unique"
            raise ValueError(message)
        if len({measure.name for measure in self.measures}) != len(self.measures):
            message = "Measure names must be unique"
            raise ValueError(message)
        for measure in self.measures:
            match measure:
                case SumMeasure():
                    currency = currency_property(measure)
                    if currency is not None and currency not in self.group_by:
                        message = f"Sum of {measure.property} requires grouping by {currency}"
                        raise ValueError(message)
                case CountMeasure():
                    pass
                case unreachable:
                    assert_never(unreachable)
        return self


class CreateSummary(Contract):
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    request_id: UUID


class Summary(CreateSummary):
    id: str
    created_by: str
    created_at: str


class SaveSummaryVersion(SummaryDefinition):
    request_id: UUID


class SummaryVersion(SaveSummaryVersion):
    summary_id: str
    version: int = Field(ge=1, strict=True)
    engine_version: str = SUMMARY_ENGINE_VERSION
    created_by: str
    created_at: str


class SummaryGroupKey(Contract):
    property: str
    kind: Literal["missing", "null", "string", "boolean", "number"]
    value: StrictStr | StrictBool | None = None


class SummaryMeasureResult(Contract):
    name: str
    op: Literal["count", "sum"]
    value: StrictInt | StrictStr | None
    source_ids: tuple[str, ...]
    missing_count: int = Field(default=0, ge=0, strict=True)
    null_count: int = Field(default=0, ge=0, strict=True)


class SummaryGroup(Contract):
    keys: tuple[SummaryGroupKey, ...]
    input_rows: int = Field(ge=0, strict=True)
    source_ids: tuple[str, ...]
    measures: tuple[SummaryMeasureResult, ...]


class SummaryResult(Contract):
    engine_version: str = SUMMARY_ENGINE_VERSION
    input_rows: int = Field(ge=0, le=MAX_SUMMARY_ROWS, strict=True)
    groups: tuple[SummaryGroup, ...] = Field(max_length=MAX_SUMMARY_GROUPS)
    result_sha256: Digest
    lineage_sha256: Digest
