from dataclasses import dataclass
from hashlib import sha256
from typing import assert_never

from harbor.dataset_contracts import MappingRecipe, ParsedUpload, SourceRow
from harbor.dataset_parser import MAX_BYTES, DatasetError
from harbor.join_contracts import JoinRun, JoinStep, ReferenceSnapshot
from harbor.join_engine import join_rows
from harbor.pipeline_contracts import (
    ConcatStep,
    FilterStep,
    LookupStep,
    LowercaseStep,
    PipelineRun,
    PipelineVersion,
    StepStatistic,
    TrimStep,
    UppercaseStep,
    step_inputs,
    step_outputs,
)
from harbor.pipeline_operations import derive_row, keep_row
from harbor.pipeline_validation import canonical_output, prepare_pipeline


@dataclass(frozen=True, slots=True)
class TransformedUpload:
    parsed: ParsedUpload
    run: PipelineRun
    consumed_fields: frozenset[str]


def transform_upload(
    parsed: ParsedUpload,
    mapping: MappingRecipe,
    pipeline: PipelineVersion,
    *,
    reference: ReferenceSnapshot | None = None,
) -> TransformedUpload:
    prepared = prepare_pipeline(parsed, mapping, pipeline)
    rows = prepared.parsed.rows
    working_fields = list(prepared.parsed.fields)
    statistics: list[StepStatistic] = []
    excluded: set[int] = set()
    joined: JoinRun | None = None
    reference_fields: dict[str, list[str]] = {}
    for index, step in enumerate(prepared.pipeline.steps):
        input_rows = len(rows)
        removed: list[int] = []
        match step:
            case JoinStep():
                if reference is None:
                    raise DatasetError("An approved reference dataset is required")
                result = join_rows(rows, step, reference)
                joined = result.run.model_copy(update={"step_index": index})
                reference_fields.update({output: [field] for field, output in step.outputs.items()})
                rows = result.rows
                working_fields.extend(step.outputs.values())
                removed = joined.unmatched_rows if step.mode == "inner" else []
                excluded.update(removed)
                changed = sum(
                    any(output in row.values for output in step.outputs.values()) for row in rows
                ) + len(removed)
                _ = canonical_output(ParsedUpload(fields=working_fields, rows=rows))
            case FilterStep():
                kept = [row for row in rows if keep_row(row, step)]
                kept_numbers = {row.number for row in kept}
                removed = [row.number for row in rows if row.number not in kept_numbers]
                changed = len(removed)
                rows = kept
                excluded.update(removed)
            case TrimStep() | UppercaseStep() | LowercaseStep() | LookupStep() | ConcatStep():
                dependencies = list(
                    dict.fromkeys(
                        field
                        for source in step_inputs(step)
                        for field in reference_fields.get(source, [])
                    )
                )
                if dependencies:
                    reference_fields.update({output: dependencies for output in step_outputs(step)})
                working_fields.append(step.output)
                output_size = len(canonical_output(ParsedUpload(fields=working_fields, rows=[])))
                derived: list[SourceRow] = []
                for row in rows:
                    result = derive_row(row, step)
                    output_size += len(canonical_output(result)) + bool(derived)
                    if output_size > MAX_BYTES:
                        raise DatasetError("Pipeline output exceeds 2 MiB")
                    derived.append(result)
                changed = sum(step.output in row.values for row in derived)
                rows = derived
            case _:
                assert_never(step)
        statistics.append(
            StepStatistic(
                index=index,
                op=step.op,
                input_rows=input_rows,
                output_rows=len(rows),
                changed_rows=changed,
                excluded_rows=removed,
            )
        )
    transformed = ParsedUpload(fields=prepared.fields, rows=rows)
    digest = sha256(canonical_output(transformed)).hexdigest()
    run = PipelineRun(
        engine_version=prepared.pipeline.engine_version,
        output_sha256=digest,
        input_rows=len(prepared.parsed.rows),
        output_rows=len(rows),
        fields=prepared.fields,
        steps=statistics,
        derivations=prepared.derivations,
        excluded_rows=[row.number for row in prepared.parsed.rows if row.number in excluded],
        join=joined.model_copy(update={"derived_fields": reference_fields}) if joined else None,
    )
    return TransformedUpload(transformed, run, prepared.consumed_fields)
