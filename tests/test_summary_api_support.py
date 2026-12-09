from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final
from uuid import uuid4

import httpx
import org_fixture
from test_dataset_support import approve, create_people, finish_preview, workspace

from harbor.config import Settings
from harbor.dataset_contracts import DatasetRevision
from harbor.summary_contracts import Summary, SummaryVersion
from harbor.summary_run_contracts import PreviewSummary, SummaryDecision, SummaryRun
from harbor.worker import run_worker

SUMMARIES: Final = "/api/summaries"


@dataclass(frozen=True, slots=True)
class SummaryFixture:
    summary: Summary
    definition: SummaryVersion
    revision: DatasetRevision


async def summary_fixture(client: httpx.AsyncClient, settings: Settings) -> SummaryFixture:
    people = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, people))
    response = await client.post(
        SUMMARIES, json={"name": "Country counts", "request_id": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    summary = Summary.model_validate(response.json())
    response = await client.post(
        f"{SUMMARIES}/{summary.id}/versions",
        json={
            "dataset_id": people.dataset.id,
            "group_by": ["country"],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    return SummaryFixture(summary, SummaryVersion.model_validate(response.json()), revision)


async def queue_summary(client: httpx.AsyncClient, fixture: SummaryFixture) -> SummaryRun:
    request = PreviewSummary(
        definition_version=fixture.definition.version,
        input_revision_id=fixture.revision.id,
        expected_version=(await workspace(client)).meta.version,
        request_id=uuid4(),
    )
    response = await client.post(
        f"{SUMMARIES}/{fixture.summary.id}/runs", json=request.model_dump(mode="json")
    )
    assert response.status_code == 202, response.text
    return SummaryRun.model_validate(response.json())


async def ready_summary(
    client: httpx.AsyncClient, settings: Settings, fixture: SummaryFixture
) -> SummaryRun:
    value = await queue_summary(client, fixture)
    await run_worker(settings, once=True)
    response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
    assert response.status_code == 200, response.text
    result = SummaryRun.model_validate(response.json())
    assert result.status == "ready", result.errors
    return result


def review_summary(value: SummaryRun) -> SummaryDecision:
    return SummaryDecision(
        definition_version=value.definition_version,
        input_revision_id=value.input_revision_id,
        expected_version=value.expected_version,
        definition_sha256=value.definition_sha256,
        engine_version=value.engine_version,
        manifest_sha256=value.manifest_sha256,
        source_lineage_sha256=value.source_lineage_sha256,
        result_sha256=value.result_sha256,
        lineage_sha256=value.lineage_sha256,
        request_id=uuid4(),
        acknowledged=True,
    )


async def publish_summary(
    client: httpx.AsyncClient,
    value: SummaryRun,
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> SummaryRun:
    response = await client.post(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/approve",
        json=review_summary(value).model_dump(mode="json"),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return SummaryRun.model_validate(response.json())
