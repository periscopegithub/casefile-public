from pydantic import Field, JsonValue

from harbor.join_contracts import ReferenceManifest
from harbor.pipeline_contracts import PipelineRef, PipelineVersion
from harbor.schemas import Contract


class SummaryInputManifest(Contract):
    dataset_id: str
    revision_id: str
    source_sha256: str
    mapping_version: int
    pipeline: PipelineRef | None = None
    engine_version: str | None = None
    output_sha256: str | None = None
    preview_digest: str
    reference_manifest: ReferenceManifest | None = None
    snapshot_sha256: str
    quality_report_digest: str | None = None
    acknowledged_warning_ids: tuple[str, ...] = ()


class UploadCitation(Contract):
    dataset_id: str
    revision_id: str
    upload_id: str
    source_sha256: str
    row_number: int
    locator: str
    quote: str = Field(min_length=1, max_length=1500)


class SummarySourceRow(Contract):
    source_id: str
    record_id: str
    row_number: int
    locator: str
    values: dict[str, JsonValue]
    raw_values: dict[str, JsonValue]
    source: UploadCitation
    property_fields: dict[str, str]
    pipeline: PipelineVersion | None = None
    reference_source: UploadCitation | None = None
    reference_values: dict[str, JsonValue] | None = None
    reference_property_fields: dict[str, str] = Field(default_factory=dict)
    reference_pipeline: PipelineVersion | None = None
