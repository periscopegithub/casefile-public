from typing import Literal

from pydantic import Field

from harbor.schemas import Contract


class ImportMapping(Contract):
    table: str
    object_type: str | None
    columns: list[str]


class ImportBatch(Contract):
    id: str
    status: Literal["ready", "approved", "blocked", "rolled_back"]
    source_sha256: str
    mapping_version: str = "ontograph-seed-v1"
    expected_version: int
    counts: dict[str, int]
    mappings: list[ImportMapping]
    warnings: list[str]
    errors: list[str]
    changes: list[str]
    created_at: str
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    created_by: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportDecision(Contract):
    source_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    expected_version: int = Field(ge=1)
    acknowledged: Literal[True]


class ImportState(Contract):
    graph_empty: bool
    can_preview: bool
    reason: str | None


class ExternalIdentity(Contract):
    dataset: str = "ontograph-seed"
    source_type: str
    source_id: str
    object_id: str
    batch_id: str
    locator: str


class BackupImport(Contract):
    batch: ImportBatch
    source_json: str
    applied_fingerprint: str
    applied_version: int | None
