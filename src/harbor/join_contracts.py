from typing import Annotated, Literal

from pydantic import Field, JsonValue

from harbor.schemas import Contract

JoinField = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class JoinReference(Contract):
    dataset_id: str = Field(min_length=1, max_length=80)
    revision_id: str = Field(min_length=1, max_length=80)


class JoinStep(Contract):
    op: Literal["join"]
    field: JoinField
    reference: JoinReference
    mode: Literal["left", "inner"] = "left"
    outputs: dict[JoinField, JoinField] = Field(min_length=1, max_length=100)


class ReferenceManifest(Contract):
    dataset_id: str
    revision_id: str
    source_sha256: Digest
    mapping_version: int = Field(ge=1)
    pipeline_id: str | None = None
    pipeline_version: int | None = None
    engine_version: str | None = None
    output_sha256: Digest | None = None
    snapshot_sha256: Digest


class ReferenceRecord(Contract):
    source_id: str
    row_number: int = Field(ge=1)
    locator: str
    values: dict[str, JsonValue]
    raw_values: dict[str, JsonValue]


class ReferenceSnapshot(Contract):
    manifest: ReferenceManifest
    fields: list[str]
    rows: list[ReferenceRecord]


class ReferenceSummary(Contract):
    manifest: ReferenceManifest
    dataset_name: str
    revision_number: int
    row_count: int
    fields: list[str]
    newer_revision_id: str | None = None


class JoinMatch(Contract):
    primary_row: int
    reference_source_id: str
    reference_row: int
    reference_locator: str


class JoinRun(Contract):
    reference: ReferenceManifest
    step_index: int
    field: str
    mode: Literal["left", "inner"]
    matched_rows: list[int]
    unmatched_rows: list[int]
    matches: list[JoinMatch]
    outputs: dict[str, str]
    derived_fields: dict[str, list[str]] = Field(default_factory=dict)
