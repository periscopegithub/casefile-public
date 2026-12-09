import pytest
from test_chat_context import RecordingInference
from test_objects import HYPOTHESES, scenario_evidence, scenario_ontology

from harbor.chat_context import ConversationContext
from harbor.investigation import evidence_excerpt, investigate
from harbor.schemas import Run, Workspace, WorkspaceMeta

pytestmark = pytest.mark.anyio


@pytest.fixture
def workspace() -> Workspace:
    evidence = scenario_evidence()
    return Workspace(
        meta=WorkspaceMeta(title="Operation Harbor Ledger"),
        evidence=evidence,
        hypotheses=list(HYPOTHESES),
        ontology=scenario_ontology(evidence),
    )


@pytest.fixture
def run() -> Run:
    return Run(
        id="e6-excerpt",
        question="What evidence about MANIFEST?",
        mode="evidence_search",
        status="queued",
        created_at="2026-09-22T00:00:00Z",
    )


@pytest.mark.parametrize(
    "prefix",
    ["", "貨運😀İ " * 400, "unrelated line\r\n" * 200],
    ids=["start", "unicode-middle", "multiline-middle"],
)
async def test_excerpt_contains_query_match_when_source_has_unrelated_tail(
    prefix: str, workspace: Workspace, run: Run
) -> None:
    # Given a matching passage before a long, unrelated tail.
    passage = "Before\r\n  Manifest\tquantity: 17  \r\nAfter"
    content = prefix + passage + "\n" + "unrelated tail\n" * 200
    source = workspace.evidence[0].model_copy(update={"content": content})
    scoped = workspace.model_copy(update={"evidence": [source]})
    inference = RecordingInference([])

    # When deterministic evidence search runs.
    completed = await investigate(scoped, run, inference)

    # Then the finding quotes the matching passage verbatim with its source locator.
    assert completed.result is not None
    citation = completed.result.findings[0].citations[0]
    assert passage in citation.quote
    assert citation.quote in content
    assert 0 < len(citation.quote) <= 1500
    assert citation.locator == source.locator
    assert citation.evidence_id == source.id
    assert completed.result.findings[0].statement == citation.quote
    assert inference.prompts == []


@pytest.mark.parametrize(
    "decoy",
    ["what evidence about", "manifestation", "manifest-v2"],
    ids=["stopwords", "partial-word", "partial-identifier"],
)
async def test_excerpt_uses_retrieval_terms_when_earlier_text_is_a_decoy(
    decoy: str, workspace: Workspace, run: Run
) -> None:
    # Given an earlier nonmatching token far from the actual query match.
    content = decoy + "\n" + "filler " * 400 + "Manifest: 17"
    source = workspace.evidence[0].model_copy(update={"content": content})
    scoped = workspace.model_copy(update={"evidence": [source]})

    # When deterministic search builds the citation.
    completed = await investigate(scoped, run, RecordingInference([]))

    # Then the excerpt includes the whole matched token, even at the source end.
    assert completed.result is not None
    quote = completed.result.findings[0].citations[0].quote
    assert "Manifest: 17" in quote
    assert quote in content
    assert len(quote) <= 1500


@pytest.mark.parametrize("question", ["manifest quantity", "quantity manifest"])
def test_excerpt_selects_earliest_match_when_query_terms_are_reordered(question: str) -> None:
    # Given two distant matches and neighboring context at the first match.
    content = "quantity: 17\r\nmanifest pending\n" + "filler " * 400 + "manifest: 18"

    # When selecting an excerpt.
    quote = evidence_excerpt(content, question)

    # Then source order breaks ties deterministically and nearby matches stay together.
    assert quote == content[:1500].strip()


@pytest.mark.parametrize("length", [1499, 1500, 1501])
def test_excerpt_obeys_character_limit_when_query_token_is_long(length: int) -> None:
    # Given a matched token around the citation length boundary.
    token = "x" * length
    content = "prefix\n" + token + "\nsuffix"

    # When selecting its excerpt.
    quote = evidence_excerpt(content, token)

    # Then the result is an exact bounded substring and retains every fitting token.
    assert quote in content
    assert 0 < len(quote) <= 1500
    assert token[:1500] in quote


@pytest.mark.parametrize("content", ["", " \r\n\t\u2003"])
def test_excerpt_is_empty_when_source_is_blank(content: str) -> None:
    # Given a blank source retrieved through context.
    question = "manifest"

    # When selecting its excerpt.
    quote = evidence_excerpt(content, question)

    # Then there is no fabricated or whitespace-only citation.
    assert quote == ""


@pytest.mark.parametrize("question", ["unmatched", "", "the and what"])
async def test_excerpt_is_nonblank_when_only_selected_context_retrieves_source(
    question: str, workspace: Workspace, run: Run
) -> None:
    # Given a context-only source with long leading and trailing whitespace.
    content = " \r\n\t" * 500 + "貨運😀\r\n  exact\tspacing" + "\u2003" * 2000
    source = workspace.evidence[0].model_copy(update={"content": content, "entity_ids": ["S001"]})
    scoped = workspace.model_copy(update={"evidence": [source]})
    inference = RecordingInference([])

    # When selected-object context supplies the otherwise unmatched source.
    completed = await investigate(
        scoped,
        run.model_copy(update={"question": question}),
        inference,
        ConversationContext(selected_ids=["S001"]),
    )

    # Then the finding preserves nonblank source text and the exact locator without AI.
    assert completed.result is not None and not completed.result.abstained
    citation = completed.result.findings[0].citations[0]
    assert citation.quote.strip()
    assert citation.quote in content
    assert len(citation.quote) <= 1500
    assert citation.locator == source.locator
    assert inference.prompts == []
