import re
from datetime import date
from typing import Final

from pydantic import JsonValue
from sqlalchemy import select

from harbor import source_policy
from harbor.analytical_contracts import AnalyticalToolCall, AnalyticalToolResult, EvidenceReference
from harbor.analytical_references import identify, verify_evidence
from harbor.assistant.seams import PROMPT, TOOLS, ToolDefinition
from harbor.dataset_records import IngestionSession
from harbor.ontology_rows import ObjectRow
from harbor.plugins import Config, Plugin, PluginContext
from harbor.source_policy import reader_name_sql

TOOL: Final = "case_timeline"
NAME: Final = "harbor/tool-case-timeline"
VERSION: Final = "case-timeline-v1"
QUOTE_CHARACTERS: Final = 1500
BOUND: Final = re.compile(r"\b(from|to):(\S*)")
WORD: Final = re.compile(r"[\w-]+")
GUIDANCE: Final = (
    "For when things happened, call case_timeline (the Timeline): it lists recorded events in "
    "date order, each with its evidence references. Narrow it with words in query (every word "
    "must appear in the event title or the names of involved objects), an object_id, or "
    "from:YYYY-MM-DD and to:YYYY-MM-DD in query. Dates you state must appear in a tool result "
    "or the cited evidence text, so cite each event's evidence references. "
)


def window(query: str) -> tuple[str, str, tuple[str, ...]] | str:
    bounds: dict[str, str] = {}
    for key, value in BOUND.findall(query):
        if key in bounds:
            return f"'{key}:' is given more than once"
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            return f"'{key}:{value[:40]}' is not a YYYY-MM-DD date"
        if parsed.isoformat() != value:
            return f"'{key}:{value[:40]}' is not a YYYY-MM-DD date"
        bounds[key] = value
    start, end = bounds.get("from", ""), bounds.get("to", "9999-12-31")
    if start > end:
        return "'from:' is after 'to:'"
    words = tuple(word.lower() for word in WORD.findall(BOUND.sub(" ", query)))
    return start, end, words


async def object_names(scope: IngestionSession, ids: set[str]) -> dict[str, str]:
    visibility = await source_policy.visibility_for(scope.session, scope.user)
    name = reader_name_sql(ObjectRow, visibility.readable)
    statement = select(ObjectRow.id, name).where(ObjectRow.id.in_(ids))
    rows = await scope.session.execute(visibility.objects(statement, ObjectRow))
    return {object_id: name for object_id, name in rows.tuples()}


async def case_timeline(
    scope: IngestionSession, call: AnalyticalToolCall
) -> tuple[list[AnalyticalToolResult], JsonValue]:
    parsed = window(call.query)
    if isinstance(parsed, str):
        return [], {"error": "invalid_query", "message": parsed}
    start, end, words = parsed
    # Each dated evidence record the reader may see is one event; an involved object is named
    # only when the reader can see it, and is left out otherwise.
    records = [item for item in scope.workspace.evidence if item.occurred_at]
    names = await object_names(scope, {i for item in records for i in item.entity_ids})
    items: list[AnalyticalToolResult] = []
    for item in sorted(records, key=lambda e: (e.occurred_at, e.id)):
        shown = [i for i in item.entity_ids if i in names]
        involved: list[JsonValue] = [names[i] for i in shown]
        text = " ".join([item.title, *map(str, involved), *shown]).lower()
        if not start <= item.occurred_at[:10] <= end:
            continue
        if call.object_id and call.object_id not in shown:
            continue
        if not all(word in text for word in words):
            continue
        verify_evidence(scope, item)
        reference = identify(
            EvidenceReference(
                id="",
                evidence_id=item.id,
                quote=item.content[:QUOTE_CHARACTERS],
                locator=item.locator,
            )
        )
        items.append(
            AnalyticalToolResult(
                data={
                    "event_id": item.id,
                    "occurred_at": item.occurred_at,
                    "title": item.title,
                    "evidence_ids": [item.id],
                    "involved": involved,
                },
                references=(reference,),
            )
        )
    return items, {"order": "occurred_at ascending", "from": start or None, "to": end}


def apply(ctx: PluginContext, config: Config) -> None:
    ctx.get(TOOLS).add(ToolDefinition(TOOL, VERSION, case_timeline, plugin=NAME))
    ctx.get(PROMPT).add(int(config.get("order", 1450)), GUIDANCE)


PLUGIN = Plugin(
    name=NAME,
    role="tool",
    description="Timeline: events in date order with their evidence, filterable by words, "
    "object and date range.",
    apply=apply,
    requires=(TOOLS.name, PROMPT.name),
    version=VERSION,
)
