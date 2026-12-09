from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from test_conversation_search_support import (
    BASE,
    TIMESTAMP,
    SearchLab,
    add_history,
    conversation,
    evidence_turn,
    personal_turn,
    turn,
)

from harbor.assistant.models import personal_connection
from harbor.chat_routes import create_chat_router
from harbor.database import Database, JobRow
from harbor.schemas import Investigation

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_conversation_search_support"]


async def test_search_finds_saved_answer_text_without_changing_the_listing(
    search_lab: SearchLab,
) -> None:
    # Given a completed, typed answer whose distinctive text is not in its question or title.
    result = Investigation(
        summary="The amber shipment arrived intact.",
        findings=[],
        alternatives=[],
        gaps=[],
        next_steps=[],
    )
    await add_history(
        search_lab, conversation("answer-match"), (turn().model_copy(update={"result": result}),)
    )
    listing = await search_lab.client.get(BASE)

    # When a case-insensitive query searches the saved answer.
    response = await search_lab.client.get(f"{BASE}/search", params={"q": "  AMBER  "})

    # Then only a bounded answer snippet and conversation metadata are returned.
    assert response.status_code == 200
    assert response.json() == [
        {
            "conversation": listing.json()[0],
            "snippet": "The amber shipment arrived intact.",
            "matched_field": "answer",
            "turn_id": (await search_lab.client.get(f"{BASE}/answer-match")).json()["turns"][0][
                "id"
            ],
            "status": "completed",
        }
    ]
    assert (await search_lab.client.get(BASE)).json() == listing.json()
    assert set(listing.json()[0]) == {"id", "title", "created_at", "updated_at"}


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("Shipment review", "title"),
        ("record say", "question"),
        ("amber", "answer"),
        ("emerald", "answer"),
        ("ochre", "answer"),
        ("azure", "answer"),
        ("indigo", "answer"),
        ("cedar", "answer"),
        ("citrine", "answer"),
        ("violet", "answer"),
    ],
)
async def test_search_uses_displayed_question_and_answer_fields(
    search_lab: SearchLab, query: str, field: str
) -> None:
    await add_history(search_lab, conversation("visible"), (evidence_turn(), personal_turn()))

    response = await search_lab.client.get(f"{BASE}/search", params={"q": query})

    assert response.status_code == 200
    assert len(response.json()) == 1
    hit = response.json()[0]
    assert hit["matched_field"] == field
    assert query in hit["snippet"]
    assert len(hit["snippet"]) <= 240


async def test_metadata_reference_payloads_and_json_keys_are_not_searchable(
    search_lab: SearchLab,
) -> None:
    await add_history(search_lab, conversation("visible"), (evidence_turn(), personal_turn()))

    for query in (
        "modelmetadatasentinel",
        "promptmetadatasentinel",
        "errormetadatasentinel",
        "tracemetadatasentinel",
        "referencemetadatasentinel",
        "referencepayloadsentinel",
        "locatormetadatasentinel",
        "analytical_result",
        "created_at",
        "source_assertion",
    ):
        response = await search_lab.client.get(f"{BASE}/search", params={"q": query})
        assert response.status_code == 200
        assert response.json() == []


@pytest.mark.parametrize("status", ["queued", "running", "failed", "cancelled"])
async def test_historical_match_reports_latest_overall_job_status(
    search_lab: SearchLab, status: str
) -> None:
    historical = evidence_turn()
    latest = turn("This latest question is unrelated.")
    await add_history(search_lab, conversation("history"), (historical, latest))
    async with search_lab.database.sessions.begin() as session:
        job = await session.get(JobRow, latest.id)
        assert job is not None
        job.status = status

    response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"})

    assert response.status_code == 200
    hit = response.json()[0]
    assert (hit["turn_id"], hit["status"]) == (historical.id, status)


@pytest.mark.parametrize("status", ["queued", "running", "failed", "cancelled"])
async def test_unfinished_jobs_do_not_publish_answer_text(
    search_lab: SearchLab, status: str
) -> None:
    run = evidence_turn()
    await add_history(search_lab, conversation("unfinished"), (run,))
    async with search_lab.database.sessions.begin() as session:
        job = await session.get(JobRow, run.id)
        assert job is not None
        job.status = status

    response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"})

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("query", ["", "   ", "\t\n"])
async def test_empty_query_returns_title_snippets_and_latest_status(
    search_lab: SearchLab, query: str
) -> None:
    await add_history(search_lab, conversation("empty"))
    await add_history(
        search_lab,
        conversation("history"),
        (evidence_turn(), turn().model_copy(update={"status": "failed"})),
    )

    response = await search_lab.client.get(f"{BASE}/search", params={"q": query})

    assert response.status_code == 200
    results = {hit["conversation"]["id"]: hit for hit in response.json()}
    assert results["empty"]["status"] is None
    assert results["history"]["status"] == "failed"
    assert all(
        hit["snippet"] == hit["conversation"]["title"]
        and hit["matched_field"] == "title"
        and hit["turn_id"] is None
        for hit in results.values()
    )


async def test_empty_query_obeys_the_existing_hundred_conversation_limit(
    search_lab: SearchLab,
) -> None:
    for index in range(101):
        timestamp = (datetime.fromisoformat(TIMESTAMP) + timedelta(minutes=index)).isoformat()
        await add_history(
            search_lab,
            conversation(f"chat-{index}").model_copy(update={"updated_at": timestamp}),
        )

    response = await search_lab.client.get(f"{BASE}/search")

    assert response.status_code == 200
    assert len(response.json()) == 100
    assert [hit["conversation"] for hit in response.json()] == (
        await search_lab.client.get(BASE)
    ).json()


@pytest.mark.parametrize("query", ["%", "_", ".*", "[a]", "\\", "' OR true --"])
async def test_search_treats_wildcards_and_operators_literally(
    search_lab: SearchLab, query: str
) -> None:
    await add_history(search_lab, conversation("literal", f"Contains {query} exactly"))
    await add_history(search_lab, conversation("ordinary", "Ordinary unrelated title"))

    response = await search_lab.client.get(f"{BASE}/search", params={"q": query})

    assert response.status_code == 200
    assert [hit["conversation"]["id"] for hit in response.json()] == ["literal"]


async def test_query_bound_is_two_hundred_characters(search_lab: SearchLab) -> None:
    accepted = await search_lab.client.get(f"{BASE}/search", params={"q": "a" * 200})
    rejected = await search_lab.client.get(f"{BASE}/search", params={"q": "a" * 201})

    assert accepted.status_code == 200
    assert rejected.status_code == 422


async def test_read_only_database_transaction_can_serve_search(search_lab: SearchLab) -> None:
    await add_history(search_lab, conversation("readonly"), (evidence_turn(),))
    database = Database(search_lab.settings)
    database.sessions.configure(
        bind=database.engine.execution_options(
            isolation_level="SERIALIZABLE", postgresql_readonly=True
        )
    )
    app = FastAPI()
    app.include_router(
        create_chat_router(database, search_lab.settings, personal_connection(search_lab.settings))
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1",
            headers=search_lab.client.headers,
        ) as client:
            response = await client.get(f"{BASE}/search", params={"q": "amber"})
        assert response.status_code == 200
        assert response.json()[0]["conversation"]["id"] == "readonly"
    finally:
        await database.close()
