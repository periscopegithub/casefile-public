from pydantic import Field

from harbor.ontology_contracts import OntologySnapshot
from harbor.schemas import (
    AuditEvent,
    Contract,
    Evidence,
    Hypothesis,
    Note,
    Proposal,
    Run,
    Task,
    Workspace,
    WorkspaceMeta,
)


class ViewerWorkspace(Contract):
    """One member's view of the workspace. It is a read model: save_workspace refuses it."""

    meta: WorkspaceMeta
    evidence: list[Evidence]
    hypotheses: list[Hypothesis]
    ontology: OntologySnapshot | None = None
    tasks: list[Task] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    runs: list[Run] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    audit: list[AuditEvent] = Field(default_factory=list)
    merges: dict[str, str] = Field(default_factory=dict)


class ReadOnlyWorkspace(Workspace):
    """A viewer-filtered workspace for the assistant and its tools; save_workspace refuses it."""
