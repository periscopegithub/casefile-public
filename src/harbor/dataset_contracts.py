from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, StrictStr

from harbor.join_contracts import ReferenceManifest
from harbor.ontology_contracts import PropertyValue
from harbor.pipeline_contracts import PipelineRef, PipelineRun
from harbor.quality_contracts import QualityReport
from harbor.schemas import Contract


class CreateDataset(Contract):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["object", "relationship"]
    type_id: str = Field(min_length=1, max_length=80)
    type_version: int = Field(default=1, ge=1)
    request_id: UUID


class Dataset(CreateDataset):
    id: str
    created_by: str
    created_at: str


class SourceRow(Contract):
    number: int
    locator: str
    values: dict[str, JsonValue]


class ParsedUpload(Contract):
    fields: list[str]
    rows: list[SourceRow]


class DatasetUpload(Contract):
    id: str
    dataset_id: str
    filename: str
    format: Literal["csv", "json"]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int
    row_count: int
    fields: list[str]
    sample_rows: list[SourceRow]
    created_by: str
    created_at: str
    data_source_id: str = Field(default="", max_length=100, exclude_if=lambda v: not v)


class EndpointMapping(Contract):
    dataset_id: str
    field: str


class MappingRecipe(Contract):
    source_id_field: str
    display_name_field: str | None = None
    properties: dict[str, str] = Field(default_factory=dict)
    ignored_fields: list[str] = Field(default_factory=list)
    source: EndpointMapping | None = None
    target: EndpointMapping | None = None


class SaveMapping(MappingRecipe):
    request_id: UUID


class MappingVersion(MappingRecipe):
    dataset_id: str
    version: int
    request_id: UUID
    created_by: str
    created_at: str


class PreviewRequest(Contract):
    upload_id: str
    mapping_version: int = Field(ge=1)
    expected_version: int = Field(ge=1)
    request_id: UUID
    pipeline: PipelineRef | None = None


class ValidationIssue(Contract):
    row: int | None = None
    field: str | None = None
    message: str


class MappedRecord(Contract):
    source_id: StrictStr
    name: str
    properties: dict[str, PropertyValue]
    source_id_ref: str | None = None
    target_id_ref: str | None = None
    locator: str
    row_number: int


class FieldChange(Contract):
    field: str
    before_present: bool
    before: PropertyValue = None
    after_present: bool
    after: PropertyValue = None


class RecordChange(Contract):
    source_id: str
    record_id: str | None = None
    status: Literal["new", "unchanged", "changed", "missing"]
    fields: list[FieldChange] = Field(default_factory=list)


class PreviewResult(Contract):
    counts: dict[str, int] = Field(default_factory=dict)
    changes: list[RecordChange] = Field(default_factory=list)
    errors: list[ValidationIssue] = Field(default_factory=list)
    records: list[MappedRecord] = Field(default_factory=list)
    pipeline_run: PipelineRun | None = None
    transformed: ParsedUpload | None = None
    quality_report: QualityReport | None = None


class DatasetRevision(PreviewRequest):
    id: str
    dataset_id: str
    job_id: str
    number: int
    status: Literal[
        "queued", "running", "ready", "blocked", "approved", "rejected", "cancelled", "failed"
    ]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    preview_digest: str = ""
    counts: dict[str, int] = Field(default_factory=dict)
    changes: list[RecordChange] = Field(default_factory=list)
    errors: list[ValidationIssue] = Field(default_factory=list)
    created_by: str
    created_at: str
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    decision_request_id: UUID | None = None
    applied_version: int | None = None
    engine_version: str | None = None
    output_sha256: str | None = None
    pipeline_run: PipelineRun | None = None
    transformed_sample_rows: list[SourceRow] = Field(default_factory=list)
    reference_manifest: ReferenceManifest | None = None
    quality_policy_version: int | None = Field(default=None, ge=1)
    quality_report: QualityReport | None = None
    acknowledged_warning_ids: list[str] = Field(default_factory=list)
    type_version: int | None = Field(default=None, ge=1, exclude_if=lambda value: value is None)


class RevisionDecision(Contract):
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    mapping_version: int = Field(ge=1)
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_version: int = Field(ge=1)
    request_id: UUID
    acknowledged: Literal[True]
    pipeline: PipelineRef | None = None
    engine_version: str | None = None
    output_sha256: str | None = None
    reference_manifest: ReferenceManifest | None = None
    quality_policy_version: int | None = Field(default=None, ge=1)
    quality_report_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    acknowledged_warning_ids: list[str] = Field(default_factory=list, max_length=20)


class DatasetIdentity(Contract):
    dataset_id: str
    source_id: str
    record_id: str
    revision_id: str
    record: MappedRecord
