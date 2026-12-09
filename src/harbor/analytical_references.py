import re
from collections.abc import Mapping
from hashlib import sha256
from typing import Final

from fastapi import HTTPException
from pydantic import JsonValue

from harbor.analytical_contracts import (
    AnalyticalReference,
    AnalyticalToolCall,
    AnalyticalToolResult,
    EvidenceReference,
    SourceReference,
)
from harbor.dashboard_contracts import SummaryTablePanel
from harbor.dashboard_resolution import published_reference
from harbor.dataset_contracts import Dataset, DatasetRevision, DatasetUpload, MappedRecord
from harbor.dataset_parser import parse_upload
from harbor.dataset_records import IngestionSession
from harbor.dataset_rows import DatasetRevisionRow, DatasetRow, DatasetUploadRow
from harbor.ontology_contracts import ObjectType
from harbor.ontology_contracts import SourceReference as ObjectSource
from harbor.ontology_rows import ObjectTypeRow
from harbor.schemas import Evidence
from harbor.summary_contracts import SummaryVersion
from harbor.summary_engine import calculate_summary
from harbor.summary_review import publication_sha256
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import SummaryRun, canonical_sha256
from harbor.summary_snapshot_contracts import UploadCitation
from harbor.summary_sources import row_quotes
from harbor.summary_store import run_contract

UNAVAILABLE: Final = "Reference is unavailable"
MAX_OUTPUT_BYTES: Final = 24_000
PAGE_SIZE: Final = 10


class Window(list[AnalyticalToolResult]):
    """A page the database already cut at the call's offset, with the full match count."""

    def __init__(self, items: list[AnalyticalToolResult], total: int) -> None:
        super().__init__(items)
        self.total = total


def page(
    items: list[AnalyticalToolResult],
    call: AnalyticalToolCall,
    context: JsonValue = None,
) -> AnalyticalToolResult:
    if isinstance(items, Window):
        result = bounded(items[:PAGE_SIZE], items.total, call, context)
        data = result.data
        inner = data.get("context") if isinstance(data, dict) else None
        if isinstance(data, dict) and isinstance(inner, dict) and "truncated" in inner:
            truncated = data.get("next_offset") is not None
            return result.model_copy(
                update={"data": {**data, "context": {**inner, "truncated": truncated}}}
            )
        return result
    if len(items) > 2000:
        return AnalyticalToolResult(
            data={
                "error": "pagination_limit",
                "total": len(items),
                "offset": call.offset,
                "next_offset": None,
                "message": "Complete pagination may exceed the tool offset limit of 2,000.",
            }
        )
    return bounded(items[call.offset : call.offset + PAGE_SIZE], len(items), call, context)


def bounded(
    window: list[AnalyticalToolResult],
    total: int,
    call: AnalyticalToolCall,
    context: JsonValue,
) -> AnalyticalToolResult:
    rows: list[JsonValue] = []
    references: dict[str, AnalyticalReference] = {}
    result = AnalyticalToolResult(
        data={
            "items": [],
            "total": total,
            "offset": call.offset,
            "next_offset": None,
            "context": context,
        }
    )
    for item in window:
        candidate_refs = {**references, **{r.id: r for r in item.references}}
        end = call.offset + len(rows) + 1
        candidate = AnalyticalToolResult(
            data={
                "items": [*rows, item.data],
                "total": total,
                "offset": call.offset,
                "next_offset": end if end < total else None,
                "context": context,
            },
            references=tuple(candidate_refs.values()),
            lineage=tuple(dict.fromkeys([*result.lineage, *item.lineage])),
        )
        if len(candidate.model_dump_json().encode("utf-8")) > MAX_OUTPUT_BYTES:
            if not rows:
                return AnalyticalToolResult(
                    data={
                        "error": "item_exceeds_output_limit",
                        "total": total,
                        "offset": call.offset,
                        "next_offset": None,
                        "message": "Item exceeds 24,000 UTF-8 bytes; no partial item returned.",
                    }
                )
            break
        rows.append(item.data)
        references, result = candidate_refs, candidate
    return result


async def object_type(scope: IngestionSession, type_id: str, version: int) -> ObjectType | None:
    row = await scope.session.get(ObjectTypeRow, (type_id, version))
    return None if row is None else ObjectType.model_validate(row.payload)


def unavailable() -> HTTPException:
    return HTTPException(404, UNAVAILABLE)


def identify(reference: AnalyticalReference) -> AnalyticalReference:
    digest = canonical_sha256({"reference": reference.model_dump(mode="json", exclude={"id"})})
    return reference.model_copy(update={"id": f"{reference.kind}:{digest}"})


def original_bytes(scope: IngestionSession, digest: str) -> bytes:
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise unavailable()
    payload = (scope.settings.data_dir / "evidence" / digest).read_bytes()
    if sha256(payload).hexdigest() != digest:
        raise unavailable()
    return payload


def evidence_reference(scope: IngestionSession, source: ObjectSource) -> AnalyticalReference:
    item = next((e for e in scope.workspace.evidence if e.id == source.evidence_id), None)
    if item is None or (
        source.version != item.version
        or source.sha256 != item.sha256
        or source.locator != item.locator
        or source.quote not in item.content
    ):
        raise unavailable()
    verify_evidence(scope, item)
    return identify(
        EvidenceReference(
            id="",
            evidence_id=item.id,
            quote=source.quote,
            locator=source.locator,
        )
    )


def verify_evidence(scope: IngestionSession, item: Evidence) -> None:
    if sha256(item.content.encode("utf-8")).hexdigest() != item.sha256:
        raise unavailable()
    original_bytes(scope, item.file_sha256)


async def published(
    scope: IngestionSession,
    call: AnalyticalToolCall,
) -> tuple[SummaryRun, SummaryVersion]:
    panel = SummaryTablePanel(
        id="00000000-0000-0000-0000-000000000000",
        title="Analytical reference",
        kind="summary_table",
        summary_id=call.summary_id,
        run_id=call.run_id,
    )
    resolved = await published_reference(scope, panel)
    if resolved is None:
        raise unavailable()
    run, definition = resolved
    row = await scope.session.get(SummaryRunRow, run.publication_id)
    if row is None:
        raise unavailable()
    original = await run_contract(scope, row)
    manifest = run.input_manifest
    quality = run.input_quality_report
    if (
        original.status != "published"
        or original.publication_id != original.id
        or original.applied_version != run.applied_version
        or publication_sha256(original) != publication_sha256(run)
        or manifest is None
        or run.result is None
        or (manifest.dataset_id, manifest.revision_id) != (run.dataset_id, run.input_revision_id)
        or canonical_sha256(manifest.model_dump(mode="json")) != run.manifest_sha256
        or manifest.quality_report_digest != (quality.digest if quality else None)
        or manifest.acknowledged_warning_ids != run.input_acknowledged_warning_ids
        or (
            quality is not None
            and quality.digest
            != canonical_sha256(
                quality.model_dump(mode="json", exclude={"digest"}),
            )
        )
        or canonical_sha256([r.model_dump(mode="json") for r in run.source_rows])
        != run.source_lineage_sha256
    ):
        raise unavailable()
    dataset_row = await scope.session.get(DatasetRow, run.dataset_id)
    if dataset_row is None:
        raise unavailable()
    dataset = Dataset.model_validate_json(dataset_row.payload_json)
    declared = await object_type(scope, dataset.type_id, dataset.type_version)
    if declared is None or dataset.id != run.dataset_id:
        raise unavailable()
    records = [
        MappedRecord(
            source_id=row.source_id,
            name=row.record_id,
            properties=row.values,
            row_number=row.row_number,
            locator=row.locator,
        )
        for row in run.source_rows
    ]
    if len({r.source_id for r in records}) != len(records) or (
        calculate_summary(definition, records, declared.properties) != run.result
    ):
        raise unavailable()
    return run, definition


async def source_reference(
    scope: IngestionSession,
    citation: UploadCitation,
    expected_values: Mapping[str, JsonValue] | None,
) -> AnalyticalReference:
    revision_row = await scope.session.get(DatasetRevisionRow, citation.revision_id)
    upload_row = await scope.session.get(DatasetUploadRow, citation.upload_id)
    if (
        revision_row is None
        or upload_row is None
        or (
            revision_row.dataset_id != citation.dataset_id
            or upload_row.dataset_id != citation.dataset_id
        )
    ):
        raise unavailable()
    revision = DatasetRevision.model_validate_json(revision_row.payload_json)
    upload = DatasetUpload.model_validate_json(upload_row.payload_json)
    if (
        (revision.dataset_id, revision.id, revision.upload_id)
        != (citation.dataset_id, citation.revision_id, citation.upload_id)
        or (upload.dataset_id, upload.id) != (citation.dataset_id, citation.upload_id)
        or revision.status != "approved"
        or revision.source_sha256 != citation.source_sha256
        or upload.source_sha256 != citation.source_sha256
    ):
        raise unavailable()
    raw = original_bytes(scope, citation.source_sha256)
    parsed = parse_upload(raw, upload.format)
    row = next((r for r in parsed.rows if r.number == citation.row_number), None)
    quote = row_quotes(raw, upload.format).get(citation.row_number)
    if (
        row is None
        or row.locator != citation.locator
        or quote != citation.quote
        or row.values != expected_values
    ):
        raise unavailable()
    return identify(SourceReference(id="", **citation.model_dump()))
