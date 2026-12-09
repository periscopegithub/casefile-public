import logging

import pytest
from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session
from test_conversation_search_support import (
    BASE,
    SearchLab,
    add_history,
    conversation,
    evidence_turn,
    turn,
)

from harbor.database import JobRow

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_conversation_search_support"]


async def test_search_batches_turns_without_losing_a_match_after_two_batches(
    search_lab: SearchLab,
) -> None:
    # Given an answer older than two batches of unrelated turns.
    oldest = evidence_turn()
    await add_history(
        search_lab,
        conversation("batched-history"),
        (oldest, *(turn("Unrelated question") for _ in range(400))),
    )
    batch_sizes: list[int] = []

    def record_stream_batch(state: ORMExecuteState) -> None:
        if state.execution_options.get("stream_results"):
            batch_sizes.append(state.execution_options.get("yield_per", 0))

    # When search streams the stored turns through the real database.
    event.listen(Session, "do_orm_execute", record_stream_batch)
    try:
        response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"})
    finally:
        event.remove(Session, "do_orm_execute", record_stream_batch)

    # Then rows are fetched in batches of 200 and the oldest matching answer survives.
    assert response.status_code == 200
    assert [hit["turn_id"] for hit in response.json()] == [oldest.id]
    assert batch_sizes == [200]


async def test_search_skips_and_counts_malformed_turns_without_logging_private_data(
    search_lab: SearchLab, caplog: pytest.LogCaptureFixture
) -> None:
    # Given four malformed legacy payloads, including one with multiple invalid fields.
    valid = evidence_turn()
    malformed = tuple(turn() for _ in range(4))
    await add_history(search_lab, conversation("private-history"), (valid, *malformed))
    payloads = (
        '{"question": {"private-question": "private-content"}, "mode": "legacy-mode"}',
        '{"mode": "evidence_search"}',
        '{"question": "private-question", "mode": "evidence_search", '
        '"result": {"summary": {"private-answer": "private-content"}}}',
        '{"question": "private-question", "mode": "personal", '
        '"analytical_result": {"limitations": [null]}}',
    )
    async with search_lab.database.sessions.begin() as session:
        for run, payload in zip(malformed, payloads, strict=True):
            job = await session.get(JobRow, run.id)
            assert job is not None
            job.payload_json = payload

    # When the normal endpoint searches across valid and malformed turns.
    with caplog.at_level(logging.WARNING, logger="harbor.conversation_search"):
        response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"})

    # Then the valid answer survives and only one count-only warning is emitted.
    assert response.status_code == 200
    assert [hit["turn_id"] for hit in response.json()] == [valid.id]
    records = [record for record in caplog.records if record.name == "harbor.conversation_search"]
    assert len(records) == 1
    record = records[0]
    assert record.levelno == logging.WARNING
    assert record.msg == "conversation_search.malformed_turns_skipped"
    assert record.args == ()
    assert record.exc_info is None
    standard_fields = logging.makeLogRecord({}).__dict__.keys() | {"message", "asctime"}
    assert {key: value for key, value in record.__dict__.items() if key not in standard_fields} == {
        "skipped_turns": 4
    }
    assert all(
        value not in caplog.text
        for value in (
            "amber",
            "private-history",
            "private-question",
            "private-answer",
            "private-content",
            "local-developer",
            "harbor-ledger",
            *(run.id for run in (valid, *malformed)),
        )
    )


@pytest.mark.parametrize("query", ["Shipment review", "cedar", "unmatched"])
async def test_malformed_personal_turn_still_requires_the_original_transport_gate(
    search_lab: SearchLab, query: str
) -> None:
    # Given a legacy personal turn with missing question text.
    malformed = turn()
    await add_history(search_lab, conversation("personal-history"), (malformed,))
    async with search_lab.database.sessions.begin() as session:
        job = await session.get(JobRow, malformed.id)
        assert job is not None
        job.payload_json = '{"mode": "personal"}'

    # When the endpoint is accessed from a disallowed origin.
    response = await search_lab.client.get(
        f"{BASE}/search",
        params={"q": query},
        headers={"Origin": "https://other.invalid"},
    )

    # Then malformed data cannot bypass personal authorization, even for title matches.
    assert response.status_code == 403
    assert "personal-history" not in response.text
