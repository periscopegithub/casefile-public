from collections.abc import AsyncIterator, Mapping
from typing import Literal
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from test_dataset_support import PREFIX, DatasetFixture, approve, create_people, finish_preview
from test_import_api import jade  # noqa: F401  # pyright: ignore[reportUnusedImport]
from type_change_support import SECRET_SOURCE

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_apply import stable_id
from harbor.dataset_contracts import DatasetRevision

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
INVESTIGATOR = "dataset-investigator"


async def define(settings: Settings, members: Mapping[str, org_fixture.HelperRole]) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for user_id, role in members.items():
                await org_fixture.add_member(session, user_id, role)
            await org_fixture.register_source(session, "Secret", readers=(org_store.ROOT.id,))
    finally:
        await database.close()


async def mark(settings: Settings, kind: Literal["evidence", "upload"], target: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.move_to_source(session, kind, [target], SECRET_SOURCE)
    finally:
        await database.close()


@pytest.fixture
async def people(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> tuple[DatasetFixture, DatasetRevision]:
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    await define(settings, {INVESTIGATOR: "investigator"})
    return fixture, revision


@pytest.fixture
async def investigator(
    settings: Settings, people: tuple[DatasetFixture, DatasetRevision]
) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def identical(client: httpx.AsyncClient, hidden: str, unknown: str) -> int:
    first, second = await client.get(hidden), await client.get(unknown)
    assert (first.status_code, first.text) == (second.status_code, second.text)
    return first.status_code


async def test_a_marked_row_is_left_out_of_a_visible_upload(
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
    people: tuple[DatasetFixture, DatasetRevision],
) -> None:
    fixture, revision = people
    first = revision.changes[0].source_id
    await mark(settings, "evidence", stable_id(revision.id, first, "source"))
    base = f"{PREFIX}/{fixture.dataset.id}"
    response = await investigator.get(f"{base}/revisions/{revision.id}")
    assert response.status_code == 200, response.text
    seen = response.json()
    assert [c["source_id"] for c in seen["changes"]] == [revision.changes[1].source_id]
    assert seen["counts"]["new"] == revision.counts["new"] - 1
    assert "Ada" not in str(seen)
    uploads = (await investigator.get(f"{base}/uploads")).json()
    assert [(u["row_count"], len(u["sample_rows"])) for u in uploads] == [(1, 1)]
    assert "Ada" not in str(uploads)
    history = (await investigator.get(f"{base}/history")).json()
    assert [h["source_id"] for h in history] == [revision.changes[1].source_id]
    source = f"{base}/uploads/{fixture.upload.id}/source"
    assert await identical(investigator, source, f"{base}/uploads/{uuid4()}/source") == 404
    held = (await client.get(f"{base}/revisions/{revision.id}")).json()
    assert len(held["changes"]) == len(revision.changes)
    assert (await client.get(source)).status_code == 200


async def test_replaying_an_upload_answers_what_the_upload_list_shows(
    investigator: httpx.AsyncClient,
    settings: Settings,
    people: tuple[DatasetFixture, DatasetRevision],
) -> None:
    # Given the people upload whose first row's evidence moved to the Secret source
    fixture, revision = people
    first = revision.changes[0].source_id
    await mark(settings, "evidence", stable_id(revision.id, first, "source"))
    uploads = f"{PREFIX}/{fixture.dataset.id}/uploads"
    [listed] = (await investigator.get(uploads)).json()

    # When the investigator uploads the identical bytes again
    replayed = await investigator.post(
        f"{uploads}?filename=people.csv",
        content=b"id,name,country\n001,Ada,GB\n002,Bea,US\n",
        headers={"Content-Type": "text/csv"},
    )

    # Then the answer is the upload exactly as the list shows it: one row, and no Ada
    assert replayed.status_code == 201, replayed.text
    assert replayed.json() == listed
    assert (listed["id"], listed["row_count"]) == (fixture.upload.id, 1)
    assert "Ada" not in replayed.text


async def test_a_marked_upload_and_its_revisions_disappear(
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
    people: tuple[DatasetFixture, DatasetRevision],
) -> None:
    fixture, revision = people
    await mark(settings, "upload", fixture.upload.id)
    base = f"{PREFIX}/{fixture.dataset.id}"
    assert (await investigator.get(f"{base}/uploads")).json() == []
    assert (await investigator.get(f"{base}/revisions")).json() == []
    detail = f"{base}/revisions/{revision.id}"
    assert await identical(investigator, detail, f"{base}/revisions/{uuid4()}") == 404
    assert (await client.get(detail)).status_code == 200
    assert len((await client.get(f"{base}/uploads")).json()) == 1


async def source_access(settings: Settings, staff_id: str, source: str, *, granted: bool) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            team_id = await org_fixture.team_of(session, staff_id)
            change = org_fixture.grant_source if granted else org_fixture.revoke_source
            await change(session, team_id, source)
    finally:
        await database.close()


async def test_an_import_batch_is_hidden_from_readers_without_every_seed_source(
    client: httpx.AsyncClient,
    settings: Settings,
    jade: None,  # noqa: F811
) -> None:
    # Given a staged seed batch, and an investigator whose Team reads every seed source but ICA.
    staged = await client.post("/api/imports/preview")
    assert staged.status_code == 200, staged.text
    batch = staged.json()
    await define(settings, {INVESTIGATOR: "investigator"})
    await source_access(settings, INVESTIGATOR, "seed-ica", granted=False)
    base = "/api/imports"
    async with user_client(settings, INVESTIGATOR) as other:
        # When she lists and opens the batch, then it is absent and looks like an unknown id.
        listed = await other.get(base)
        assert listed.status_code == 200, listed.text
        assert listed.json() == []
        for suffix in ("source", "canonical"):
            hidden = f"{base}/{batch['id']}/{suffix}"
            assert await identical(other, hidden, f"{base}/{uuid4()}/{suffix}") == 404
        # When her Team reads ICA again, then she sees the batch (Task 17 D-11).
        await source_access(settings, INVESTIGATOR, "seed-ica", granted=True)
        assert [b["id"] for b in (await other.get(base)).json()] == [batch["id"]]
        for suffix in ("source", "canonical"):
            assert (await other.get(f"{base}/{batch['id']}/{suffix}")).status_code == 200
    # Then a reader of every seed source always sees it.
    assert [b["id"] for b in (await client.get(base)).json()] == [batch["id"]]
