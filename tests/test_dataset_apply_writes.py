from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import text
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    decision,
    finish_preview,
    upload_csv,
    workspace,
)

from harbor.config import Settings
from harbor.database import Database

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
ROWS = text(
    "SELECT 'object:' || id || ':' || xmin FROM ontology_objects "
    "UNION ALL SELECT 'link:' || id || ':' || xmin FROM ontology_links UNION ALL "
    "SELECT 'assertion:' || id || ':' || xmin FROM ontology_assertions"
)
HISTORY = text(
    "SELECT kind || ':' || record_id || ':' || operation FROM ontology_record_versions "
    "WHERE cause_kind = 'dataset_revision' AND cause_id = :revision"
)


async def stored(settings: Settings, statement: text, **params: str) -> set[str]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return set(await session.scalars(statement, params))
    finally:
        await database.close()


async def test_a_revision_writes_its_new_records_and_changed_primaries_with_history(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given an approved revision of Ada and Bea, and an upload that changes Ada and adds Cy.
    fixture = await create_people(client)
    first = await approve(client, await finish_preview(client, settings, fixture))
    before = await stored(settings, ROWS)
    value = await workspace(client)
    assert value.ontology
    ada = next(o.id for o in value.ontology.objects if o.name == "Ada")
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,FR\n003,Cy,DE\n")

    # When that upload's revision is approved.
    second = await approve(
        client,
        await finish_preview(
            client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
        ),
    )

    # Then it adds Cy and the new values, and rewrites only Ada, whose primary country changed.
    after = await stored(settings, ROWS)
    kept = {row.rsplit(":", 1)[0] for row in before}
    rewritten = {row.rsplit(":", 1)[0] for row in before - after}
    assert rewritten == {f"object:{ada}"}
    assert kept <= {row.rsplit(":", 1)[0] for row in after}
    added = {row.rsplit(":", 1)[0] for row in after - before} - kept
    history = await stored(settings, HISTORY, revision=second.id)
    assert {f"{row}:created" for row in added} | {f"object:{ada}:updated"} == history
    assert {row.split(":")[0] for row in added} == {"object", "assertion"}
    first_history = await stored(settings, HISTORY, revision=first.id)
    assert len(first_history) == len(before)


async def test_revision_staleness_is_unchanged_by_a_proposal_approval(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    await approve(client, await finish_preview(client, settings, fixture))
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n002,Bea,CA\n")
    pending = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
    )
    value = await workspace(client)
    task = await client.post(
        "/api/proposals",
        json={
            "action": "create_task",
            "title": "Review the people import",
            "expected_version": value.meta.version,
            "evidence_ids": [value.evidence[0].id],
            "idempotency_key": str(uuid4()),
        },
    )
    assert task.status_code == 200, task.text
    review = await client.post(
        f"/api/proposals/{task.json()['id']}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert review.status_code == 200, review.text
    before = await stored(settings, ROWS)

    response = await client.post(
        f"{PREFIX}/{pending.dataset_id}/revisions/{pending.id}/approve",
        json=decision(pending).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )

    assert response.status_code == 409, response.text
    assert await stored(settings, ROWS) == before
    assert await stored(settings, HISTORY, revision=pending.id) == set()
