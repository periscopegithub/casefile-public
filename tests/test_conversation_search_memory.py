import tracemalloc
from uuid import uuid4

import pytest
from test_conversation_search_support import (
    BASE,
    SearchLab,
    add_history,
    conversation,
    personal_turn,
)

from harbor.analytical_contracts import AnalyticalResult, EvidenceReference

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_conversation_search_support"]


async def test_search_memory_does_not_retain_full_history_reference_payloads(
    search_lab: SearchLab,
) -> None:
    base = personal_turn()
    assert base.analytical_result is not None
    references = tuple(
        EvidenceReference(
            id=f"reference-{index}", evidence_id="synthetic", quote="q" * 1400, locator="line"
        )
        for index in range(96)
    )
    answer = AnalyticalResult(
        **base.analytical_result.model_dump(exclude={"references"}),
        references=references,
    )
    for index in range(2):
        turns = tuple(
            base.model_copy(update={"id": str(uuid4()), "analytical_result": answer})
            for _ in range(50)
        )
        await add_history(search_lab, conversation(f"large-{index}"), turns)

    tracemalloc.start()
    try:
        response = await search_lab.client.get(f"{BASE}/search", params={"q": "cedar"})
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert response.status_code == 200
    assert len(response.json()) == 2
    print(f"Search peak traced memory: {peak:,} bytes")
    assert peak < 12 * 1024 * 1024, f"Search retained {peak:,} bytes for two result snippets"
