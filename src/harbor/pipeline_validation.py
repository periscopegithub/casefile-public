import json
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from harbor.dataset_contracts import MappingRecipe, ParsedUpload, SourceRow
from harbor.dataset_parser import MAX_BYTES, MAX_FIELDS, MAX_ROWS, DatasetError, parse_json
from harbor.join_contracts import JoinStep
from harbor.pipeline_contracts import DerivedField, PipelineVersion, step_inputs, step_outputs

ENGINE_VERSION: Final = "1"


@dataclass(frozen=True, slots=True)
class PreparedPipeline:
    parsed: ParsedUpload
    pipeline: PipelineVersion
    fields: list[str]
    derivations: list[DerivedField]
    consumed_fields: frozenset[str]


def canonical_output(parsed: ParsedUpload | SourceRow) -> bytes:
    try:
        content = json.dumps(
            parsed.model_dump(mode="python"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        encoded = content.encode("utf-8")
    except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
        raise DatasetError("Pipeline output must contain finite JSON and valid Unicode") from exc
    if len(encoded) > MAX_BYTES:
        raise DatasetError("Pipeline output exceeds 2 MiB")
    _ = parse_json(content)
    return encoded


def prepare_pipeline(
    parsed: ParsedUpload,
    mapping: MappingRecipe,
    pipeline: PipelineVersion,
) -> PreparedPipeline:
    try:
        raw = ParsedUpload.model_validate(parsed.model_dump(mode="python"), strict=True)
        recipe = MappingRecipe.model_validate(
            mapping.model_dump(mode="python", include=set(MappingRecipe.model_fields)), strict=True
        )
        plan = PipelineVersion.model_validate(pipeline.model_dump(mode="python"), strict=True)
    except (ValidationError, ValueError, TypeError, RecursionError) as exc:
        raise DatasetError("Invalid pipeline, mapping or upload contract") from exc
    if plan.engine_version not in {ENGINE_VERSION, "2"}:
        raise DatasetError("Unsupported pipeline engine version")
    if plan.engine_version == "1" and any(isinstance(s, JoinStep) for s in plan.steps):
        raise DatasetError("Join steps require pipeline engine version 2")
    if not 1 <= len(raw.rows) <= MAX_ROWS:
        raise DatasetError("Upload requires 1–1,000 records")
    if (
        not 1 <= len(raw.fields) <= MAX_FIELDS
        or len(raw.fields) != len(set(raw.fields))
        or any(not field.strip() or len(field) > 200 for field in raw.fields)
    ):
        raise DatasetError("Upload requires 1–100 unique nonblank fields up to 200 characters")
    if any(set(row.values) - set(raw.fields) for row in raw.rows):
        raise DatasetError("Upload row contains undeclared fields")
    if len({row.number for row in raw.rows}) != len(raw.rows) or any(
        row.number < 1 or not row.locator.strip() for row in raw.rows
    ):
        raise DatasetError("Upload requires unique positive row numbers and nonblank locators")
    _ = canonical_output(raw)
    identities = {recipe.source_id_field}
    identities.update(endpoint.field for endpoint in (recipe.source, recipe.target) if endpoint)
    if not identities <= set(raw.fields):
        raise DatasetError("Identifiers must reference raw upload fields")
    seen: set[str] = set()
    for row in raw.rows:
        for field in identities:
            value = row.values.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > 500:
                raise DatasetError(
                    f"Row {row.number}: {field} requires a nonblank string ID (maximum 500 chars)"
                )
            if field == recipe.source_id_field:
                if value in seen:
                    raise DatasetError("Duplicate source identifier")
                seen.add(value)
    fields = list(raw.fields)
    consumed: set[str] = set()
    lineage: dict[str, DerivedField] = {}
    for index, step in enumerate(plan.steps):
        if isinstance(step, JoinStep):
            if step.field not in raw.fields:
                raise DatasetError("Join keys must reference raw upload fields")
            for row in raw.rows:
                value = row.values.get(step.field)
                if value is not None and not isinstance(value, str):
                    raise DatasetError(f"Row {row.number}: join key requires a string or null")
        inputs = step_inputs(step)
        if set(inputs) - set(fields):
            raise DatasetError(f"Step {index}: input fields are absent or forward references")
        consumed.update(inputs)
        outputs = step_outputs(step)
        if not outputs:
            continue
        if set(outputs).intersection(fields):
            raise DatasetError(f"Step {index}: output would overwrite an existing field")
        fields.extend(outputs)
        if len(fields) > MAX_FIELDS:
            raise DatasetError("Pipeline exceeds 100 working fields")
        raw_inputs: list[str] = []
        indices = {index}
        for field in inputs:
            upstream = lineage.get(field)
            if upstream is None:
                raw_inputs.append(field)
            else:
                raw_inputs.extend(upstream.input_fields)
                indices.update(upstream.step_indices)
        for output in outputs:
            lineage[output] = DerivedField(
                field=output,
                input_fields=list(dict.fromkeys(raw_inputs)),
                step_indices=sorted(indices),
            )
    return PreparedPipeline(raw, plan, fields, list(lineage.values()), frozenset(consumed))
