from typing import Annotated, Literal, Self, TypeAlias
from uuid import UUID

from pydantic import AfterValidator, Field, model_validator

from harbor.graph_contracts import GraphViewState
from harbor.schemas import Contract
from harbor.summary_contracts import PropertyName, SummaryVersion
from harbor.summary_run_contracts import SummaryRun


def canonical_uuid(value: str) -> str:
    return str(UUID(value))


PanelId: TypeAlias = Annotated[str, AfterValidator(canonical_uuid)]
Title: TypeAlias = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]


class SummaryTablePanel(Contract):
    id: PanelId
    title: Title
    kind: Literal["summary_table"]
    summary_id: str = Field(min_length=1, max_length=80)
    run_id: str = Field(min_length=1, max_length=80)


class SummaryBarPanel(Contract):
    id: PanelId
    title: Title
    kind: Literal["summary_bar"]
    summary_id: str = Field(min_length=1, max_length=80)
    run_id: str = Field(min_length=1, max_length=80)
    measure: PropertyName
    currency: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"\S")


class GraphLinkPanel(Contract):
    id: PanelId
    title: Title
    kind: Literal["graph_link"]
    state: GraphViewState


DashboardPanel: TypeAlias = Annotated[
    SummaryTablePanel | SummaryBarPanel | GraphLinkPanel, Field(discriminator="kind")
]


class CreateDashboard(Contract):
    title: Title
    panels: tuple[DashboardPanel, ...] = Field(max_length=12)
    request_id: UUID

    @model_validator(mode="after")
    def unique_panels(self) -> Self:
        if len({panel.id for panel in self.panels}) != len(self.panels):
            message = "Panel IDs must be unique"
            raise ValueError(message)
        return self


class SaveDashboardVersion(CreateDashboard):
    expected_version: int = Field(ge=1, strict=True)


class DashboardVersion(CreateDashboard):
    dashboard_id: str
    version: int = Field(ge=1, strict=True)
    expected_version: int | None = Field(default=None, ge=1, strict=True)
    created_by: str
    created_at: str


class Dashboard(Contract):
    id: str
    title: Title
    version: int = Field(ge=1, strict=True)
    created_by: str
    created_at: str
    updated_at: str
    data_source_id: str = Field(default="", max_length=100, exclude_if=lambda v: not v)


class ResolvedDashboardPanel(Contract):
    panel_id: PanelId
    status: Literal["available", "unavailable"]
    message: str | None = None
    run: SummaryRun | None = None
    definition: SummaryVersion | None = None
    newer_run_id: str | None = None
    graph: GraphViewState | None = None
