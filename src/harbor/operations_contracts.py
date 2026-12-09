from pydantic import Field

from harbor.dataset_contracts import Dataset, DatasetRevision
from harbor.schemas import Contract


class Dependency(Contract):
    dataset_id: str
    dataset_name: str
    revision_id: str
    revision_number: int
    latest_revision_id: str
    latest_revision_number: int
    newer_available: bool


class Consumer(Contract):
    dataset_id: str
    dataset_name: str
    revision_id: str
    revision_number: int


class SummaryConsumer(Contract):
    summary_id: str
    summary_name: str
    run_id: str
    definition_version: int
    input_revision_id: str
    input_revision_number: int
    latest_revision_id: str
    latest_revision_number: int
    newer_available: bool


class DatasetOperation(Contract):
    dataset: Dataset
    latest_published: DatasetRevision | None = None
    latest_run: DatasetRevision | None = None
    active_quality_version: int | None = None
    upstream: Dependency | None = None
    downstream: list[Consumer] = Field(default_factory=list)
    summary_consumers: list[SummaryConsumer] = Field(default_factory=list)
