from typing import Final, Literal, assert_never

import httpx
import org_fixture
import pytest
from test_dataset_support import approve, create_people, finish_preview, workspace
from test_summary_api_support import SUMMARIES, ready_summary, review_summary, summary_fixture
from test_summary_snapshot_support import joined_revision, snapshot

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import PreviewResult
from harbor.dataset_parser import DatasetError
from harbor.dataset_rows import DatasetRevisionRow
from harbor.summary_rows import SummaryRunRow

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


async def test_snapshot_rejects_original_upload_tampering(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    assert settings.database_schema.startswith("test_ontograph_")
    path = settings.data_dir / "evidence" / revision.source_sha256
    path.write_bytes(b"id,name,country\n001,Ada,FORGED\n")
    with pytest.raises(DatasetError, match="checksum"):
        await snapshot(settings, revision)


@pytest.mark.parametrize("tamper", ["record", "source_hash", "preview_hash"])
async def test_snapshot_rejects_stored_record_and_binding_tampering(
    client: httpx.AsyncClient,
    settings: Settings,
    tamper: Literal["record", "source_hash", "preview_hash"],
) -> None:
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(DatasetRevisionRow, revision.id)
            assert row is not None
            match tamper:
                case "record":
                    preview = PreviewResult.model_validate_json(row.preview_json)
                    changed = preview.records[0].model_copy(
                        update={"properties": {"country": "FORGED"}}
                    )
                    row.preview_json = preview.model_copy(
                        update={"records": [changed, *preview.records[1:]]},
                    ).model_dump_json()
                case "source_hash":
                    row.payload_json = revision.model_copy(
                        update={"source_sha256": "0" * 64}
                    ).model_dump_json()
                case "preview_hash":
                    row.payload_json = revision.model_copy(
                        update={"preview_digest": "0" * 64}
                    ).model_dump_json()
                case unreachable:
                    assert_never(unreachable)
    finally:
        await database.close()
    with pytest.raises(DatasetError):
        await snapshot(settings, revision)


async def test_snapshot_rejects_changed_join_reference_manifest(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    revision, _ = await joined_revision(client, settings)
    assert revision.reference_manifest is not None
    forged = revision.reference_manifest.model_copy(update={"snapshot_sha256": "0" * 64})
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(DatasetRevisionRow, revision.id)
            assert row is not None
            row.payload_json = revision.model_copy(
                update={"reference_manifest": forged}
            ).model_dump_json()
    finally:
        await database.close()
    with pytest.raises(DatasetError):
        await snapshot(settings, revision)


async def test_publication_rejects_persisted_input_manifest_tampering(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    run = await ready_summary(client, settings, await summary_fixture(client, settings))
    assert run.input_manifest is not None
    before = await workspace(client)
    forged = run.input_manifest.model_copy(update={"snapshot_sha256": "0" * 64})
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(SummaryRunRow, run.id)
            assert row is not None
            row.payload_json = run.model_copy(update={"input_manifest": forged}).model_dump_json()
    finally:
        await database.close()
    response = await client.post(
        f"{SUMMARIES}/{run.summary_id}/runs/{run.id}/approve",
        json=review_summary(run).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409, response.text
    assert await workspace(client) == before
