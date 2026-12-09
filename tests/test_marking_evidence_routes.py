from collections.abc import AsyncIterator
from hashlib import sha256

import httpx
import pytest
from marking_seed import CANARY, CANARY_TEXT, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client

from harbor.config import Settings
from harbor.database import Database, EvidenceRow
from harbor.schemas import Evidence
from harbor.store import load_workspace, save_workspace

pytestmark = pytest.mark.anyio
API = "/api"
TWIN = "CANARY-TWIN"


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    """The canary is marked secret; TWIN is unmarked but shares the canary's original file."""
    planted = await plant_canary(client, settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(EvidenceRow, CANARY)
            assert row is not None
            original = Evidence.model_validate_json(row.payload_json)
            content = "Twin row of the shared harbour ledger file."
            twin = original.model_copy(
                update={
                    "id": TWIN,
                    "title": "Twin",
                    "content": content,
                    "sha256": sha256(content.encode()).hexdigest(),
                    "data_source_id": "",
                }
            )
            workspace = await load_workspace(session, locked=True, ontology=False)
            await save_workspace(
                session, workspace.model_copy(update={"evidence": [*workspace.evidence, twin]})
            )
    finally:
        await database.close()
    return planted


@pytest.fixture
async def investigator(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def test_search_never_returns_marked_evidence(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient
) -> None:
    assert [e["id"] for e in (await client.get(f"{API}/search?q=payload")).json()] == [CANARY]
    assert (await investigator.get(f"{API}/search?q=payload")).json() == []
    assert TWIN in [e["id"] for e in (await investigator.get(f"{API}/search?q=twin")).json()]


async def test_downloads_need_every_marking_on_the_shared_file(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient
) -> None:
    unknown = await investigator.get(f"{API}/evidence/E-NOPE/download")
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Evidence not found"})
    for evidence_id in (CANARY, TWIN):
        hidden = await investigator.get(f"{API}/evidence/{evidence_id}/download")
        assert (hidden.status_code, hidden.text) == (unknown.status_code, unknown.text)
        held = await client.get(f"{API}/evidence/{evidence_id}/download")
        assert held.status_code == 200
        assert held.content.startswith(CANARY_TEXT.encode())
