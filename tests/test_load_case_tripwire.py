import inspect
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from object_set_seed import seed_sets
from test_organisation_ai import INVESTIGATOR, grant, organisation, people, turn

from harbor import ontology_store, store
from harbor.config import Settings
from harbor.database import Database
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
ROOT = Path(__file__).parents[1]
API = "/api"
OVER_30 = {
    "kind": "base",
    "types": ["person"],
    "filters": [{"property": "age", "op": "range", "gte": 30}],
}


def locked_write() -> bool:
    # A locked load_workspace rewrites the workspace aggregate (audit, finishing a turn): out
    # of scope.
    return any(
        frame.function == "load_workspace"
        and frame.filename == store.__file__
        and frame.frame.f_locals.get("locked")
        for frame in inspect.stack()
    )


class Tripwire(list[str]):
    armed = True


@pytest.fixture
def tripwire(monkeypatch: pytest.MonkeyPatch) -> Tripwire:
    allowed = Tripwire()
    load = ontology_store.load_ontology

    async def guarded(session: Any, workspace: Any) -> Any:
        if allowed.armed and not locked_write():
            raise AssertionError("full workspace load")
        allowed.append(workspace.meta.title)
        return await load(session, workspace)

    monkeypatch.setattr(ontology_store, "load_ontology", guarded)
    return allowed


async def seeded(settings: Settings) -> None:
    database = Database(settings)
    try:
        await seed_sets(database, {"local-developer": "reviewer"})
    finally:
        await database.close()


async def test_catalog_detail_and_graph_answer_without_a_full_workspace_load(
    client: httpx.AsyncClient, settings: Settings, tripwire: Tripwire
) -> None:
    await seeded(settings)
    saved_id = str(uuid4())
    calls = [
        ("GET", "/objects?kind=person&q=Person&limit=5", None),
        ("POST", "/object-sets/query", {"set": OVER_30, "limit": 5}),
        ("GET", "/object-sets/fields", None),
        ("GET", "/objects/P10", None),
        ("GET", "/objects/P10/history", None),
        ("GET", "/ontology", None),
        ("POST", "/graph", {"node_ids": ["P10"], "expand_id": "P10"}),
        ("POST", "/graph/analyze", {"source_id": "P01", "target_id": "P05"}),
        ("PUT", f"/object-sets/saved/{saved_id}", {"name": "Over 30", "set": OVER_30}),
        ("GET", "/object-sets/saved", None),
        ("POST", f"/object-sets/saved/{saved_id}/query", {"limit": 5}),
    ]
    for method, path, body in calls:
        response = await client.request(method, API + path, json=body)
        assert response.status_code == 200, (path, response.text)
    assert tripwire == []


async def test_the_tripwire_fires_for_a_full_workspace_read(
    client: httpx.AsyncClient, settings: Settings, tripwire: Tripwire
) -> None:
    await seeded(settings)
    with pytest.raises(AssertionError, match="full workspace load"):
        await client.get(f"{API}/workspace")


async def test_assistant_object_tools_answer_without_a_full_workspace_load(
    settings: Settings, tmp_path: Path, tripwire: Tripwire
) -> None:
    overlay = tmp_path / "scripted.yml"
    overlay.write_text((ROOT / "tests/qa_profiles/scripted.yml").read_text(), encoding="utf-8")
    config = organisation(
        settings,
        assistant_profile_patch=None,
        assistant_profile_overlay=overlay,
    )
    await seeded(config)
    async with people(config) as clients:
        await grant(config, INVESTIGATOR, "investigator")
        investigator = clients["investigator"]
        created = await investigator.post(f"{API}/conversations", json={})
        url = f"{API}/conversations/{created.json()['id']}"
        body = {
            "question": "QA:objects Who works at Northwind?",
            "selected_ids": ["P01"],
            "mode": "personal",
            "request_id": str(uuid4()),
        }
        sent = await investigator.post(url + "/turns", json=body)
        assert sent.status_code == 202, sent.text
        await run_worker(config, once=True)
        # Only locked writes reached the full load: an unlocked one raised in the worker and
        # failed the turn, which the completed status below rules out.
        tripwire.armed = False  # The chat detail route below still loads the workspace.
        assert (await turn(investigator, url))["status"] == "completed"
        trace = (await investigator.get(url + f"/turns/{sent.json()['id']}/trace")).json()
    assert [step["call"]["tool"] for step in trace["tools"]] == ["query_objects", "inspect_object"]
    assert all(step["outcome"] == "completed" for step in trace["tools"])
