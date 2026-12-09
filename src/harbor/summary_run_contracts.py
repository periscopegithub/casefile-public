import json
from hashlib import sha256
from typing import Annotated, Literal, Self, TypeAlias
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from harbor.quality_contracts import QualityReport
from harbor.schemas import Contract
from harbor.summary_contracts import SummaryResult
from harbor.summary_snapshot_contracts import SummaryInputManifest, SummarySourceRow

Digest: TypeAlias = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
RunStatus: TypeAlias = Literal[
    "queued", "running", "ready", "blocked", "failed", "cancelled", "published", "rejected"
]


def canonical_sha256(value: JsonValue) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


class PreviewSummary(Contract):
    definition_version: int = Field(ge=1, strict=True)
    input_revision_id: str = Field(min_length=1, max_length=80)
    expected_version: int = Field(ge=1, strict=True)
    request_id: UUID


class SummaryRun(PreviewSummary):
    id: str
    summary_id: str
    dataset_id: str
    job_id: str
    status: RunStatus
    definition_sha256: Digest
    engine_version: str
    created_by: str
    created_at: str
    input_manifest: SummaryInputManifest | None = None
    input_quality_report: QualityReport | None = None
    input_acknowledged_warning_ids: tuple[str, ...] = ()
    manifest_sha256: Digest | None = None
    source_rows: tuple[SummarySourceRow, ...] = ()
    source_lineage_sha256: Digest | None = None
    result: SummaryResult | None = None
    result_sha256: Digest | None = None
    lineage_sha256: Digest | None = None
    errors: tuple[str, ...] = ()
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    decision_request_id: UUID | None = None
    decision_sha256: Digest | None = None
    publication_id: str | None = None
    applied_version: int | None = None


class SummaryDecision(Contract):
    definition_version: int = Field(ge=1, strict=True)
    input_revision_id: str = Field(min_length=1, max_length=80)
    expected_version: int = Field(ge=1, strict=True)
    definition_sha256: Digest
    engine_version: str = Field(min_length=1)
    manifest_sha256: Digest | None
    source_lineage_sha256: Digest | None
    result_sha256: Digest | None
    lineage_sha256: Digest | None
    request_id: UUID
    acknowledged: bool = Field(strict=True)

    @model_validator(mode="after")
    def require_acknowledgement(self) -> Self:
        if not self.acknowledged:
            message = "Explicit acknowledgement is required"
            raise ValueError(message)
        return self
