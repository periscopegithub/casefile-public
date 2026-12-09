from pathlib import Path
from uuid import uuid4

import pytest
from qa_graph import load_qa_graph
from qa_scripted_provider import ScriptedConnection
from test_organisation_ai import INVESTIGATOR, grant, organisation, people, turn

from harbor.analytical_contracts import AnalyticalContext
from harbor.config import Settings
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
SCRIPTED = Path(__file__).parent / "qa_profiles" / "scripted.yml"
QUESTION = "QA:fixture_search Who owns account 001?"


def test_fixture_search_calls_search_evidence_once_with_the_question_words(
    tmp_path: Path,
) -> None:
    # Given the scripted QA provider.
    connection = ScriptedConnection(tmp_path, "local-developer", None)
    context = AnalyticalContext()
    offered = ("search_evidence", "inspect_object")

    # When it plans each model request of the scenario.
    first = connection.calls("fixture_search", 0, context, QUESTION, offered)
    second = connection.calls("fixture_search", 1, context, QUESTION, offered)
    bare = connection.calls("fixture_search", 0, context, "QA:fixture_search", offered)

    # Then only the first request searches, with the words after the scenario name.
    assert first == ['{"tool": "search_evidence", "query": "Who owns account 001?"}']
    assert second == []
    assert bare == []


async def test_a_fixture_search_turn_cites_the_top_evidence_hit(settings: Settings) -> None:
    # Given the QA graph fixture and the QA server's default scripted profile.
    config = organisation(settings, assistant_profile_patch=SCRIPTED)
    await load_qa_graph(config)
    async with people(config) as clients:
        await grant(config, INVESTIGATOR, "investigator")
        investigator = clients["investigator"]

        # When the investigator asks the scenario and the worker runs the turn.
        created = await investigator.post("/api/conversations", json={"title": "QA"})
        assert created.status_code == 201, created.text
        url = f"/api/conversations/{created.json()['id']}"
        body = {"question": QUESTION, "mode": "personal", "request_id": str(uuid4())}
        sent = await investigator.post(url + "/turns", json=body)
        assert sent.status_code == 202, sent.text
        await run_worker(config, once=True)
        run = await turn(investigator, url)
        traced = await investigator.get(url + f"/turns/{sent.json()['id']}/trace")

    # Then the turn searched the question's words once and completed.
    assert run["status"] == "completed", run
    assert traced.status_code == 200, traced.text
    steps = traced.json()["tools"]
    assert [(step["call"]["tool"], step["call"]["query"]) for step in steps] == [
        ("search_evidence", "Who owns account 001?")
    ]
    assert [step["outcome"] for step in steps] == ["completed"]
    # And its one claim cites the top hit: E2, the account opening record.
    result = run["analytical_result"]
    assert result["abstained"] is False
    [claim] = result["claims"]
    references = {reference["id"]: reference for reference in result["references"]}
    cited = [references[reference_id] for reference_id in claim["reference_ids"]]
    assert [reference["evidence_id"] for reference in cited] == ["E2"]
    assert cited[0]["quote"] == "Ada Lim owns account 001 at Harbour Bank."
