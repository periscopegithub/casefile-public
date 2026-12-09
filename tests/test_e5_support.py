from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import select, text
from test_import_api import approved as approved
from test_import_api import jade as jade

from harbor.chat_contracts import ChatTurn, Conversation, ConversationDetail, SendTurn
from harbor.config import Settings
from harbor.database import Database, UsageRow
from harbor.import_contracts import ImportBatch
from harbor.main import create_app
from harbor.requests import ProposalRequest
from harbor.schemas import Proposal, Workspace, graph_entities
from harbor.worker import run_worker


@asynccontextmanager
async def restarted_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {settings.development_token.get_secret_value()}"},
        ) as client:
            yield client


async def workspace_at(client: httpx.AsyncClient) -> Workspace:
    response = await client.get("/api/workspace")
    assert response.status_code == 200
    return Workspace.model_validate_json(response.content)


async def set_role(settings: Settings, role: org_fixture.HelperRole) -> None:
    await org_fixture.member(settings, "local-developer", role)


async def queue_turn(client: httpx.AsyncClient) -> Conversation:
    response = await client.post("/api/conversations", json={"title": "E5 review"})
    assert response.status_code == 201
    conversation = Conversation.model_validate_json(response.content)
    workspace = await workspace_at(client)
    source = next(e for e in workspace.evidence if e.entity_ids and e.content.strip())
    payload = SendTurn(
        question="Show source evidence for this object",
        mode="evidence_search",
        selected_ids=source.entity_ids[:1],
        request_id=uuid4(),
    )
    url = f"/api/conversations/{conversation.id}/turns"
    response = await client.post(url, json=payload.model_dump(mode="json"))
    assert response.status_code == 202
    queued = ChatTurn.model_validate_json(response.content)
    assert queued.run.status == "queued"
    replay = await client.post(url, json=payload.model_dump(mode="json"))
    assert replay.status_code == 202
    assert ChatTurn.model_validate_json(replay.content) == queued
    conflict = payload.model_copy(update={"question": "Different request with the same key"})
    assert (await client.post(url, json=conflict.model_dump(mode="json"))).status_code == 409
    return conversation


async def detail_at(client: httpx.AsyncClient, conversation: Conversation) -> ConversationDetail:
    response = await client.get(f"/api/conversations/{conversation.id}")
    assert response.status_code == 200
    return ConversationDetail.model_validate_json(response.content)


def assert_sources(detail: ConversationDetail, workspace: Workspace) -> list[str]:
    sources = {source.id: source for source in workspace.evidence}
    evidence_ids: list[str] = []
    assert detail.turns
    for turn in detail.turns:
        assert turn.run.status == "completed" and turn.run.model == "none"
        assert turn.run.result is not None and not turn.run.result.abstained
        assert turn.run.result.findings
        for finding in turn.run.result.findings:
            assert finding.kind == "source_assertion" and finding.citations
            for citation in finding.citations:
                source = sources[citation.evidence_id]
                assert citation.quote.strip() and len(citation.quote) <= 1500
                assert citation.quote in source.content
                assert citation.locator == source.locator
                assert finding.statement == citation.quote
                evidence_ids.append(source.id)
    return list(dict.fromkeys(evidence_ids))


@dataclass(frozen=True)
class PendingReview:
    detail: ConversationDetail
    request: ProposalRequest
    proposal: Proposal


async def pending_review(client: httpx.AsyncClient, conversation: Conversation) -> PendingReview:
    workspace = await workspace_at(client)
    detail = await detail_at(client, conversation)
    evidence_ids = assert_sources(detail, workspace)
    payload = ProposalRequest(
        title="Human review of cited source excerpts",
        action="create_task",
        expected_version=workspace.meta.version,
        evidence_ids=evidence_ids,
        idempotency_key=str(uuid4()),
    )
    response = await client.post("/api/proposals", json=payload.model_dump())
    assert response.status_code == 200
    proposal = Proposal.model_validate_json(response.content)
    assert proposal.status == "pending" and proposal.reviewed_by is None
    assert proposal.evidence_ids == evidence_ids
    assert (await workspace_at(client)).tasks == workspace.tasks
    return PendingReview(detail=detail, request=payload, proposal=proposal)


@pytest.fixture
async def e5_ready(
    client: httpx.AsyncClient,
    settings: Settings,
    approved: ImportBatch,
) -> ImportBatch:
    """The approved Jade import, the only seed of the single workspace, with AI offline."""
    assert settings.ai_provider == "cloudflare"
    assert not settings.cloudflare_free_plan_confirmed
    assert not settings.nvidia_free_plan_confirmed
    assert not settings.ai_available
    assert settings.database_schema.startswith("test_ontograph_")
    database = Database(settings)
    try:
        async with database.sessions() as session:
            assert await session.scalar(text("SHOW search_path")) == settings.database_schema
            assert await session.scalar(text("SELECT current_schema()")) == settings.database_schema
    finally:
        await database.close()
    assert approved.status == "approved"
    assert len(graph_entities((await workspace_at(client)).ontology)) == 165
    return approved


@pytest.fixture
async def e5_pending(
    client: httpx.AsyncClient,
    settings: Settings,
    e5_ready: ImportBatch,
) -> PendingReview:
    await set_role(settings, "investigator")
    conversation = await queue_turn(client)
    await run_worker(settings, once=True)
    return await pending_review(client, conversation)


async def assert_no_model_usage(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            assert list(await session.scalars(select(UsageRow))) == []
    finally:
        await database.close()
