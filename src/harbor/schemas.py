from collections.abc import Collection
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from harbor.analytical_contracts import AnalyticalContext, AnalyticalResult
from harbor.ontology_contracts import (
    OntologySnapshot,
    PropertyChange,
    PropertySelection,
    ProposedChanges,
    SourceReference,
)
from harbor.personal_reasoning import ReasoningConfiguration


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class WorkspaceMeta(Contract):
    title: str
    description: str = ""
    synthetic: bool = True
    version: int = 1


class Entity(Contract):
    id: str
    name: str
    kind: str
    description: str = ""


class Evidence(Contract):
    id: str
    title: str
    kind: Literal["text", "csv", "pdf"]
    content: str
    occurred_at: str
    entity_ids: list[str] = Field(default_factory=list)
    sha256: str = ""
    file_sha256: str = ""
    version: int = 1
    locator: str = "lines 1-end"
    data_source_id: str = Field(default="", max_length=100, exclude_if=lambda v: not v)


class Link(Contract):
    id: str
    source: str
    target: str
    label: str
    evidence_ids: list[str]


class Hypothesis(Contract):
    id: str
    title: str
    statement: str
    supporting: list[str]
    contradicting: list[str]
    status: Literal["unreviewed", "under_review", "supported", "rejected"] = "unreviewed"
    data_source_id: str = Field(default="", max_length=100, exclude_if=lambda v: not v)


class Citation(Contract):
    evidence_id: str
    quote: str = Field(min_length=1, max_length=1500)
    locator: str


class Finding(Contract):
    statement: str
    kind: Literal["source_assertion", "hypothesis"]
    citations: list[Citation]


class Investigation(Contract):
    summary: str
    findings: list[Finding]
    alternatives: list[str]
    gaps: list[str]
    next_steps: list[str]
    abstained: bool = False


class ToolStep(Contract):
    tool: str
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)


class Run(Contract):
    id: str
    question: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    mode: Literal["live", "evidence_search", "personal"]
    created_at: str
    result: Investigation | None = None
    steps: list[ToolStep] = Field(default_factory=list)
    error: str | None = None
    model: str = ""
    prompt_version: str = "investigator-v1"
    attempts: int = 0
    analytical_context: AnalyticalContext | None = None
    analytical_result: AnalyticalResult | None = None
    reasoning: ReasoningConfiguration | None = None
    # The id the Organisation AI gates compare when it is not the job's user_id (pre-production:
    # the Supabase subject, while user_id is the staff id). Left out while unset, so payloads
    # stored before it, and every local one, keep their form.
    signed_id: str | None = Field(
        default=None, min_length=1, max_length=100, exclude_if=lambda value: value is None
    )


class Task(Contract):
    id: str
    title: str
    assigned_to: str
    status: Literal["open", "done"] = "open"
    version: int = 1
    data_source_id: str = Field(default="", max_length=100, exclude_if=lambda v: not v)


class ProposalOrigin(Contract):
    kind: Literal["trigger"] = "trigger"
    trigger_id: str
    trigger_version: int = Field(ge=1)
    firing_id: str
    on_behalf_of: str


class AssistantOrigin(Contract):
    kind: Literal["assistant"]
    conversation_id: str
    turn_id: str


class Proposal(Contract):
    id: str
    title: str
    action: str = Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")
    action_version: int = Field(default=1, ge=1)
    target_id: str = ""
    other_id: str = ""
    expected_version: int
    evidence_ids: list[str]
    status: Literal["pending", "approved", "rejected"] = "pending"
    proposed_by: str
    reviewed_by: str | None = None
    idempotency_key: str
    property_selection: PropertySelection | None = None
    property_change: PropertyChange | None = None
    parameters: dict[str, str] = Field(default_factory=dict)
    citation: SourceReference | None = None
    changes: ProposedChanges | None = None
    proposed_at: str | None = None
    reviewed_at: str | None = None
    origin: ProposalOrigin | AssistantOrigin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    proposer_team_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    source_date: date | None = Field(default=None, exclude_if=lambda value: value is None)


class Note(Contract):
    id: str
    body: str
    author: str
    created_at: str
    data_source_id: str = Field(default="", max_length=100, exclude_if=lambda v: not v)


class AuditEvent(Contract):
    id: str
    actor: str
    operation: str
    target_id: str
    created_at: str
    outcome: str


class Workspace(Contract):
    meta: WorkspaceMeta
    evidence: list[Evidence] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    ontology: OntologySnapshot | None = None
    tasks: list[Task] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    runs: list[Run] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    audit: list[AuditEvent] = Field(default_factory=list)
    merges: dict[str, str] = Field(default_factory=dict)


def graph_entities(ontology: OntologySnapshot | None) -> list[Entity]:
    if ontology is None:
        return []
    return [
        Entity(id=o.id, kind=o.type_id, name=o.name, description=o.description)
        for o in ontology.objects
    ]


def graph_links(
    ontology: OntologySnapshot | None, evidence_ids: Collection[str] | None = None
) -> list[Link]:
    if ontology is None:
        return []
    types = {(t.id, t.version): t for t in ontology.link_types}
    return [
        Link(
            id=link.id,
            source=link.source_id,
            target=link.target_id,
            label=types[(link.type_id, link.type_version)].label.lower(),
            evidence_ids=link.evidence_ids
            if evidence_ids is None
            else [i for i in link.evidence_ids if i in evidence_ids],
        )
        for link in ontology.links
    ]
