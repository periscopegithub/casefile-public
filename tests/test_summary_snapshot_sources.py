from dataclasses import replace
from hashlib import sha256
from typing import Final

import httpx
import pytest
from test_dataset_support import PREFIX, approve, create_people, finish_preview, role
from test_summary_api_support import SUMMARIES, publish_summary, ready_summary
from test_summary_snapshot_support import joined_revision, snapshot, summary_for_revision

from harbor.config import Settings
from harbor.dataset_contracts import DatasetUpload
from harbor.summary_snapshot_contracts import SummarySourceRow

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


async def test_multiline_csv_quote_and_download_preserve_exact_source_bytes(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    raw = b'id,name,country\r\n001,"Ada\r\nA",GB\r\n002,Bea,US\r\n'
    fixture = await create_people(client, raw)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    run = await ready_summary(client, settings, await summary_for_revision(client, revision))
    assert run.source_rows[0].source.quote == '001,"Ada\r\nA",GB\r\n'
    assert run.source_rows[0].raw_values["name"] == "Ada\r\nA"
    await publish_summary(client, run)
    await role(settings, "investigator")
    response = await client.get(
        f"{PREFIX}/{revision.dataset_id}/uploads/{revision.upload_id}/source"
    )
    assert response.status_code == 200, response.text
    assert response.content == raw
    assert sha256(response.content).hexdigest() == run.source_rows[0].source.source_sha256


async def test_json_quote_retains_lexical_formatting_and_download_is_original(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    quote = '{ "id" : "001", "name" : "Ada\\nA", "country" : "G\\u0042" }'
    raw = ("[\n  " + quote + "\n]\n").encode()
    response = await client.post(
        f"{PREFIX}/{fixture.dataset.id}/uploads?filename=people.json",
        content=raw,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.text
    upload = DatasetUpload.model_validate(response.json())
    revision = await approve(
        client, await finish_preview(client, settings, replace(fixture, upload=upload))
    )
    result = await snapshot(settings, revision)
    assert result.lineage[0].source.quote == quote
    assert result.lineage[0].raw_values["country"] == "GB"
    assert result.lineage[0].raw_values["name"] == "Ada\nA"
    response = await client.get(
        f"{PREFIX}/{revision.dataset_id}/uploads/{revision.upload_id}/source"
    )
    assert response.status_code == 200, response.text
    assert response.content == raw


async def test_joined_summary_drilldown_downloads_both_approved_source_branches(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    revision, reference = await joined_revision(client, settings)
    run = await ready_summary(client, settings, await summary_for_revision(client, revision))
    assert run.result is not None
    matched_index = next(i for i, group in enumerate(run.result.groups) if "a1" in group.source_ids)
    await publish_summary(client, run)
    await role(settings, "investigator")
    response = await client.get(
        f"{SUMMARIES}/{run.summary_id}/runs/{run.id}/groups/{matched_index}/contributions",
    )
    assert response.status_code == 200, response.text
    contributions = [SummarySourceRow.model_validate(value) for value in response.json()]
    assert len(contributions) == 1
    primary = contributions[0].source
    joined = contributions[0].reference_source
    assert joined is not None and joined.revision_id == reference.id
    assert primary.quote == "a1,Account,001\n"
    assert joined.quote == "001, Ada , gb \n"
    assert contributions[0].values["country"] == "GB"
    assert contributions[0].reference_values is not None
    assert contributions[0].reference_values["country"] == " gb "
    expected = [
        b"id,name,country\na1,Account,001\na2,Unknown,999\n",
        b"id,name,country\n001, Ada , gb \n002, Bea , us \n",
    ]
    for citation, raw in zip((primary, joined), expected, strict=True):
        endpoint = f"{PREFIX}/{citation.dataset_id}/uploads/{citation.upload_id}/source"
        response = await client.get(endpoint)
        assert response.status_code == 200, response.text
        assert response.content == raw
        assert sha256(response.content).hexdigest() == citation.source_sha256
