from typing import Final, Literal
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from test_marking_datasets import INVESTIGATOR, define
from test_summary_api_support import SUMMARIES, publish_summary, ready_summary, summary_fixture
from type_change_support import SECRET_SOURCE

from harbor.config import Settings
from harbor.dashboard_contracts import CreateDashboard, SummaryTablePanel
from harbor.database import Database, EvidenceRow
from harbor.dataset_apply import stable_id
from harbor.dataset_rows import DatasetUploadRow

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]
DASHBOARDS: Final = "/api/dashboards"


async def move(
    settings: Settings, kind: Literal["evidence", "upload"], target: str, source: str
) -> str:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(EvidenceRow if kind == "evidence" else DatasetUploadRow, target)
            assert row is not None
            before = row.data_source_id
            await org_fixture.move_to_source(session, kind, [target], source)
            return before
    finally:
        await database.close()


async def test_a_run_over_marked_data_is_hidden_until_unmarked(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    run = await publish_summary(client, await ready_summary(client, settings, fixture))
    panel = SummaryTablePanel(
        id=str(uuid4()),
        title="Country counts",
        kind="summary_table",
        summary_id=run.summary_id,
        run_id=run.id,
    )
    created = await client.post(
        DASHBOARDS,
        json=CreateDashboard(title="Overview", panels=(panel,), request_id=uuid4()).model_dump(
            mode="json"
        ),
    )
    assert created.status_code == 201, created.text
    endpoint = f"{DASHBOARDS}/{created.json()['dashboard_id']}/versions/1/panels/{panel.id}"
    await define(settings, {INVESTIGATOR: "investigator"})
    runs = f"{SUMMARIES}/{run.summary_id}/runs"
    async with user_client(settings, INVESTIGATOR) as investigator:
        assert (await investigator.get(f"{runs}/{run.id}")).status_code == 200
        targets: tuple[tuple[Literal["evidence", "upload"], str], ...] = (
            ("upload", fixture.revision.upload_id),
            (
                "evidence",
                stable_id(fixture.revision.id, fixture.revision.changes[0].source_id, "source"),
            ),
        )
        for kind, target in targets:
            before = await move(settings, kind, target, SECRET_SOURCE)
            assert run.id not in {r["id"] for r in (await investigator.get(runs)).json()}
            for suffix in ("", "/groups/0/contributions"):
                hidden = await investigator.get(f"{runs}/{run.id}{suffix}")
                unknown = await investigator.get(f"{runs}/{uuid4()}{suffix}")
                assert (hidden.status_code, hidden.text) == (unknown.status_code, unknown.text)
                assert hidden.status_code == 404
            hidden = await investigator.get(endpoint)
            unknown = await investigator.get(endpoint.replace(panel.id, str(uuid4())))
            assert (hidden.status_code, hidden.text) == (unknown.status_code, unknown.text)
            board = endpoint.split("/versions/")[0]
            assert (await investigator.get(board)).json()["panels"] == []
            assert (await client.get(f"{runs}/{run.id}")).status_code == 200
            assert (await client.get(endpoint)).json()["status"] == "available"
            await move(settings, kind, target, before)
            assert (await investigator.get(f"{runs}/{run.id}")).status_code == 200
            assert (await investigator.get(endpoint)).json()["status"] == "available"
