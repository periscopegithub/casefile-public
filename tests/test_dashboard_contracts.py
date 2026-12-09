from uuid import uuid4

import pytest
from pydantic import ValidationError

from harbor.dashboard_contracts import CreateDashboard, GraphLinkPanel, SaveDashboardVersion
from harbor.graph_contracts import GraphViewState


def test_dashboard_contract_round_trip() -> None:
    value = CreateDashboard(
        title="Overview",
        panels=(
            GraphLinkPanel(
                id=str(uuid4()), title="Network", kind="graph_link", state=GraphViewState()
            ),
        ),
        request_id=uuid4(),
    )
    assert CreateDashboard.model_validate_json(value.model_dump_json()) == value


@pytest.mark.parametrize("title", ["", " ", "x" * 121])
def test_dashboard_rejects_invalid_titles(title: str) -> None:
    with pytest.raises(ValidationError):
        CreateDashboard(title=title, panels=(), request_id=uuid4())


def test_dashboard_rejects_duplicate_panel_ids_and_more_than_twelve() -> None:
    panel = GraphLinkPanel(
        id=str(uuid4()), title="Network", kind="graph_link", state=GraphViewState()
    )
    with pytest.raises(ValidationError):
        CreateDashboard(title="Overview", panels=(panel, panel), request_id=uuid4())
    with pytest.raises(ValidationError):
        CreateDashboard(
            title="Overview",
            panels=tuple(panel.model_copy(update={"id": str(uuid4())}) for _ in range(13)),
            request_id=uuid4(),
        )


@pytest.mark.parametrize("expected", [0, -1, True, "1"])
def test_dashboard_save_requires_positive_integer_version(expected: int | str) -> None:
    with pytest.raises(ValidationError):
        SaveDashboardVersion.model_validate(
            {
                "title": "Overview",
                "panels": [],
                "request_id": str(uuid4()),
                "expected_version": expected,
            }
        )


def test_dashboard_panel_requires_uuid_and_discriminator() -> None:
    for panel in [
        {"id": "bad", "kind": "graph_link", "title": "Network", "state": {}},
        {"id": str(uuid4()), "kind": "unknown", "title": "Network"},
    ]:
        with pytest.raises(ValidationError):
            CreateDashboard.model_validate(
                {"title": "Overview", "panels": [panel], "request_id": str(uuid4())}
            )
