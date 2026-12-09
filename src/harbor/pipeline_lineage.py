import json
from hashlib import sha256
from typing import Literal
from uuid import uuid5

from harbor.dataset_contracts import DatasetRevision, PreviewResult, SourceRow
from harbor.ids import ONTOGRAPH_NAMESPACE
from harbor.join_lineage import JoinLineage, joined_lineage
from harbor.ontology_contracts import SourceReference
from harbor.pipeline_contracts import PipelineRef
from harbor.schemas import Contract, Evidence


class TransformationLineage(Contract):
    label: Literal["transformation-derived"] = "transformation-derived"
    output_field: str
    input_fields: list[str]
    step_indices: list[int]
    source_row: int
    raw_source: SourceReference
    pipeline: PipelineRef
    engine_version: str
    output_sha256: str
    join: JoinLineage | None = None


def transformed_evidence_id(raw_id: str) -> str:
    return str(uuid5(ONTOGRAPH_NAMESPACE, json.dumps((raw_id, "transformation-derived"))))


def transformed_evidence(raw: Evidence, row: SourceRow, revision: DatasetRevision) -> Evidence:
    content = json.dumps(row.values, ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = sha256(content.encode()).hexdigest()
    return Evidence(
        id=transformed_evidence_id(raw.id),
        title=f"Transformation-derived · {raw.title} · original row {raw.id}",
        kind="text",
        content=content,
        occurred_at=raw.occurred_at,
        entity_ids=raw.entity_ids,
        sha256=digest,
        file_sha256=digest,
        locator=f"pipeline revision {revision.id}, generated row {row.number}",
    )


def transformation_lineage(
    field: str,
    raw: SourceReference,
    row_number: int,
    revision: DatasetRevision,
    preview: PreviewResult,
    *,
    reference_sources: list[Evidence] | None = None,
) -> TransformationLineage | None:
    run = preview.pipeline_run
    if run is None or revision.pipeline is None:
        return None
    derived = next((d for d in run.derivations if d.field == field), None)
    if derived is None:
        return None
    return TransformationLineage(
        output_field=field,
        input_fields=derived.input_fields,
        step_indices=derived.step_indices,
        source_row=row_number,
        raw_source=raw,
        pipeline=revision.pipeline,
        engine_version=run.engine_version,
        output_sha256=run.output_sha256,
        join=joined_lineage(field, row_number, run.join, reference_sources or [])
        if run.join
        else None,
    )
