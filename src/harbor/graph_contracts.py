from typing import Annotated, Final, Literal

from pydantic import Field, model_validator

from harbor.ontology_contracts import (
    LinkRecord,
    LinkType,
    ObjectRecord,
    OntologyContract,
    TypeStatus,
    Violation,
    blank,
)

GraphId = Annotated[str, Field(min_length=1, max_length=80)]
MAX_PATHS: Final = 20


class GraphRequest(OntologyContract):
    node_ids: list[GraphId] = Field(default_factory=list, max_length=100)
    expand_id: GraphId | None = None
    drop_missing: bool = False


class GraphSlice(OntologyContract):
    objects: list[ObjectRecord]
    links: list[LinkRecord]
    link_types: list[LinkType]
    truncated: bool = False
    link_violations: dict[str, list[Violation]] = Field(default_factory=dict)
    statuses: dict[str, TypeStatus] = Field(default_factory=dict)
    degrees: dict[str, int] = Field(default_factory=dict, exclude_if=blank)
    source_labels: dict[str, str] = Field(default_factory=dict, exclude_if=blank)


class AnalysisRequest(OntologyContract):
    source_id: GraphId
    target_id: GraphId
    max_hops: int = Field(default=4, ge=1, le=6)
    link_types: list[GraphId] = Field(default_factory=list, max_length=50)
    follow_direction: bool = True


class GraphPath(OntologyContract):
    path_ids: list[str]
    edge_ids: list[str]


class GraphAnalysis(OntologyContract):
    status: Literal["found", "no_path", "limit_reached"]
    path_ids: list[str] = Field(default_factory=list)
    edge_ids: list[str] = Field(default_factory=list)
    common_ids: list[str] = Field(default_factory=list)
    common_truncated: bool = False
    max_hops: int
    visited: int
    graph_complete: bool
    paths: list[GraphPath] = Field(default_factory=list, exclude_if=blank)
    paths_truncated: bool = Field(default=False, exclude_if=blank)


class GraphNodePosition(OntologyContract):
    id: GraphId
    x: float = Field(ge=-100000, le=100000)
    y: float = Field(ge=-100000, le=100000)
    pinned: bool = False


class GraphViewport(OntologyContract):
    x: float = Field(default=0, ge=-100000, le=100000)
    y: float = Field(default=0, ge=-100000, le=100000)
    zoom: float = Field(default=1, ge=0.1, le=4)


class GraphViewState(OntologyContract):
    nodes: list[GraphNodePosition] = Field(default_factory=list, max_length=100)
    viewport: GraphViewport = Field(default_factory=GraphViewport)
    hidden_types: list[GraphId] = Field(default_factory=list, max_length=50)
    hidden_link_types: list[GraphId] = Field(default_factory=list, max_length=50)
    # Left out when empty, so views that hide nothing keep the form earlier releases read.
    hidden_ids: list[GraphId] = Field(
        default_factory=list, max_length=100, exclude_if=lambda hidden: not hidden
    )

    @model_validator(mode="after")
    def unique_nodes(self) -> "GraphViewState":
        ids = {node.id for node in self.nodes}
        if len(ids) != len(self.nodes):
            raise ValueError("Duplicate graph nodes")
        if len(set(self.hidden_ids)) != len(self.hidden_ids) or not ids.issuperset(self.hidden_ids):
            raise ValueError("Hidden objects must be distinct objects in the view")
        return self


class SaveGraphView(OntologyContract):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    expected_version: int = Field(ge=0)
    state: GraphViewState


class GraphView(OntologyContract):
    id: str
    name: str
    version: int = Field(ge=1)
    state: GraphViewState


class BackupGraphView(GraphView):
    user_id: str
