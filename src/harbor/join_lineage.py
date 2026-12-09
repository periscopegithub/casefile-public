import json
from hashlib import sha256
from uuid import uuid5

from harbor.dataset_contracts import PreviewResult
from harbor.ids import ONTOGRAPH_NAMESPACE
from harbor.join_contracts import JoinRun, ReferenceManifest, ReferenceRecord, ReferenceSnapshot
from harbor.ontology_contracts import SourceReference
from harbor.schemas import Contract, Evidence


class JoinLineage(Contract):
    reference: ReferenceManifest
    primary_key_field: str
    reference_source_id: str
    reference_row: int
    reference_fields: list[str]
    raw_source: SourceReference


def reference_evidence(row: ReferenceRecord, manifest: ReferenceManifest) -> Evidence:
    content = json.dumps(row.raw_values, ensure_ascii=False, sort_keys=True, allow_nan=False)
    identity = json.dumps(
        (
            manifest.dataset_id,
            manifest.revision_id,
            row.source_id,
            "join-reference",
        )
    )
    return Evidence(
        id=str(uuid5(ONTOGRAPH_NAMESPACE, identity)),
        title=f"Reference source row · {manifest.dataset_id} · {row.source_id}",
        kind="text",
        content=content,
        occurred_at="",
        sha256=sha256(content.encode()).hexdigest(),
        file_sha256=manifest.source_sha256,
        locator=row.locator,
    )


def join_sources(reference: ReferenceSnapshot | None, preview: PreviewResult) -> list[Evidence]:
    run = preview.pipeline_run.join if preview.pipeline_run else None
    if reference is None or run is None:
        return []
    changed = {change.source_id for change in preview.changes if change.status != "unchanged"}
    primary_rows = {record.row_number for record in preview.records if record.source_id in changed}
    source_ids = {
        match.reference_source_id for match in run.matches if match.primary_row in primary_rows
    }
    return [
        reference_evidence(row, reference.manifest)
        for row in reference.rows
        if row.source_id in source_ids
    ]


def joined_lineage(
    field: str, row_number: int, run: JoinRun, sources: list[Evidence]
) -> JoinLineage | None:
    fields = run.derived_fields.get(field, [])
    match = next((m for m in run.matches if m.primary_row == row_number), None)
    if not fields or match is None:
        return None
    identity = json.dumps(
        (
            run.reference.dataset_id,
            run.reference.revision_id,
            match.reference_source_id,
            "join-reference",
        )
    )
    source = next(e for e in sources if e.id == str(uuid5(ONTOGRAPH_NAMESPACE, identity)))
    return JoinLineage(
        reference=run.reference,
        primary_key_field=run.field,
        reference_source_id=match.reference_source_id,
        reference_row=match.reference_row,
        reference_fields=fields,
        raw_source=SourceReference(
            evidence_id=source.id,
            version=source.version,
            sha256=source.sha256,
            locator=source.locator,
            quote=source.content[:1500],
        ),
    )
