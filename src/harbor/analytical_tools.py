from collections.abc import Awaitable, Callable
from decimal import InvalidOperation
from typing import Final

from fastapi import HTTPException
from pydantic import JsonValue
from sqlalchemy import select

from harbor import object_sets, source_policy
from harbor.analytical_comparison import comparison_groups, summary_context, summary_references
from harbor.analytical_contracts import (
    AnalyticalToolCall,
    AnalyticalToolResult,
    EvidenceReference,
)
from harbor.analytical_references import (
    MAX_OUTPUT_BYTES as MAX_OUTPUT_BYTES,
)
from harbor.analytical_references import (
    PAGE_SIZE,
    UNAVAILABLE,
    evidence_reference,
    identify,
    published,
    source_reference,
    unavailable,
    verify_evidence,
)
from harbor.analytical_references import page as page
from harbor.analytical_search import ranked
from harbor.dataset_records import IngestionSession
from harbor.ontology_contracts import ObjectRecord, PropertyAssertion
from harbor.summary_contracts import Summary
from harbor.summary_rows import SummaryRow, SummaryRunRow

Page = tuple[list[AnalyticalToolResult], JsonValue]
ToolHandler = Callable[[IngestionSession, AnalyticalToolCall], Awaitable[Page]]


async def search_evidence(scope: IngestionSession, call: AnalyticalToolCall) -> Page:
    items: list[AnalyticalToolResult] = []
    for evidence, matched in ranked(scope.workspace.evidence, call.query):
        verify_evidence(scope, evidence)
        for start in range(0, len(evidence.content), 1500):
            quote = evidence.content[start : start + 1500]
            reference = identify(
                EvidenceReference(
                    id="",
                    evidence_id=evidence.id,
                    quote=quote,
                    locator=evidence.locator,
                )
            )
            items.append(
                AnalyticalToolResult(
                    data={
                        "evidence_id": evidence.id,
                        "title": evidence.title,
                        "quote": quote,
                        "locator": evidence.locator,
                        "character_start": start,
                        "character_end": start + len(quote),
                        "content_characters": len(evidence.content),
                        "quote_basis": "stored evidence text",
                        "matched_terms": list(matched),
                    },
                    references=(reference,),
                )
            )
    return items, None


async def object_records(
    scope: IngestionSession, object_id: str
) -> tuple[ObjectRecord, list[PropertyAssertion]] | None:
    visibility = await source_policy.visibility_for(scope.session, scope.user)
    found = await object_sets.object_neighbourhood(scope.session, visibility, object_id)
    return None if found is None else (found.object, found.assertions)


async def inspect_object(scope: IngestionSession, call: AnalyticalToolCall) -> Page:
    found = await object_records(scope, call.object_id) if call.object_id else None
    if found is None:
        raise unavailable()
    record, assertions = found
    refs = (evidence_reference(scope, record.source),) if record.source else ()
    items = [AnalyticalToolResult(data={"object": record.model_dump(mode="json")}, references=refs)]
    for assertion in assertions:
        items.append(
            AnalyticalToolResult(
                data={
                    "assertion": assertion.model_dump(mode="json"),
                },
                references=(evidence_reference(scope, assertion.source),)
                if assertion.source
                else (),
            )
        )
    return items, None


async def list_summaries(scope: IngestionSession, call: AnalyticalToolCall) -> Page:
    items: list[AnalyticalToolResult] = []
    rows = await scope.session.scalars(
        select(SummaryRunRow).order_by(SummaryRunRow.summary_id, SummaryRunRow.id)
    )
    for row in rows:
        try:
            run, definition = await published(
                scope,
                call.model_copy(
                    update={
                        "summary_id": row.summary_id,
                        "run_id": row.id,
                    }
                ),
            )
            summary_row = await scope.session.get(SummaryRow, run.summary_id)
            if summary_row is None:
                continue
            summary = Summary.model_validate_json(summary_row.payload_json)
        except (HTTPException, ValueError):
            continue
        items.append(
            AnalyticalToolResult(
                data={
                    "summary_id": run.summary_id,
                    "name": summary.name,
                    "run_id": run.id,
                    "definition_version": definition.version,
                    "input_revision_id": run.input_revision_id,
                    "group_by": list(definition.group_by),
                    "measures": [m.model_dump(mode="json") for m in definition.measures],
                    "published_at": run.reviewed_at,
                }
            )
        )
    return items, None


async def inspect_summary(scope: IngestionSession, call: AnalyticalToolCall) -> Page:
    run, definition = await published(scope, call)
    if run.result is None:
        raise unavailable()
    items: list[AnalyticalToolResult] = []
    for index, group in enumerate(run.result.groups):
        items.append(
            AnalyticalToolResult(
                data={
                    "summary_id": run.summary_id,
                    "run_id": run.id,
                    "group_index": index,
                    "input_rows": run.result.input_rows,
                    "group": group.model_dump(
                        mode="json",
                        exclude={
                            "source_ids": True,
                            "measures": {"__all__": {"source_ids"}},
                        },
                    ),
                },
                references=summary_references(run, definition, index),
            )
        )
    return items, summary_context(run, definition)


async def contributions(scope: IngestionSession, call: AnalyticalToolCall) -> Page:
    run, definition = await published(scope, call)
    if run.result is None:
        raise unavailable()
    if "group_index" not in call.model_fields_set or call.group_index >= len(run.result.groups):
        raise unavailable()
    group = run.result.groups[call.group_index]
    measure = next((m for m in group.measures if m.name == call.measure), None)
    if call.measure and measure is None:
        raise unavailable()
    ids = set(measure.source_ids if measure else group.source_ids)
    selected = [r for r in run.source_rows if r.source_id in ids]
    if len(selected) != len(ids) or len({r.source_id for r in selected}) != len(ids):
        raise unavailable()
    items: list[AnalyticalToolResult] = []
    for index, source in enumerate(sorted(selected, key=lambda r: r.source_id)):
        if not call.offset <= index < call.offset + PAGE_SIZE:
            items.append(AnalyticalToolResult(data=None))
            continue
        if (source.row_number, source.locator) != (
            source.source.row_number,
            source.source.locator,
        ):
            raise unavailable()
        refs = [await source_reference(scope, source.source, source.raw_values)]
        if source.reference_source is not None:
            refs.append(
                await source_reference(
                    scope,
                    source.reference_source,
                    source.reference_values,
                )
            )
        refs.extend(
            r
            for r in summary_references(run, definition, call.group_index)
            if not call.measure or getattr(r, "measure", None) == call.measure
        )
        items.append(
            AnalyticalToolResult(data=source.model_dump(mode="json"), references=tuple(refs))
        )
    return items, summary_context(run, definition)


async def compare_summaries(scope: IngestionSession, call: AnalyticalToolCall) -> Page:
    first = await published(scope, call)
    second = await published(scope, call.model_copy(update={"run_id": call.other_run_id}))
    items = comparison_groups(first, second, call.measure)
    return items, {
        "summary_id": call.summary_id,
        "earlier_run_id": first[0].id,
        "later_run_id": second[0].id,
    }


HANDLERS: Final[dict[str, ToolHandler]] = {
    "search_evidence": search_evidence,
    "inspect_object": inspect_object,
    "list_summaries": list_summaries,
    "inspect_summary": inspect_summary,
    "contributions": contributions,
    "compare_summaries": compare_summaries,
}


async def dispatch(
    scope: IngestionSession, call: AnalyticalToolCall, handler: ToolHandler | None = None
) -> AnalyticalToolResult:
    selected = handler or HANDLERS.get(call.tool)
    if selected is None:
        raise unavailable()
    items, context = await selected(scope, call)
    return page(items, call, context)


async def execute_tool(
    scope: IngestionSession, call: AnalyticalToolCall, handler: ToolHandler | None = None
) -> AnalyticalToolResult:
    try:
        with scope.session.no_autoflush:
            result = await dispatch(scope, call, handler)
            if len(result.model_dump_json().encode("utf-8")) > MAX_OUTPUT_BYTES:
                return AnalyticalToolResult(data={"error": "item_exceeds_output_limit"})
            return result
    except (HTTPException, ValueError, OSError, InvalidOperation):
        return AnalyticalToolResult(data={"error": "unavailable", "message": UNAVAILABLE})
