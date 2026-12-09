import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from harbor import org_store
from harbor.auth import Identity, Member, require_member
from harbor.chat_rows import ConversationRow
from harbor.dashboard_contracts import Dashboard
from harbor.dashboard_rows import DashboardRow
from harbor.database import EvidenceRow, JobRow
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_rows import DatasetRevisionRow, DatasetUploadRow
from harbor.import_rows import ImportBatchRow
from harbor.ontology_contracts import DisplayValue, LinkRecord, PropertyAssertion
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.org_rules import OrgTree, approval_decision
from harbor.schemas import Hypothesis, Note, Proposal, Run, Task, Workspace
from harbor.source_datasets import revision_visible
from harbor.source_policy import (
    ALLOW_ALL,
    Visibility,
    cited_evidence,
    hidden_history,
    import_sources,
    project_evidence,
    viewer_snapshot,
    visibility_for,
)
from harbor.stamping import ROOT_SOURCE
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import SummaryRun
from harbor.summary_visibility import run_readable
from harbor.viewer_contracts import ReadOnlyWorkspace, ViewerWorkspace

Filter = Callable[[Select[Any], Any], Select[Any]]
# Chat and admin-test jobs belong to their user alone, whatever the reader reads (D11).
OWNER_ONLY_JOBS: Final = ("chat", "admin_test")


@dataclass(frozen=True)
class Lineage:
    """What one reader can't see: evidence ids, and object and link ids; and who she is."""

    visibility: Visibility
    hidden_evidence: frozenset[str]
    hidden_records: frozenset[str]
    reader_id: str = ""
    member: Member | None = None
    tree: OrgTree | None = None

    def allows_evidence(self, ids: Iterable[str]) -> bool:
        return self.hidden_evidence.isdisjoint(ids)

    def allows_records(self, ids: Iterable[str | None]) -> bool:
        return self.hidden_records.isdisjoint(ids)

    def reads(self, source_id: str) -> bool:
        return self.visibility.reads(source_id or ROOT_SOURCE)


async def hidden_ids(session: AsyncSession, table: Any, visible: Filter) -> frozenset[str]:
    """The ids of the table's rows that the reader can't see, read in one statement."""
    shown = aliased(table)
    statement = select(table.id).where(table.id.not_in(visible(select(shown.id), shown)))
    return frozenset(await session.scalars(statement))


async def lineage(session: AsyncSession, visibility: Visibility, reader: Identity) -> Lineage:
    if visibility.readable is None:
        return Lineage(ALLOW_ALL, frozenset(), frozenset(), reader.id)
    member: Member | None
    if isinstance(reader, Member):
        member = reader
    else:
        try:
            member = await require_member(session, reader)
        except HTTPException:
            member = None
    objects = await hidden_ids(session, ObjectRow, visibility.objects)
    links = await hidden_ids(session, LinkRow, visibility.links)
    gone = await hidden_history(session, visibility.readable)
    return Lineage(
        visibility=visibility,
        hidden_evidence=await hidden_ids(session, EvidenceRow, visibility.evidence),
        hidden_records=objects | links | gone,
        reader_id=member.id if member is not None else reader.id,
        member=member,
        tree=await org_store.load_tree(session),
    )


def proposal_reads_all(proposal: Proposal, seen: Lineage) -> bool:
    """D9's read rule: the reader sees every record, source and evidence item it touches."""
    evidence = set(proposal.evidence_ids)
    records = {proposal.target_id, proposal.other_id, *proposal.parameters.values()}
    sources: set[str] = set()
    if proposal.citation is not None:
        evidence.add(proposal.citation.evidence_id)
    change = proposal.property_change
    if change is not None:
        evidence |= cited_evidence(change.assertion.model_dump(mode="json"))
        records.add(change.assertion.object_id)
        sources |= {change.assertion.data_source_id, change.object_name_source_id}
        if change.previous.present:
            sources.add(change.previous_source_id)
        if change.object_description:
            sources.add(change.object_description_source_id)
    changes = proposal.changes
    if changes is not None:
        evidence |= {o.source.evidence_id for o in changes.objects if o.source is not None}
        records |= {o.id for o in changes.objects}
        for link in [*changes.links, *changes.retire]:
            evidence |= set(link.evidence_ids)
            if link.source is not None:
                evidence.add(link.source.evidence_id)
            records |= {link.id, link.source_id, link.target_id}
        sources |= {link.data_source_id for link in changes.retire}
    # A source the proposal did not record counts as the root's, as for its property decision.
    return (
        seen.visibility.allows({source or ROOT_SOURCE for source in sources})
        and seen.allows_evidence(evidence)
        and seen.allows_records(records)
    )


def proposal_visible(proposal: Proposal, seen: Lineage) -> bool:
    """D11: the proposer, an eligible approver (D9 without its read rule), or a full reader."""
    if seen.visibility.readable is None:
        return True
    if seen.reader_id and proposal.proposed_by.casefold() == seen.reader_id.casefold():
        return True
    team_id = proposal.proposer_team_id or ROOT_SOURCE
    member, tree = seen.member, seen.tree
    if member is not None and member.team is not None and tree is not None:
        decision = approval_decision(
            tree, proposal.proposed_by, team_id, member.id, member.team.id, True
        )
        if decision.allowed:
            return True
    return seen.visibility.reads(team_id) and proposal_reads_all(proposal, seen)


def proven(record: PropertyAssertion | LinkRecord, hidden: frozenset[str]) -> dict[str, Any]:
    update: dict[str, Any] = {}
    if record.source is not None and record.source.evidence_id in hidden:
        update["source"] = None
    if "transformation" in record.metadata and not hidden.isdisjoint(
        cited_evidence(record.model_dump(mode="json"))
    ):
        update["metadata"] = {k: v for k, v in record.metadata.items() if k != "transformation"}
    return update


def proposal_view(proposal: Proposal, seen: Lineage) -> Proposal:
    """The proposed values alone, for an eligible approver who fails the read rule (D-37)."""
    evidence, records = seen.hidden_evidence, seen.hidden_records

    def blank(record_id: str) -> str:
        return "" if record_id in records else record_id

    update: dict[str, Any] = {
        "evidence_ids": [i for i in proposal.evidence_ids if i not in evidence],
        "target_id": blank(proposal.target_id),
        "other_id": blank(proposal.other_id),
        "parameters": {k: v for k, v in proposal.parameters.items() if v not in records},
    }
    if proposal.citation is not None and proposal.citation.evidence_id in evidence:
        update["citation"] = None
    change = proposal.property_change
    if change is not None:
        altered: dict[str, Any] = {}
        if not seen.reads(change.object_name_source_id):
            altered |= {"object_name": "", "object_name_source_id": ""}
        if not seen.reads(change.object_description_source_id):
            altered |= {"object_description": "", "object_description_source_id": ""}
        if change.previous.present and not seen.reads(change.previous_source_id):
            altered |= {"previous": DisplayValue(present=False), "previous_source_id": ""}
        selected = change.assertion
        if seen.reads(selected.data_source_id):
            assertion = selected.model_copy(
                update={**proven(selected, evidence), "object_id": blank(selected.object_id)}
            )
        else:
            assertion = PropertyAssertion(
                id="",
                object_id=blank(selected.object_id),
                property_name=selected.property_name,
                value=None,
            )
            update["property_selection"] = None
        update["property_change"] = change.model_copy(update={**altered, "assertion": assertion})
    changes = proposal.changes
    if changes is not None:
        objects = [
            o.model_copy(update={"source": None})
            if o.source is not None and o.source.evidence_id in evidence
            else o
            for o in changes.objects
        ]
        links = [
            link.model_copy(
                update={
                    **proven(link, evidence),
                    "evidence_ids": [i for i in link.evidence_ids if i not in evidence],
                    "source_id": blank(link.source_id),
                    "target_id": blank(link.target_id),
                }
            )
            for link in changes.links
        ]
        retire = [
            link
            for link in changes.retire
            if link.id not in records and seen.reads(link.data_source_id)
        ]
        update["changes"] = changes.model_copy(
            update={"objects": objects, "links": links, "retire": retire}
        )
    return proposal.model_copy(update=update)


def shown_proposal(proposal: Proposal, seen: Lineage) -> Proposal | None:
    """What one listing shows of a proposal: nothing, the proposed values only, or all of it."""
    if not proposal_visible(proposal, seen):
        return None
    if proposal_reads_all(proposal, seen):
        return proposal
    return proposal_view(proposal, seen)


def note_visible(note: Note, seen: Lineage) -> bool:
    return seen.reads(note.data_source_id)


def task_visible(task: Task, seen: Lineage) -> bool:
    return seen.reads(task.data_source_id)


def hypothesis_view(hypothesis: Hypothesis, seen: Lineage) -> Hypothesis | None:
    if not seen.reads(hypothesis.data_source_id):
        return None
    hidden = seen.hidden_evidence
    return hypothesis.model_copy(
        update={
            "supporting": [i for i in hypothesis.supporting if i not in hidden],
            "contradicting": [i for i in hypothesis.contradicting if i not in hidden],
        }
    )


def run_visible(run: Run, seen: Lineage) -> bool:
    return seen.allows_evidence(cited_by(run))


def cited_by(run: Run) -> set[str]:
    cited = {i for step in run.steps for i in step.evidence_ids}
    if run.result is not None:
        cited |= {c.evidence_id for f in run.result.findings for c in f.citations}
    return cited


async def owner_only_targets(session: AsyncSession, targets: set[str], reader_id: str) -> set[str]:
    if not targets:
        return set()
    statement = select(ConversationRow.id).where(
        ConversationRow.id.in_(targets), ConversationRow.user_id != reader_id
    )
    statement = statement.union_all(
        select(JobRow.id).where(
            JobRow.id.in_(targets),
            JobRow.kind.in_(OWNER_ONLY_JOBS),
            JobRow.user_id != reader_id,
        )
    )
    return set(await session.scalars(statement))


async def hidden_dashboards(
    session: AsyncSession, visibility: Visibility, targets: set[str]
) -> set[str]:
    """Dashboard targets (`id` or `id:version`) whose dashboard's Team the reader can't read."""
    keys = {t.rpartition(":")[0] for t in targets if ":" in t} | targets
    hidden: set[str] = set()
    for row in await session.scalars(select(DashboardRow).where(DashboardRow.id.in_(keys))):
        try:
            dashboard = Dashboard.model_validate_json(row.payload_json)
        except ValidationError:
            hidden.add(row.id)
            continue
        if not visibility.reads(dashboard.data_source_id or ROOT_SOURCE):
            hidden.add(row.id)
    return {t for t in targets if t in hidden or (":" in t and t.rpartition(":")[0] in hidden)}


async def hidden_audit_targets(
    session: AsyncSession, visibility: Visibility, targets: set[str], *, reader_id: str = ""
) -> set[str]:
    """Audit targets the reader may not see, beyond the workspace's own families (D-6)."""
    if not targets:
        return set()
    hidden = await owner_only_targets(session, targets, reader_id)
    if visibility.readable is None:
        return hidden
    uploads = select(DatasetUploadRow.id).where(DatasetUploadRow.id.in_(targets))
    hidden |= set(await session.scalars(uploads)) - set(
        await session.scalars(visibility.uploads(uploads))
    )
    for row in await session.scalars(
        select(DatasetRevisionRow).where(DatasetRevisionRow.id.in_(targets))
    ):
        try:
            revision = DatasetRevision.model_validate_json(row.payload_json)
        except ValidationError:
            hidden.add(row.id)
            continue
        if not await revision_visible(session, visibility, revision):
            hidden.add(row.id)
    for row in await session.scalars(select(SummaryRunRow).where(SummaryRunRow.id.in_(targets))):
        try:
            run = SummaryRun.model_validate_json(row.payload_json)
        except ValidationError:
            hidden.add(row.id)
            continue
        if not await run_readable(session, visibility, run):
            hidden.add(row.id)
    for batch in await session.scalars(
        select(ImportBatchRow).where(ImportBatchRow.id.in_(targets))
    ):
        if not visibility.allows(await import_sources(session, batch)):
            hidden.add(batch.id)
    hidden |= await hidden_dashboards(session, visibility, targets)
    jobs = list(
        await session.scalars(
            select(JobRow).where(JobRow.id.in_(targets), JobRow.kind.not_in(OWNER_ONLY_JOBS))
        )
    )
    shown = {row.id for row in await visible_jobs(session, visibility, jobs)}
    hidden |= {row.id for row in jobs} - shown
    return hidden


def payload_id(row: JobRow) -> str | None:
    try:
        value = json.loads(row.payload_json)
    except ValueError:
        return None
    found = value.get("id") if isinstance(value, dict) else None
    return found if isinstance(found, str) else None


async def visible_jobs(
    session: AsyncSession, visibility: Visibility, rows: Sequence[JobRow]
) -> list[JobRow]:
    """Jobs the reader may list: each follows the stored subject it works on (D-8)."""
    listed = [row for row in rows if row.kind not in OWNER_ONLY_JOBS]
    if visibility.readable is None:
        return listed
    shown: set[str] = set()
    summaries = {row.id for row in listed if row.kind == "summary_preview"}
    if summaries:
        for run_row in await session.scalars(
            select(SummaryRunRow).where(SummaryRunRow.id.in_(summaries))
        ):
            try:
                run = SummaryRun.model_validate_json(run_row.payload_json)
            except ValidationError:
                continue
            if await run_readable(session, visibility, run):
                shown.add(run_row.id)
    previews = {
        row.id: subject
        for row in listed
        if row.kind == "dataset_preview" and (subject := payload_id(row)) is not None
    }
    if previews:
        readable: set[str] = set()
        for revision_row in await session.scalars(
            select(DatasetRevisionRow).where(DatasetRevisionRow.id.in_(set(previews.values())))
        ):
            try:
                revision = DatasetRevision.model_validate_json(revision_row.payload_json)
            except ValidationError:
                continue
            if await revision_visible(session, visibility, revision):
                readable.add(revision_row.id)
        shown |= {job for job, subject in previews.items() if subject in readable}
    runs: dict[str, set[str]] = {}
    for row in listed:
        if row.kind != "investigate":
            continue
        try:
            runs[row.id] = cited_by(Run.model_validate_json(row.payload_json))
        except ValidationError:
            continue
    if runs:
        cited = set().union(*runs.values())
        sources = dict(
            (
                await session.execute(
                    select(EvidenceRow.id, EvidenceRow.data_source_id).where(
                        EvidenceRow.id.in_(cited)
                    )
                )
            )
            .tuples()
            .all()
        )
        shown |= {
            job
            for job, ids in runs.items()
            if all(visibility.reads(sources[i]) for i in ids if i in sources)
        }
    judged = {"summary_preview", "dataset_preview", "investigate"}
    return [row for row in listed if row.kind not in judged or row.id in shown]


def own_impact(proposal: Proposal, user_id: str) -> Proposal:
    """The impact stored at proposal counts what the proposer could see; only they read it."""
    changes = proposal.changes
    change = changes.type_change if changes else None
    if changes is None or change is None or change.impact_at_proposal is None:
        return proposal
    if proposal.proposed_by == user_id:
        return proposal
    changes = changes.model_copy(
        update={"type_change": change.model_copy(update={"impact_at_proposal": None})}
    )
    return proposal.model_copy(update={"changes": changes})


async def project(
    session: AsyncSession, workspace: Workspace, visibility: Visibility, reader: Identity
) -> Workspace | ViewerWorkspace:
    """What one member may read of the workspace. A reader of every source gets it unchanged,
    apart from audit events about someone else's conversations and chat jobs (D-6)."""
    targets = {e.target_id for e in workspace.audit}
    if visibility.readable is None:
        others = await owner_only_targets(session, targets, reader.id)
        if not others:
            return workspace
        audit = [e for e in workspace.audit if e.target_id not in others]
        return workspace.model_copy(update={"audit": audit})
    seen = await lineage(session, visibility, reader)
    snapshot = await viewer_snapshot(session, visibility)
    hypotheses = [h for x in workspace.hypotheses if (h := hypothesis_view(x, seen)) is not None]
    proposals = [
        own_impact(shown, reader.id)
        for p in workspace.proposals
        if (shown := shown_proposal(p, seen)) is not None
    ]
    runs = [r for r in workspace.runs if run_visible(r, seen)]
    tasks = [t for t in workspace.tasks if task_visible(t, seen)]
    notes = [n for n in workspace.notes if note_visible(n, seen)]
    withheld = (
        {p.id for p in workspace.proposals} - {p.id for p in proposals}
        | {r.id for r in workspace.runs} - {r.id for r in runs}
        | {t.id for t in workspace.tasks} - {t.id for t in tasks}
        | {n.id for n in workspace.notes} - {n.id for n in notes}
        | {h.id for h in workspace.hypotheses} - {h.id for h in hypotheses}
    )
    elsewhere = await hidden_audit_targets(session, visibility, targets, reader_id=seen.reader_id)
    hidden = withheld | elsewhere | seen.hidden_evidence | seen.hidden_records
    return ViewerWorkspace(
        meta=workspace.meta,
        evidence=await project_evidence(session, visibility, workspace.evidence),
        hypotheses=hypotheses,
        ontology=snapshot if workspace.ontology is not None else None,
        tasks=tasks,
        proposals=proposals,
        runs=runs,
        notes=notes,
        audit=[e for e in workspace.audit if e.target_id not in hidden],
        merges={
            other: target
            for other, target in workspace.merges.items()
            if seen.hidden_records.isdisjoint({other, target})
        },
    )


async def assistant_scope(session: AsyncSession, workspace: Workspace, user_id: str) -> Workspace:
    """The workspace as the assistant may read it for this member, re-read on every call."""
    reader = Identity(id=user_id)
    visibility = await visibility_for(session, reader)
    seen = await project(session, workspace, visibility, reader)
    if not isinstance(seen, ViewerWorkspace):
        return seen
    return ReadOnlyWorkspace.model_validate(seen.model_dump())
