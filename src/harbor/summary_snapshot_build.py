import json
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Final

from harbor.dataset_apply import stable_id
from harbor.dataset_contracts import (
    Dataset,
    DatasetRevision,
    DatasetUpload,
    MappedRecord,
    MappingVersion,
    PreviewResult,
)
from harbor.dataset_parser import DatasetError, parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.join_contracts import ReferenceSnapshot
from harbor.ontology_contracts import PropertyDefinition
from harbor.pipeline_contracts import PipelineVersion
from harbor.quality_guard import quality_blocked
from harbor.summary_run_contracts import canonical_sha256
from harbor.summary_snapshot_contracts import SummaryInputManifest, SummarySourceRow, UploadCitation
from harbor.summary_sources import row_quotes

MAX_SOURCE_LINEAGE_BYTES: Final = 2 * 1024 * 1024


def bounded_source_lineage(rows: list[SummarySourceRow]) -> None:
    size = 2
    for index, row in enumerate(rows):
        size += len(
            json.dumps(
                row.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ) + (1 if index else 0)
        if size > MAX_SOURCE_LINEAGE_BYTES:
            raise DatasetError("Summary source lineage exceeds the 2 MiB limit")


@dataclass(frozen=True, slots=True)
class SummaryInput:
    dataset: Dataset
    revision: DatasetRevision
    records: list[MappedRecord]
    properties: list[PropertyDefinition]
    manifest: SummaryInputManifest
    lineage: list[SummarySourceRow]


@dataclass(frozen=True, slots=True)
class SummaryReferenceInput:
    snapshot: ReferenceSnapshot
    upload: DatasetUpload
    raw: bytes
    mapping: MappingVersion
    pipeline: PipelineVersion | None


@dataclass(frozen=True, slots=True)
class SummarySnapshotInput:
    context: PreviewContext
    revision: DatasetRevision
    stored: PreviewResult
    raw: bytes
    reference: SummaryReferenceInput | None = None


def build_summary_input(source: SummarySnapshotInput) -> SummaryInput:
    context, revision, stored = source.context, source.revision, source.stored
    dataset, upload = context.dataset, context.upload
    if (
        dataset.kind != "object"
        or revision.status != "approved"
        or revision.dataset_id != dataset.id
        or (upload.dataset_id, upload.id) != (dataset.id, revision.upload_id)
        or (context.mapping.dataset_id, context.mapping.version)
        != (dataset.id, revision.mapping_version)
        or revision.source_sha256 != upload.source_sha256
        or sha256(source.raw).hexdigest() != revision.source_sha256
    ):
        raise DatasetError("Summary input scope or upload binding mismatch")
    parsed = parse_upload(source.raw, upload.format)
    if (
        stored.errors
        or preview_digest(context, stored, revision.expected_version) != revision.preview_digest
    ):
        raise DatasetError("Summary input preview integrity mismatch")
    replay = build_preview(replace(context, identities=[]), parsed)
    if (
        replay.errors
        or replay.records != stored.records
        or replay.transformed != stored.transformed
        or replay.pipeline_run != stored.pipeline_run
        or replay.quality_report != stored.quality_report
        or replay.quality_report != revision.quality_report
        or quality_blocked(replay.quality_report)
        or replay.pipeline_run != revision.pipeline_run
        or (context.pipeline.engine_version if context.pipeline else None)
        != revision.engine_version
        or (replay.pipeline_run.output_sha256 if replay.pipeline_run else None)
        != revision.output_sha256
        or (context.reference.manifest if context.reference else None)
        != revision.reference_manifest
    ):
        raise DatasetError("Summary input replay integrity mismatch")
    warnings = {
        result.check_id
        for result in (revision.quality_report.results if revision.quality_report else [])
        if result.severity == "warning" and result.status != "passed"
    }
    if set(revision.acknowledged_warning_ids) != warnings or len(
        revision.acknowledged_warning_ids
    ) != len(warnings):
        raise DatasetError("Summary input quality warnings lack exact acknowledgement")
    definitions = next(
        (
            item
            for item in context.ontology.object_types
            if (item.id, item.version) == (dataset.type_id, dataset.type_version)
        ),
        None,
    )
    if definitions is None:
        raise DatasetError("Summary input type is unavailable")
    raw_rows = {item.number: item for item in parsed.rows}
    quotes = row_quotes(source.raw, upload.format)
    reference_citations: dict[str, UploadCitation] = {}
    reference_values = {}
    reference_fields: dict[str, str] = {}
    reference_pipeline = None
    if (source.reference.snapshot if source.reference else None) != context.reference:
        raise DatasetError("Summary reference snapshot binding mismatch")
    if source.reference is not None:
        ref = source.reference
        manifest = ref.snapshot.manifest
        if (
            (ref.upload.dataset_id, ref.upload.source_sha256)
            != (manifest.dataset_id, manifest.source_sha256)
            or (ref.mapping.dataset_id, ref.mapping.version)
            != (manifest.dataset_id, manifest.mapping_version)
            or sha256(ref.raw).hexdigest() != manifest.source_sha256
            or (ref.pipeline.pipeline_id if ref.pipeline else None) != manifest.pipeline_id
            or (ref.pipeline.version if ref.pipeline else None) != manifest.pipeline_version
        ):
            raise DatasetError("Summary reference upload or recipe binding mismatch")
        ref_parsed = parse_upload(ref.raw, ref.upload.format)
        ref_rows = {row.number: row for row in ref_parsed.rows}
        ref_quotes = row_quotes(ref.raw, ref.upload.format)
        reference_fields = {value: key for key, value in ref.mapping.properties.items()}
        if ref.mapping.display_name_field:
            reference_fields["$display_name"] = ref.mapping.display_name_field
        reference_pipeline = ref.pipeline
        for item in ref.snapshot.rows:
            raw_row = ref_rows.get(item.row_number)
            if (
                raw_row is None
                or raw_row.locator != item.locator
                or raw_row.values != item.raw_values
            ):
                raise DatasetError("Summary reference row provenance mismatch")
            reference_citations[item.source_id] = UploadCitation(
                dataset_id=manifest.dataset_id,
                revision_id=manifest.revision_id,
                upload_id=ref.upload.id,
                source_sha256=manifest.source_sha256,
                row_number=item.row_number,
                locator=item.locator,
                quote=ref_quotes[item.row_number],
            )
            reference_values[item.source_id] = item.raw_values
    join = replay.pipeline_run.join if replay.pipeline_run else None
    matches = {item.primary_row: item.reference_source_id for item in join.matches} if join else {}
    if any(value not in reference_citations for value in matches.values()):
        raise DatasetError("Summary reference contribution is missing")
    property_fields = {value: key for key, value in context.mapping.properties.items()}
    if context.mapping.display_name_field:
        property_fields["$display_name"] = context.mapping.display_name_field
    lineage: list[SummarySourceRow] = []
    for item in replay.records:
        raw_row = raw_rows.get(item.row_number)
        if raw_row is None or raw_row.locator != item.locator:
            raise DatasetError("Summary input row locator mismatch")
        lineage.append(
            SummarySourceRow(
                source_id=item.source_id,
                record_id=stable_id(dataset.id, item.source_id),
                row_number=item.row_number,
                locator=item.locator,
                values=item.properties,
                raw_values=raw_row.values,
                source=UploadCitation(
                    dataset_id=dataset.id,
                    revision_id=revision.id,
                    upload_id=upload.id,
                    source_sha256=revision.source_sha256,
                    row_number=item.row_number,
                    locator=item.locator,
                    quote=quotes[item.row_number],
                ),
                property_fields=property_fields,
                pipeline=context.pipeline,
                reference_source=reference_citations.get(matches.get(item.row_number, "")),
                reference_values=reference_values.get(matches.get(item.row_number, "")),
                reference_property_fields=reference_fields,
                reference_pipeline=reference_pipeline,
            )
        )
    bounded_source_lineage(lineage)
    snapshot_sha = canonical_sha256(
        {
            "records": [item.model_dump(mode="json") for item in replay.records],
            "properties": [item.model_dump(mode="json") for item in definitions.properties],
            "lineage": [item.model_dump(mode="json") for item in lineage],
            "acknowledged_warning_ids": list(revision.acknowledged_warning_ids),
        }
    )
    manifest = SummaryInputManifest(
        dataset_id=dataset.id,
        revision_id=revision.id,
        source_sha256=revision.source_sha256,
        mapping_version=revision.mapping_version,
        pipeline=revision.pipeline,
        engine_version=revision.engine_version,
        output_sha256=revision.output_sha256,
        preview_digest=revision.preview_digest,
        reference_manifest=revision.reference_manifest,
        snapshot_sha256=snapshot_sha,
        quality_report_digest=revision.quality_report.digest if revision.quality_report else None,
        acknowledged_warning_ids=tuple(revision.acknowledged_warning_ids),
    )
    return SummaryInput(
        dataset, revision, replay.records, definitions.properties, manifest, lineage
    )
