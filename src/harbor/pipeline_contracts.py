from math import isfinite
from typing import Annotated, Literal, Self, TypeAlias, assert_never
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from harbor.join_contracts import JoinRun, JoinStep
from harbor.schemas import Contract

FieldName: TypeAlias = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]


class PipelineRef(Contract):
    pipeline_id: str
    version: int = Field(ge=1, strict=True)


class CreatePipeline(Contract):
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    request_id: UUID


class Pipeline(CreatePipeline):
    id: str
    created_by: str
    created_at: str


class TrimStep(Contract):
    op: Literal["trim"]
    field: FieldName
    output: FieldName


class UppercaseStep(Contract):
    op: Literal["uppercase"]
    field: FieldName
    output: FieldName


class LowercaseStep(Contract):
    op: Literal["lowercase"]
    field: FieldName
    output: FieldName


class LookupStep(Contract):
    op: Literal["lookup"]
    field: FieldName
    output: FieldName
    values: dict[str, str]


class ConcatStep(Contract):
    op: Literal["concat"]
    fields: list[FieldName] = Field(min_length=1, max_length=100)
    separator: str
    output: FieldName


class FilterStep(Contract):
    op: Literal["filter"]
    field: FieldName
    mode: Literal["keep", "exclude"]
    predicate: Literal["equals", "in", "missing", "null"]
    value: JsonValue = None
    values: list[JsonValue] = Field(default_factory=list)

    @model_validator(mode="after")
    def scalar_operands(self) -> Self:
        for operand in [self.value, *self.values]:
            if isinstance(operand, (dict, list)):
                message = "Filter operands must be JSON scalars"
                raise ValueError(message)
            if isinstance(operand, float) and not isfinite(operand):
                message = "Filter operands must be finite"
                raise ValueError(message)
        return self


PipelineStep: TypeAlias = Annotated[
    TrimStep | UppercaseStep | LowercaseStep | LookupStep | ConcatStep | FilterStep | JoinStep,
    Field(discriminator="op"),
]


def step_inputs(step: PipelineStep) -> list[str]:
    match step:
        case ConcatStep():
            return step.fields
        case (
            TrimStep()
            | UppercaseStep()
            | LowercaseStep()
            | LookupStep()
            | FilterStep()
            | JoinStep()
        ):
            return [step.field]
        case _:
            assert_never(step)


def step_output(step: PipelineStep) -> str | None:
    match step:
        case FilterStep() | JoinStep():
            return None
        case TrimStep() | UppercaseStep() | LowercaseStep() | LookupStep() | ConcatStep():
            return step.output
        case _:
            assert_never(step)


class SavePipelineVersion(Contract):
    steps: list[PipelineStep] = Field(max_length=20)
    request_id: UUID

    @model_validator(mode="after")
    def ordered_outputs(self) -> Self:
        if sum(isinstance(step, JoinStep) for step in self.steps) > 1:
            message = "Only one join is permitted per pipeline"
            raise ValueError(message)
        outputs = [output for step in self.steps for output in step_outputs(step)]
        if len(outputs) != len(set(outputs)):
            message = "Pipeline output fields must be unique"
            raise ValueError(message)
        pending = set(outputs)
        for step in self.steps:
            if pending.intersection(step_inputs(step)):
                message = "Pipeline steps cannot reference their own or later outputs"
                raise ValueError(message)
            pending.difference_update(step_outputs(step))
        return self


class PipelineVersion(SavePipelineVersion):
    pipeline_id: str
    version: int = Field(ge=1, strict=True)
    engine_version: str = "1"
    created_by: str
    created_at: str


class DerivedField(Contract):
    field: str
    input_fields: list[str]
    step_indices: list[int]


class StepStatistic(Contract):
    index: int
    op: str
    input_rows: int
    output_rows: int
    changed_rows: int
    excluded_rows: list[int]


class PipelineRun(Contract):
    engine_version: str
    output_sha256: str
    input_rows: int
    output_rows: int
    fields: list[str]
    steps: list[StepStatistic]
    derivations: list[DerivedField]
    excluded_rows: list[int]
    join: JoinRun | None = None


def step_outputs(step: PipelineStep) -> list[str]:
    match step:
        case JoinStep():
            return list(step.outputs.values())
        case _:
            output = step_output(step)
            return [output] if output is not None else []
