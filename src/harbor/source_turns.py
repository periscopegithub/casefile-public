import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from harbor.analytical_contracts import (
    AnalyticalReference,
    AnalyticalResult,
    AnalyticalTrace,
    ComparisonReference,
    EvidenceReference,
    SourceReference,
    SummaryReference,
)
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.assistant.ui_actions import step_records
from harbor.database import EvidenceRow
from harbor.dataset_rows import DatasetRevisionRow, DatasetUploadRow
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.schemas import Run
from harbor.source_policy import ALLOW_ALL, Visibility, hidden_history
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import SummaryRun
from harbor.summary_visibility import run_readable

MARKER: Final = re.compile(r"\[\[([^\[\]]+)\]\]")
HIDDEN_TURN_NOTICE: Final = "This turn is no longer available."
GRAPH_TOOLS: Final = frozenset({"analyze_path", "compare_objects", "suggest_graph_view"})


def cited_reference_ids(answer: AnalyticalResult) -> set[str]:
    """What an answer cites: claim reference_ids and inline [[id]]s in any of its texts.

    For reference ids, this matches how the web numbers citations (`citedReferences`).
    """
    texts = [answer.interpretation, *(c.interpretation for c in answer.claims), *answer.limitations]
    named = {i for text in texts for i in MARKER.findall(text)}
    return named | {i for claim in answer.claims for i in claim.reference_ids}


# Each set holds the stored records of one kind that the reader can't see.
@dataclass(frozen=True)
class TurnLineage:
    visibility: Visibility
    evidence: frozenset[str]
    uploads: frozenset[str]
    revisions: Mapping[str, str]
    runs: frozenset[str]
    records: frozenset[str]

    def allows(
        self,
        run: Run,
        retrieved: Iterable[str] | None,
        selected: Iterable[str] = (),
        traced: Iterable[str] = (),
    ) -> bool:
        """A turn is hidden while any record it refers to is one the reader can't see.

        Turns stored before schema 19 have no retrieval lineage and are judged by what they cite.
        """
        evidence = {*(retrieved or ()), *(i for step in run.steps for i in step.evidence_ids)}
        if run.result is not None:
            evidence |= {c.evidence_id for f in run.result.findings for c in f.citations}
        if not self.evidence.isdisjoint(evidence):
            return False
        if not self.records.isdisjoint({*selected, *traced}):
            return False
        answer = run.analytical_result
        for step in answer.next_steps if answer is not None else ():
            named = step_records(step)
            if not self.records.isdisjoint(named.objects | named.links):
                return False
            if not self.evidence.isdisjoint(named.evidence):
                return False
        references = answer.references if answer is not None else ()
        return all(self.reference_allowed(reference) for reference in references)

    def reference_allowed(self, reference: AnalyticalReference) -> bool:
        match reference:
            case EvidenceReference():
                return reference.evidence_id not in self.evidence
            case SourceReference():
                return reference.upload_id not in self.uploads
            case SummaryReference():
                upload = self.revisions.get(reference.input_revision_id, "")
                return reference.run_id not in self.runs and upload not in self.uploads
            case ComparisonReference():
                return self.runs.isdisjoint({reference.earlier_run_id, reference.later_run_id})


async def unreadable(
    session: AsyncSession, table: Any, visible: Callable[[Select[Any], Any], Select[Any]]
) -> frozenset[str]:
    """The ids of the table's rows that the reader can't see, read in one statement."""
    shown = aliased(table)
    statement = select(table.id).where(table.id.not_in(visible(select(shown.id), shown)))
    return frozenset(await session.scalars(statement))


async def turn_lineage(session: AsyncSession, visibility: Visibility) -> TurnLineage | None:
    """None when the reader reads every source in use, so nothing needs judging."""
    if visibility is ALLOW_ALL or visibility.readable is None:
        return None
    revisions = await session.execute(select(DatasetRevisionRow.id, DatasetRevisionRow.upload_id))
    runs = {
        row.id
        for row in await session.scalars(select(SummaryRunRow))
        if not await run_readable(
            session, visibility, SummaryRun.model_validate_json(row.payload_json)
        )
    }
    objects = await unreadable(session, ObjectRow, visibility.objects)
    links = await unreadable(session, LinkRow, visibility.links)
    return TurnLineage(
        visibility,
        await unreadable(session, EvidenceRow, visibility.evidence),
        await unreadable(session, DatasetUploadRow, visibility.uploads),
        {revision: upload for revision, upload in revisions.tuples()},
        frozenset(runs),
        objects | links | await hidden_history(session, visibility.readable),
    )


def view_objects(trace: AnalyticalTrace) -> tuple[str, ...]:
    view = trace.view
    if view is None:
        return ()
    graph = view.graph
    highlight = graph.highlight if graph is not None else None
    return (
        *([view.focus_id] if view.focus_id is not None else []),
        *view.selection_ids,
        *(highlight.ids if highlight is not None else ()),
        *view.object_ids,
        *(graph.node_ids if graph is not None else ()),
    )


def graph_tool_objects(trace: AnalyticalTrace) -> frozenset[str]:
    """The object ids the trace's graph tool calls and its view name."""
    called = (
        i
        for step in trace.tools
        if step.call.tool in GRAPH_TOOLS
        for i in (step.call.object_id, step.call.other_object_id, *step.call.object_ids)
        if i
    )
    return frozenset((*called, *view_objects(trace)))


def trace_view_links(trace: AnalyticalTrace) -> frozenset[str]:
    view = trace.view
    if view is None or view.graph is None:
        return frozenset()
    return frozenset(view.graph.link_ids)


async def traced_objects(
    session: AsyncSession, job_ids: Collection[str]
) -> dict[str, frozenset[str]]:
    """Per personal job, the object and link ids its stored trace's tool calls and view name."""
    if not job_ids:
        return {}
    rows = await session.execute(
        select(AnalyticalTraceRow.run_id, AnalyticalTraceRow.payload_json).where(
            AnalyticalTraceRow.run_id.in_(sorted(set(job_ids)))
        )
    )
    found: dict[str, frozenset[str]] = {}
    for run_id, payload in rows.tuples():
        try:
            trace = AnalyticalTrace.model_validate_json(payload)
            found[run_id] = graph_tool_objects(trace) | trace_view_links(trace)
        except ValidationError:
            continue
    return found


def viewed(
    traced: Mapping[str, Collection[str]], turn_id: str, view_ids: list[str] | None
) -> tuple[str, ...]:
    """The ids a turn's trace and its view name; a turn of any mode hides with its view."""
    return (*traced.get(turn_id, ()), *(view_ids or ()))


def trace_allowed(seen: TurnLineage, trace: AnalyticalTrace) -> bool:
    """Trace reference ids are opaque hashes, so under a source policy a trace fails closed.

    Upload rows (`source:` ids) cannot be re-checked; summary runs are judged by their sources.
    """
    if any(i.startswith("source:") for step in trace.tools for i in step.reference_ids):
        return False
    named = {r.run_id for r in trace.context.runs} | {
        i for step in trace.tools for i in (step.call.run_id, step.call.other_run_id) if i
    }
    return seen.runs.isdisjoint(named)


async def trace_objects_visible(
    session: AsyncSession, visibility: Visibility, trace: AnalyticalTrace
) -> bool:
    """Every object and link that graph tool calls and the view name is visible; an id that
    no longer exists is not.

    Older tools that name an object cite its source, so a hidden object already hides them.
    """
    ids = sorted(graph_tool_objects(trace))
    if ids:
        statement = select(ObjectRow.id).where(ObjectRow.id.in_(ids))
        found = set(await session.scalars(visibility.objects(statement, ObjectRow)))
        if found != set(ids):
            return False
    links = sorted(trace_view_links(trace))
    if links:
        statement = select(LinkRow.id).where(LinkRow.id.in_(links))
        found = set(await session.scalars(visibility.links(statement, LinkRow)))
        if found != set(links):
            return False
    return True


def retrieved_ids(run: Run) -> list[str]:
    """Every evidence id that entered the turn's context: retrieval steps and citations."""
    ids = [i for step in run.steps for i in step.evidence_ids]
    if run.result is not None:
        ids += [c.evidence_id for f in run.result.findings for c in f.citations]
    return list(dict.fromkeys(ids))
