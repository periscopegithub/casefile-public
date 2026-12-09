from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from harbor.analytical_contracts import AnalyticalClaim, EvidenceReference, ModelAnswer
from harbor.analytical_validation import validate_answer
from harbor.chat_contracts import BackupConversation
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.main import create_app
from harbor.schemas import Citation, Finding, Investigation, Run, ToolStep

BASE: Final = "/api/conversations"
TIMESTAMP: Final = "2026-10-09T12:00:00+00:00"
ADMIN_TOKEN: Final = SecretStr("conversation-search-public-admin-test-token")


@dataclass(frozen=True, slots=True)
class SearchLab:
    database: Database
    client: httpx.AsyncClient
    app: FastAPI
    settings: Settings


@pytest.fixture
async def search_lab(settings: Settings) -> AsyncIterator[SearchLab]:
    config = settings.model_copy(
        update={
            "development_users": {"search-admin": ADMIN_TOKEN},
            "ai_admin_ids": "search-admin",
        }
    )
    database = Database(config)
    app = create_app(config)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, "search-admin", "reviewer")
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1",
                headers={
                    "Authorization": f"Bearer {config.development_token.get_secret_value()}",
                    "Sec-Fetch-Site": "same-origin",
                },
            ) as client,
        ):
            yield SearchLab(database, client, app, config)
    finally:
        await database.close()


def conversation(identifier: str, title: str = "Shipment review") -> BackupConversation:
    return BackupConversation(
        id=identifier,
        user_id="local-developer",
        title=title,
        created_at=TIMESTAMP,
        updated_at=TIMESTAMP,
    )


def turn(question: str = "What does the shipment record say?") -> Run:
    return Run(
        id=str(uuid4()),
        question=question,
        mode="evidence_search",
        status="completed",
        created_at=TIMESTAMP,
    )


def evidence_turn() -> Run:
    return turn().model_copy(
        update={
            "model": "modelmetadatasentinel",
            "prompt_version": "promptmetadatasentinel",
            "error": "errormetadatasentinel",
            "steps": [ToolStep(tool="search", summary="tracemetadatasentinel")],
            "result": Investigation(
                summary="The amber shipment arrived intact.",
                findings=[
                    Finding(
                        statement="The emerald container was sealed.",
                        kind="source_assertion",
                        citations=[
                            Citation(
                                evidence_id="referencemetadatasentinel",
                                quote="referencepayloadsentinel",
                                locator="locatormetadatasentinel",
                            )
                        ],
                    )
                ],
                alternatives=["An ochre parcel could explain the discrepancy."],
                gaps=["The azure receipt is missing."],
                next_steps=["Inspect the indigo manifest."],
            ),
        }
    )


def personal_turn() -> Run:
    reference = EvidenceReference(
        id="referencemetadatasentinel",
        evidence_id="source-id",
        quote="referencepayloadsentinel",
        locator="locatormetadatasentinel",
    )
    result = validate_answer(
        ModelAnswer(
            interpretation="The cedar account needs further review.",
            claims=(
                AnalyticalClaim(
                    interpretation="The citrine manifest differs [[referencemetadatasentinel]].",
                    reference_ids=(reference.id,),
                ),
            ),
            limitations=("The violet archive is incomplete.",),
            abstained=False,
        ),
        {reference.id: reference},
    )
    return turn("Who reviewed the personal question?").model_copy(
        update={"mode": "personal", "analytical_result": result}
    )


async def add_history(
    lab: SearchLab, history: BackupConversation, turns: tuple[Run, ...] = ()
) -> None:
    async with lab.database.sessions.begin() as session:
        session.add(
            ConversationRow(
                id=history.id,
                user_id=history.user_id,
                title=history.title,
                created_at=datetime.fromisoformat(history.created_at),
                updated_at=datetime.fromisoformat(history.updated_at),
            )
        )
        await session.flush()
        for sequence, run in enumerate(turns, 1):
            session.add_all(
                [
                    ChatTurnRow(
                        id=run.id,
                        conversation_id=history.id,
                        sequence=sequence,
                        request_id=str(uuid4()),
                        selected_ids=[],
                    ),
                    JobRow(
                        id=run.id,
                        user_id=history.user_id,
                        kind="chat",
                        status=run.status,
                        payload_json=run.model_dump_json(),
                        attempts=0,
                        error=run.error,
                        created_at=datetime.now(UTC),
                    ),
                ]
            )
