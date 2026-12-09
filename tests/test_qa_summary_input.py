import httpx
import pytest
from qa_graph import load_qa_graph
from qa_summary_input import prepare_summary_input

from harbor.config import Settings
from harbor.dataset_contracts import Dataset, DatasetRevision
from harbor.schemas import Workspace

pytestmark = pytest.mark.anyio


async def test_the_summary_input_step_leaves_an_approved_accounts_revision_at_version_two(
    settings: Settings, client: httpx.AsyncClient
) -> None:
    # Given the QA graph fixture, loaded the way the QA server loads it.
    await load_qa_graph(settings)

    # When the QA server's --summary-input step runs.
    prepared = await prepare_summary_input(settings)

    # Then the Accounts dataset is an object dataset of the fixture's account type.
    response = await client.get("/api/datasets")
    assert response.status_code == 200, response.text
    [accounts] = [
        dataset
        for dataset in map(Dataset.model_validate, response.json())
        if dataset.name == "Accounts"
    ]
    assert (accounts.kind, accounts.type_id) == ("object", "account")
    # And its one approved revision is the step's result, with both account rows new.
    response = await client.get(f"/api/datasets/{accounts.id}/revisions")
    assert response.status_code == 200, response.text
    approved = [
        revision
        for revision in map(DatasetRevision.model_validate, response.json())
        if revision.status == "approved"
    ]
    assert [revision.id for revision in approved] == [prepared.id]
    assert prepared.status == "approved"
    assert prepared.counts["new"] == 2
    # And the workspace is at meta.version 2, the expected_version the A13 previews send.
    response = await client.get("/api/workspace")
    assert response.status_code == 200, response.text
    assert Workspace.model_validate(response.json()).meta.version == 2
