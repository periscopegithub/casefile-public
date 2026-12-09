import json
import re
from typing import Final

import anyio

from harbor.chat_context import CONTEXT_INSTRUCTIONS, ConversationContext
from harbor.graph_adapter import inspect_graph
from harbor.inference import Inference, InferenceUnavailable, RetrievalPlan
from harbor.retrieval import select_evidence
from harbor.schemas import (
    Citation,
    Evidence,
    Finding,
    Investigation,
    Run,
    ToolStep,
    Workspace,
    graph_entities,
)

MAX_EXCERPT_CHARS: Final = 1500


def evidence_excerpt(content: str, question: str) -> str:
    stopwords = set(
        (
            "the and what which show with this that from have does were case evidence about these"
        ).split()
    )
    terms = set(re.findall(r"[a-z0-9-]{3,}", question.lower())) - stopwords
    match = next(
        (
            token
            for token in re.finditer(r"[a-z0-9-]+", content, re.IGNORECASE | re.ASCII)
            if token.group().lower() in terms
        ),
        None,
    )
    anchor = match if match is not None else re.search(r"\S", content)
    if anchor is None:
        return ""
    padding = max(0, (MAX_EXCERPT_CHARS - (anchor.end() - anchor.start())) // 2)
    start = min(max(0, anchor.start() - padding), max(0, len(content) - MAX_EXCERPT_CHARS))
    return content[start : start + MAX_EXCERPT_CHARS].strip()


def verify_citations(result: Investigation, evidence: list[Evidence]) -> None:
    allowed = {item.id: item for item in evidence}
    if not result.findings and not result.abstained:
        raise InferenceUnavailable("Answer must contain cited findings or explicitly abstain")
    for finding in result.findings:
        if not finding.citations:
            raise InferenceUnavailable("Uncited finding rejected")
        for citation in finding.citations:
            source = allowed.get(citation.evidence_id)
            if source is None or not citation.quote.strip() or citation.quote not in source.content:
                raise InferenceUnavailable("Fabricated or out-of-context source reference rejected")
            if citation.locator != source.locator:
                raise InferenceUnavailable("Incorrect source location rejected")


async def investigate(
    workspace: Workspace,
    run: Run,
    inference: Inference | None,
    context: ConversationContext | None = None,
) -> Run:
    conversation = context.prepare(workspace) if context is not None else None
    context_json = conversation.to_json() if conversation is not None else "null"
    context_payload = {"conversation_context": conversation.model_dump()} if conversation else {}
    selected = (
        conversation.retrieve(workspace, run.question)
        if conversation is not None
        else select_evidence(workspace, run.question)
    )
    steps = []
    if conversation is not None:
        steps.append(
            ToolStep(
                tool="conversation_context",
                summary=f"Untrusted context: {len(conversation.history)} prior completed turns, "
                f"{len(conversation.selected_entities)} selected objects, "
                f"{len(context_json)} characters. "
                "Used for follow-up resolution only; not evidence.",
            )
        )
    steps.append(
        ToolStep(
            tool="evidence_search",
            summary="Bounded lexical evidence retrieval",
            evidence_ids=[e.id for e in selected],
        )
    )
    match run.mode:
        case "evidence_search":
            findings = []
            for item in selected:
                excerpt = evidence_excerpt(item.content, run.question)
                if not excerpt:
                    continue
                findings.append(
                    Finding(
                        statement=excerpt,
                        kind="source_assertion",
                        citations=[
                            Citation(
                                evidence_id=item.id,
                                quote=excerpt,
                                locator=item.locator,
                            )
                        ],
                    )
                )
                if len(findings) == 6:
                    break
            result = Investigation(
                summary=(
                    "Deterministic evidence search. No AI inference or investigative conclusion."
                    if findings
                    else "No matching nonblank source excerpts found. No AI inference performed."
                ),
                findings=findings,
                alternatives=[],
                gaps=["These excerpts require human interpretation."],
                next_steps=[],
                abstained=not findings,
            )
        case "live":
            if inference is None:
                raise InferenceUnavailable("Hosted Live AI is not part of this assistant profile")
            inventory = [{"id": e.id, "name": e.name} for e in graph_entities(workspace.ontology)]
            plan = await inference.generate(
                "Plan up to three targeted evidence searches and at most five graph entities. "
                "Seek alternative explanations. "
                + (CONTEXT_INSTRUCTIONS if conversation is not None else "")
                + json.dumps(
                    {
                        "question": run.question,
                        "entities": inventory,
                        **context_payload,
                    },
                    ensure_ascii=False,
                ),
                RetrievalPlan,
            )
            allowed_entities = {entity.id for entity in graph_entities(workspace.ontology)}
            if any(entity_id not in allowed_entities for entity_id in plan.entity_ids):
                raise InferenceUnavailable("Unknown planner object in retrieval plan")
            selected_ids = (
                [entity.id for entity in conversation.selected_entities]
                if conversation is not None
                else []
            )
            graph_ids = list(dict.fromkeys(selected_ids + plan.entity_ids))[:5]
            expanded = {item.id: item for item in selected}
            for query in plan.queries:
                hits = select_evidence(workspace, query)
                expanded.update({item.id: item for item in hits})
                steps.append(
                    ToolStep(
                        tool="evidence_search", summary=query, evidence_ids=[e.id for e in hits]
                    )
                )
            graph_step = await anyio.to_thread.run_sync(inspect_graph, workspace, graph_ids)
            steps.append(graph_step)
            for item in workspace.evidence:
                if item.id in graph_step.evidence_ids:
                    expanded[item.id] = item
            selected = list(expanded.values())[:30]
            timeline = sorted(selected, key=lambda item: (item.occurred_at, item.id))
            steps.append(
                ToolStep(
                    tool="timeline",
                    summary="Chronological ordering of retrieved evidence",
                    evidence_ids=[e.id for e in timeline],
                )
            )
            result = await inference.generate(
                "Answer the question using only these sources. Each finding needs a verbatim quote "
                "and the exact provided locator. Explain alternatives, contradictions, gaps and "
                "exculpatory evidence. Abstain when unsupported. "
                "Proposed next steps are suggestions "
                "only; you have no write tools. "
                + (CONTEXT_INSTRUCTIONS if conversation is not None else "")
                + json.dumps(
                    {
                        "question": run.question,
                        "evidence": [e.model_dump() for e in timeline],
                        **context_payload,
                    },
                    ensure_ascii=False,
                ),
                Investigation,
            )
        case "personal":
            raise InferenceUnavailable("Personal analytical turns require the dedicated worker")
    verify_citations(result, selected)
    return run.model_copy(
        update={
            "status": "completed",
            "result": result,
            "steps": steps,
            "error": None,
            "prompt_version": "chat-investigator-v1" if context is not None else run.prompt_version,
        }
    )
