from collections.abc import Callable
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    decision,
    finish_preview,
    queue,
    role,
    upload_csv,
    workspace,
)

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import PreviewRequest
from harbor.jobs import claim_job
from harbor.org_rules import HIGHER_TEAM_ONLY, NO_TEAM, SAME_PERSON
from harbor.schemas import graph_entities
from harbor.worker import process_job

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
BUSY = "A preview is already running for this dataset"


async def request(client: httpx.AsyncClient, fixture: DatasetFixture) -> dict[str, object]:
    return {
        "upload_id": fixture.upload.id,
        "mapping_version": fixture.mapping.version,
        "expected_version": (await workspace(client)).meta.version,
        "request_id": str(uuid4()),
    }


async def test_reviewed_ingestion_preserves_sources(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    assert preview.status == "ready" and preview.counts["new"] == 2
    assert (await workspace(client)).evidence == []
    assert (await client.get("/api/search", params={"q": "Ada"})).status_code != 500
    reviewed = await approve(client, preview)
    value = await workspace(client)
    assert reviewed.status == "approved" and value.meta.version == 2
    assert len(graph_entities(value.ontology)) == 2 and len(value.evidence) == 2
    assert value.ontology and sorted(
        (a.property_name, a.value) for a in value.ontology.assertions
    ) == [("country", "GB"), ("country", "US"), ("name", "Ada"), ("name", "Bea")]
    assert {
        "dataset.created",
        "dataset.uploaded",
        "dataset.mapping.saved",
        "dataset.preview.queued",
        "dataset.preview.completed",
        "dataset.approved",
    } <= {a.operation for a in value.audit}
    for assertion in value.ontology.assertions:
        source = next(e for e in value.evidence if e.id == assertion.source.evidence_id)
        assert assertion.source.quote in source.content
        assert assertion.source.locator == source.locator
        assert source.file_sha256 == fixture.upload.source_sha256
    response = await client.get(f"{PREFIX}/{fixture.dataset.id}/uploads/{fixture.upload.id}/source")
    assert response.content == b"id,name,country\n001,Ada,GB\n002,Bea,US\n"


async def test_revision_keeps_catalog_and_old_citations_without_deleting_missing_rows(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    await approve(client, await finish_preview(client, settings, fixture))
    before = await workspace(client)
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,FR\n")
    revision = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
    )
    assert revision.counts["changed"] == 1 and revision.counts["missing"] == 1
    await approve(client, revision)
    after = await workspace(client)
    assert after.ontology and before.ontology
    assert after.ontology.objects == [
        o.model_copy(update={"properties": {"country": "FR"}, "version": o.version + 1})
        if o.name == "Ada"
        else o
        for o in before.ontology.objects
    ]
    assert sorted((a.property_name, a.value) for a in after.ontology.assertions) == [
        ("country", "FR"),
        ("country", "GB"),
        ("country", "US"),
        ("name", "Ada"),
        ("name", "Bea"),
    ]
    assert all(e in after.evidence for e in before.evidence)


async def test_repeated_import_deduplicates_but_old_bytes_can_form_later_correction(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    first = await approve(client, await finish_preview(client, settings, fixture))
    before = await workspace(client)
    repeated = await queue(client, fixture)
    assert repeated.id == first.id and repeated.status == "approved"
    assert await workspace(client) == before
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,FR\n002,Bea,US\n")
    await approve(
        client,
        await finish_preview(
            client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
        ),
    )
    correction = await finish_preview(client, settings, fixture)
    assert correction.id != first.id and correction.counts["changed"] == 1
    await approve(client, correction)
    value = await workspace(client)
    assert (
        value.ontology and len(value.ontology.objects) == 2 and len(value.ontology.assertions) == 6
    )
    assert {o.name: o.properties for o in value.ontology.objects} == {
        "Ada": {"country": "GB"},
        "Bea": {"country": "US"},
    }


async def test_approval_permissions_hash_binding_and_idempotency(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    payload = decision(preview).model_dump(mode="json")
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}/approve"
    headers = org_fixture.APPROVER_HEADERS
    own = await client.post(endpoint, json=payload)
    assert (own.status_code, own.json()) == (403, {"detail": SAME_PERSON})
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await client.post(endpoint, json=payload, headers=headers)
    assert (read_only.status_code, read_only.json()) == (403, {"detail": HIGHER_TEAM_ONLY})
    await org_fixture.member(settings, org_fixture.APPROVER, "approver")
    for field in ("source_sha256", "preview_digest"):
        changed = {**payload, field: "0" * 64}
        assert (await client.post(endpoint, json=changed, headers=headers)).status_code == 409
    assert (await client.post(endpoint, json=payload, headers=headers)).status_code == 200
    before = await workspace(client)
    assert (await client.post(endpoint, json=payload, headers=headers)).status_code == 200
    assert await workspace(client) == before


@pytest.fixture
async def d16_lab(settings: Settings, org: org_fixture.Org, dataset_lab: None) -> None:
    """D16 first, then the Import Lab workspace and the helper approver."""


async def same_as_unknown(client: httpx.AsyncClient, hidden: str, unknown: str) -> None:
    first, second = await client.get(hidden), await client.get(unknown)
    assert first.status_code == 404, first.text
    assert (first.status_code, first.content) == (second.status_code, second.content)
    assert {k: v for k, v in first.headers.items() if k != "date"} == {
        k: v for k, v in second.headers.items() if k != "date"
    }


async def test_a_reader_without_the_uploads_source_never_reads_it(
    client: httpx.AsyncClient,
    settings: Settings,
    d16_lab: None,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given an upload by local-developer (root Team T0001) and its ready preview.
    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    assert fixture.upload.data_source_id == "T0001"
    vic, cara = client_as("vic"), client_as("cara")
    base = f"{PREFIX}/{fixture.dataset.id}"
    source, unknown_source = (
        f"{base}/uploads/{fixture.upload.id}/source",
        f"{base}/uploads/{uuid4()}/source",
    )
    revision, unknown_revision = (f"{base}/revisions/{preview.id}", f"{base}/revisions/{uuid4()}")

    for approved in (False, True):
        if approved:
            # When the preview is approved.
            await approve(client, preview)
        # Then vic (T0004, no T0001) gets the source and the revision as unknown ids.
        await same_as_unknown(vic, source, unknown_source)
        await same_as_unknown(vic, revision, unknown_revision)
        # And cara (T0001) reads both.
        assert (await cara.get(source)).status_code == 200
        read = await cara.get(revision)
        assert read.status_code == 200, read.text
        assert read.json()["status"] == ("approved" if approved else "ready")


async def test_duplicate_identifiers_block_whole_revision(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client, b"id,name,country\n001,Ada,GB\n001,Bea,US\n")
    preview = await finish_preview(client, settings, fixture)
    assert preview.status == "blocked" and preview.counts["errors"] == 1
    response = await client.post(
        f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}/approve",
        json=decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409
    assert graph_entities((await workspace(client)).ontology) == []


async def test_one_preview_runs_per_dataset_at_a_time(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given a queued preview of one dataset and a second dataset beside it.
    fixture = await create_people(client)
    first = await queue(client, fixture)
    other = await create_people(client)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/previews"

    # When another preview of the first dataset is requested.
    refused = await client.post(endpoint, json=await request(client, fixture))

    # Then it is refused and adds no revision, while a replay of the queued request still works.
    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": BUSY}
    revisions = (await client.get(f"{PREFIX}/{fixture.dataset.id}/revisions")).json()
    assert [r["id"] for r in revisions] == [first.id]
    replay = await client.post(
        endpoint, json=first.model_dump(mode="json", include=set(PreviewRequest.model_fields))
    )
    assert replay.status_code == 202, replay.text
    assert replay.json()["id"] == first.id

    # And the other dataset's preview is accepted.
    assert (await queue(client, other)).status == "queued"

    # And the first dataset stays refused while the worker runs its preview, until it finishes.
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None and claimed.id == first.id
        running = await client.post(endpoint, json=await request(client, fixture))
        assert running.status_code == 409, running.text
        assert running.json() == {"detail": BUSY}
        await process_job(database, settings, claimed)
    finally:
        await database.close()
    later = await queue(client, fixture)
    assert later.id != first.id and later.status == "queued"


async def test_parallel_previews_of_one_dataset_have_one_winner(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    # Given a dataset with a mapping and an upload, and no preview yet.
    fixture = await create_people(client)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/previews"
    responses: list[httpx.Response] = []

    async def preview() -> None:
        responses.append(await client.post(endpoint, json=await request(client, fixture)))

    # When two previews of it are requested at the same time.
    async with anyio.create_task_group() as group:
        group.start_soon(preview)
        group.start_soon(preview)

    # Then one is queued and the other is refused, leaving a single revision.
    assert sorted(r.status_code for r in responses) == [202, 409]
    assert next(r for r in responses if r.status_code == 409).json() == {"detail": BUSY}
    revisions = (await client.get(f"{PREFIX}/{fixture.dataset.id}/revisions")).json()
    assert [r["status"] for r in revisions] == ["queued"]


async def test_approval_waits_for_a_running_preview_of_the_same_dataset(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given a ready preview and a newer queued preview of the same dataset.
    fixture = await create_people(client)
    ready = await finish_preview(client, settings, fixture)
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,FR\n")
    newer = await queue(client, DatasetFixture(fixture.dataset, fixture.mapping, upload))
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions"
    before = await workspace(client)

    # When the reviewer approves the ready preview.
    refused = await client.post(
        f"{endpoint}/{ready.id}/approve",
        json=decision(ready).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )

    # Then the approval waits for the queued preview and writes nothing.
    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": BUSY}
    assert await workspace(client) == before

    # And once that preview is cancelled, another dataset's queued preview does not stop it.
    cancelled = await client.post(f"{endpoint}/{newer.id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert (await queue(client, await create_people(client))).status == "queued"
    approved = await approve(client, ready)
    assert approved.status == "approved"
    assert approved.applied_version == before.meta.version + 1


async def test_revision_approval_eligibility_matches_the_decision_route(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given local-developer's ready preview.
    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    base = f"{PREFIX}/{fixture.dataset.id}/revisions"
    path = f"{base}/{preview.id}/approval"
    headers = org_fixture.APPROVER_HEADERS
    # When its author asks who may approve it.
    own = await client.get(path)
    # Then the answer is the decision route's D9 reason.
    assert (own.status_code, own.json()) == (200, {"can_approve": False, "reason": SAME_PERSON})
    # When the helper approver sits in a read-only Team.
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await client.get(path, headers=headers)
    # Then only a higher Team may approve.
    assert (read_only.status_code, read_only.json()) == (
        200,
        {"can_approve": False, "reason": HIGHER_TEAM_ONLY},
    )
    # When the helper approver is a global approver again.
    await org_fixture.member(settings, org_fixture.APPROVER, "approver")
    eligible = await client.get(path, headers=headers)
    # Then it may approve, and the decision route agrees.
    assert (eligible.status_code, eligible.json()) == (200, {"can_approve": True, "reason": None})
    approved = await client.post(
        f"{base}/{preview.id}/approve",
        json=decision(preview).model_dump(mode="json"),
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    # And an unknown revision answers as the revision read does.
    unknown = uuid4()
    missing, read = (
        await client.get(f"{base}/{unknown}/approval"),
        await client.get(f"{base}/{unknown}"),
    )
    assert missing.status_code == 404, missing.text
    assert (missing.status_code, missing.content) == (read.status_code, read.content)
    # And a member without a Team is refused.
    await role(settings, "viewer")
    refused = await client.get(path)
    assert (refused.status_code, refused.json()) == (403, {"detail": NO_TEAM})


async def test_revision_approval_eligibility_answers_an_unreadable_revision_as_unknown(
    client: httpx.AsyncClient,
    settings: Settings,
    d16_lab: None,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given local-developer's ready preview of a T0001 upload.
    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    assert fixture.upload.data_source_id == "T0001"
    base = f"{PREFIX}/{fixture.dataset.id}/revisions"
    path = f"{base}/{preview.id}/approval"
    # When vic (T0004, no T0001) asks who may approve it.
    # Then it answers as an unknown revision.
    await same_as_unknown(client_as("vic"), path, f"{base}/{uuid4()}/approval")
    # And cara, who reads T0001 in the proposer's own Team, gets the decision route's D9 reason.
    answer = await client_as("cara").get(path)
    assert (answer.status_code, answer.json()) == (
        200,
        {"can_approve": False, "reason": HIGHER_TEAM_ONLY},
    )
