from typing import Final, Literal
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from test_dataset_support import role, workspace
from test_summary_api_support import (
    SUMMARIES,
    ready_summary,
    review_summary,
    summary_fixture,
)

from harbor import org_store
from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, WorkspaceMetaRow
from harbor.summary_rows import SummaryRunRow, SummaryVersionRow

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


@pytest.mark.parametrize(
    "field",
    [
        "manifest_sha256",
        "source_lineage_sha256",
        "definition_sha256",
        "result_sha256",
        "lineage_sha256",
    ],
)
async def test_review_rejects_different_digest(
    client: httpx.AsyncClient, settings: Settings, field: str
) -> None:
    value = await ready_summary(client, settings, await summary_fixture(client, settings))
    before = await workspace(client)
    request = {**review_summary(value).model_dump(mode="json"), field: "0" * 64}
    response = await client.post(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/approve",
        json=request,
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409
    assert await workspace(client) == before


@pytest.mark.parametrize("tamper", ["result", "source", "definition", "quality_ack", "scope"])
async def test_review_recomputes_persisted_content(
    client: httpx.AsyncClient,
    settings: Settings,
    tamper: Literal["result", "source", "definition", "quality_ack", "scope"],
) -> None:
    value = await ready_summary(client, settings, await summary_fixture(client, settings))
    before = await workspace(client)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(SummaryRunRow, value.id)
            assert row and value.result
            match tamper:
                case "scope":
                    row.payload_json = value.model_copy(
                        update={"summary_id": "other-summary"}
                    ).model_dump_json()
                case "result":
                    row.payload_json = value.model_copy(
                        update={"result": value.result.model_copy(update={"groups": ()})}
                    ).model_dump_json()
                case "source":
                    source = value.source_rows[0]
                    changed = source.model_copy(
                        update={"source": source.source.model_copy(update={"quote": "forged"})}
                    )
                    row.payload_json = value.model_copy(
                        update={"source_rows": (changed, *value.source_rows[1:])}
                    ).model_dump_json()
                case "definition":
                    definition = await session.get(
                        SummaryVersionRow, (value.summary_id, value.definition_version)
                    )
                    assert definition
                    definition.payload_json = definition.payload_json.replace(
                        '"country"', '"metadata"'
                    )
                case "quality_ack":
                    row.payload_json = value.model_copy(
                        update={"input_acknowledged_warning_ids": ("forged",)}
                    ).model_dump_json()
    finally:
        await database.close()
    response = await client.post(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/approve",
        json=review_summary(value).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409
    assert await workspace(client) == before


async def test_stale_summary_cannot_publish(client: httpx.AsyncClient, settings: Settings) -> None:
    value = await ready_summary(client, settings, await summary_fixture(client, settings))
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(WorkspaceMetaRow, WORKSPACE_ID)
            assert row
            row.version += 1
    finally:
        await database.close()
    before = await workspace(client)
    response = await client.post(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/approve",
        json=review_summary(value).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409
    assert await workspace(client) == before


@pytest.mark.parametrize("acknowledged", [False, "true", 1, None])
async def test_review_requires_explicit_boolean_acknowledgement(
    client: httpx.AsyncClient, settings: Settings, acknowledged: bool | str | int | None
) -> None:
    value = await ready_summary(client, settings, await summary_fixture(client, settings))
    request = {**review_summary(value).model_dump(mode="json"), "acknowledged": acknowledged}
    response = await client.post(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/approve", json=request
    )
    assert response.status_code == 422


async def test_investigator_can_preview_but_cannot_publish(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    await role(settings, "investigator")
    value = await ready_summary(client, settings, fixture)
    response = await client.post(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/approve",
        json=review_summary(value).model_dump(mode="json"),
    )
    assert response.status_code == 403


async def test_summary_version_naming_an_unknown_dataset_is_refused(
    client: httpx.AsyncClient,
) -> None:
    # Given a summary, and a dataset id that no dataset has.
    response = await client.post(
        SUMMARIES, json={"name": "Unknown input", "request_id": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    endpoint = f"{SUMMARIES}/{response.json()['id']}/versions"
    before = await workspace(client)

    # When a version of the summary names that dataset.
    response = await client.post(
        endpoint,
        json={
            "dataset_id": str(uuid4()),
            "group_by": [],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )

    # Then the version is refused as not found.
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Dataset not found"}
    # And no version or audit entry was saved.
    response = await client.get(endpoint)
    assert response.status_code == 200, response.text
    assert response.json() == []
    assert await workspace(client) == before


async def outsider(settings: Settings, staff_id: str, *, team: bool = True) -> None:
    """A user whose read-only Team reads only its own source, not the root's (R5), or a user
    with no Team at all."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            team_id = None
            if team:
                root_id = (await org_store.load_tree(session)).root_id
                created = await org_fixture.add_team(
                    session, root_id, "Financial crime", "Test", "Test", "read", readers=()
                )
                team_id = created.id
            await org_store.create_user(
                session,
                org_fixture.ACTOR,
                staff_id=staff_id,
                display_name=staff_id,
                team_id=team_id,
            )
    finally:
        await database.close()


async def test_a_reader_without_the_inputs_cannot_read_or_cancel_a_run(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a ready run over an upload that carries the root source, a reader whose Team does not
    # read it, and a user with no Team.
    fixture = await summary_fixture(client, settings)
    value = await ready_summary(client, settings, fixture)
    await outsider(settings, "vic")
    await outsider(settings, "nemo", team=False)
    base = f"{SUMMARIES}/{value.summary_id}/runs"
    async with user_client(settings, "vic") as vic:
        # When vic reads the run's contributions and detail, and cancels it.
        for suffix in ("/groups/0/contributions", ""):
            hidden = await vic.get(f"{base}/{value.id}{suffix}")
            unknown = await vic.get(f"{base}/{uuid4()}{suffix}")
            # Then each answer is identical to an unknown run's.
            assert (hidden.status_code, hidden.text) == (unknown.status_code, unknown.text)
            assert hidden.status_code == 404
        cancelled = await vic.post(f"{base}/{value.id}/cancel")
        unknown = await vic.post(f"{base}/{uuid4()}/cancel")
        assert (cancelled.status_code, cancelled.text) == (unknown.status_code, unknown.text)
        assert cancelled.status_code == 404
    # And the run is unchanged for a reader of the root source.
    response = await client.get(f"{base}/{value.id}")
    assert response.status_code == 200 and response.json()["status"] == "ready"
    # And a user with no Team may not create a summary.
    async with user_client(settings, "nemo") as nemo:
        response = await nemo.post(SUMMARIES, json={"name": "Denied", "request_id": str(uuid4())})
    assert response.status_code == 403
    assert response.json() == {"detail": "Ask a system admin to assign you to a Team."}


async def test_generic_jobs_list_hides_previews_whose_inputs_the_reader_cannot_read(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a ready summary preview and a dataset preview, both over root-source uploads.
    fixture = await summary_fixture(client, settings)
    value = await ready_summary(client, settings, fixture)
    await outsider(settings, "vic")
    # When vic, whose Team does not read the root source, lists the jobs.
    async with user_client(settings, "vic") as vic:
        response = await vic.get("/api/jobs")
    # Then no preview of that data is listed (D-8).
    assert response.status_code == 200, response.text
    assert all(job["id"] != value.job_id for job in response.json())
    assert all(job["kind"] not in {"summary_preview", "dataset_preview"} for job in response.json())
    # And a reader of the root source sees both previews.
    seen = (await client.get("/api/jobs")).json()
    assert value.job_id in {job["id"] for job in seen}
    assert {"summary_preview", "dataset_preview"} <= {job["kind"] for job in seen}


async def test_generic_cancel_cannot_bypass_summary_ownership(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    from test_summary_api_support import queue_summary

    value = await queue_summary(client, await summary_fixture(client, settings))
    response = await client.post(f"/api/runs/{value.id}/cancel")
    assert response.status_code == 404
    response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
    assert response.status_code == 200 and response.json()["status"] == "queued"
