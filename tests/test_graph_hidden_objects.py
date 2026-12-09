from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from test_objects import seed

from harbor.config import Settings
from harbor.database import Database
from harbor.graph_contracts import GraphViewState
from harbor.graph_views import GraphViewRow

NODES = [{"id": "A", "x": 0, "y": 0}, {"id": "B", "x": 10, "y": 10}]


def test_hidden_objects_default_to_none_and_are_left_out_when_empty() -> None:
    # Given a view that hides nothing, as every view saved before this field existed.
    state = GraphViewState.model_validate({"nodes": NODES})
    # Then nothing is hidden, and the stored form is unchanged, so older releases still read it.
    assert state.hidden_ids == []
    assert "hidden_ids" not in state.model_dump(mode="json")


def test_hidden_objects_round_trip() -> None:
    # Given a view that hides one of its objects.
    state = GraphViewState.model_validate({"nodes": NODES, "hidden_ids": ["B"]})
    # Then the hidden object is kept through serialisation.
    dumped = state.model_dump(mode="json")
    assert dumped["hidden_ids"] == ["B"]
    assert GraphViewState.model_validate(dumped) == state


@pytest.mark.parametrize("hidden", [["C"], ["A", "A"]], ids=["not-in-view", "duplicate"])
def test_hidden_objects_must_be_unique_objects_in_the_view(hidden: list[str]) -> None:
    # When a hidden object is absent from the view or listed twice, the state is invalid.
    with pytest.raises(ValidationError):
        GraphViewState.model_validate({"nodes": NODES, "hidden_ids": hidden})


@pytest.mark.anyio
async def test_saved_view_keeps_hidden_objects(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a view with one object hidden.
    await seed(client, settings)
    url = f"/api/graph/views/{uuid4()}"
    nodes = [{"id": "S001", "x": 0, "y": 0}, {"id": "S002", "x": 30, "y": 0}]
    saved = await client.put(
        url,
        json={
            "name": "Hidden",
            "expected_version": 0,
            "state": {"nodes": nodes, "hidden_ids": ["S002"]},
        },
    )
    # Then reading it back keeps the hidden object.
    assert saved.status_code == 200
    assert (await client.get(url)).json()["state"]["hidden_ids"] == ["S002"]


@pytest.mark.anyio
async def test_view_without_hidden_objects_is_stored_as_before(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a view that hides nothing.
    await seed(client, settings)
    view_id = uuid4()
    url = f"/api/graph/views/{view_id}"
    state = {"nodes": [{"id": "S001", "x": 0, "y": 0}]}
    assert (
        await client.put(url, json={"name": "Plain", "expected_version": 0, "state": state})
    ).status_code == 200
    # Then neither the stored payload nor the API response gains a hidden_ids key.
    database = Database(settings)
    try:
        async with database.sessions() as session:
            payload = await session.scalar(
                select(GraphViewRow.payload).where(GraphViewRow.id == str(view_id))
            )
    finally:
        await database.close()
    assert payload is not None and "hidden_ids" not in payload
    assert "hidden_ids" not in (await client.get(url)).json()["state"]
