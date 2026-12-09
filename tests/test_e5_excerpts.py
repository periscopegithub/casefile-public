import pytest
from test_chat_context import RecordingInference
from test_objects import HYPOTHESES, scenario_evidence, scenario_ontology

from harbor.chat_context import ConversationContext
from harbor.investigation import investigate
from harbor.schemas import Run, Workspace, WorkspaceMeta

pytestmark = pytest.mark.anyio


def scenario() -> Workspace:
    evidence = scenario_evidence()
    return Workspace(
        meta=WorkspaceMeta(title="Operation Harbor Ledger"),
        evidence=evidence,
        hypotheses=list(HYPOTHESES),
        ontology=scenario_ontology(evidence),
    )


@pytest.mark.parametrize(
    "content",
    [
        "manifest " + "貨運😀" * 700,
        "manifest\r\n  exact  spacing\tkept  \r\n\t\r\n",
        "manifest\n" + " " * 1600 + "visible source text",
        "manifest\n" + "x" * 1500,
        "manifest\n" + "x" * 1501,
        "manifest\nfirst\u2028last nonblank\u2029\t",
    ],
    ids=[
        "long-unicode",
        "trailing-blanks",
        "long-indentation",
        "limit",
        "over-limit",
        "separators",
    ],
)
async def test_excerpt_is_bounded_exact_and_deterministic(content: str) -> None:
    # Given a source with an oversized or blank final line and its original locator.
    workspace = scenario()
    source = workspace.evidence[0].model_copy(update={"content": content})
    workspace = workspace.model_copy(update={"evidence": [source]})
    run = Run(
        id="e5",
        question="manifest",
        mode="evidence_search",
        status="queued",
        created_at="2026-09-22T00:00:00Z",
    )
    inference = RecordingInference([])
    # When deterministic search runs twice.
    first = await investigate(workspace, run, inference)
    second = await investigate(workspace, run, inference)
    # Then both results contain only a bounded, nonblank, verbatim source excerpt.
    assert first == second
    assert first.status == "completed" and first.result is not None
    assert not first.result.abstained
    assert len(first.result.findings) == 1
    finding = first.result.findings[0]
    citation = finding.citations[0]
    assert 0 < len(citation.quote) <= 1500
    assert citation.quote.strip() and citation.quote in content
    assert citation.locator == source.locator
    assert citation.evidence_id == source.id
    assert finding.statement == citation.quote
    assert finding.kind == "source_assertion"
    assert inference.prompts == []


@pytest.mark.parametrize("contents", [[""], [" \r\n\t\u2003"], [], [""] * 6 + ["usable"]])
async def test_blank_sources_are_skipped_before_the_finding_limit(contents: list[str]) -> None:
    # Given selected-object retrieval, which can include sources with blank content.
    workspace = scenario()
    sources = [
        workspace.evidence[0].model_copy(
            update={
                "id": f"blank-{index}",
                "content": content,
                "entity_ids": ["S001"],
            }
        )
        for index, content in enumerate(contents)
    ]
    workspace = workspace.model_copy(update={"evidence": sources})
    run = Run(
        id="e5",
        question="unmatched",
        mode="evidence_search",
        status="queued",
        created_at="2026-09-22T00:00:00Z",
    )
    inference = RecordingInference([])
    # When search retrieves the selected object's sources.
    completed = await investigate(
        workspace,
        run,
        inference,
        ConversationContext(selected_ids=["S001"]),
    )
    # Then blanks cannot fail the run or crowd out usable excerpts.
    assert completed.status == "completed" and completed.result is not None
    expected = [s for s in sources if s.content.strip()]
    assert [f.citations[0].evidence_id for f in completed.result.findings] == [
        s.id for s in expected
    ]
    assert completed.result.abstained == (not expected)
    if not expected:
        assert completed.result.summary.startswith("No matching nonblank source excerpts")
        assert completed.result.next_steps == []
    assert inference.prompts == []
