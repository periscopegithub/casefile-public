from uuid import uuid4

import httpx
import org_fixture
from join_api_support import join_decision, join_fixture
from pipeline_support import pipeline_people, pipeline_preview, publish_pipeline
from test_dataset_support import PREFIX
from test_summary_api_support import SUMMARIES, SummaryFixture

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_records import IngestionSession
from harbor.source_policy import ALLOW_ALL
from harbor.store import load_workspace
from harbor.summary_contracts import Summary, SummaryVersion
from harbor.summary_snapshot import SummaryInput, resolve_summary_input


async def snapshot(settings: Settings, revision: DatasetRevision) -> SummaryInput:
    assert settings.database_schema.startswith("test_ontograph_")
    database = Database(settings)
    try:
        async with database.sessions() as session:
            scope = IngestionSession(
                session,
                settings,
                Identity(id="local-developer"),
                await load_workspace(session),
                ALLOW_ALL,
            )
            return await resolve_summary_input(scope, revision.dataset_id, revision.id)
    finally:
        await database.close()


async def joined_revision(
    client: httpx.AsyncClient,
    settings: Settings,
) -> tuple[DatasetRevision, DatasetRevision]:
    reference = await publish_pipeline(
        client,
        await pipeline_preview(client, settings, await pipeline_people(client)),
    )
    preview = await pipeline_preview(client, settings, await join_fixture(client, reference))
    response = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=join_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    return DatasetRevision.model_validate(response.json()), reference


async def summary_for_revision(
    client: httpx.AsyncClient,
    revision: DatasetRevision,
) -> SummaryFixture:
    response = await client.post(
        SUMMARIES,
        json={"name": "Snapshot counts", "request_id": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    summary = Summary.model_validate(response.json())
    response = await client.post(
        f"{SUMMARIES}/{summary.id}/versions",
        json={
            "dataset_id": revision.dataset_id,
            "group_by": ["country"],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    return SummaryFixture(summary, SummaryVersion.model_validate(response.json()), revision)
