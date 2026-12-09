import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from object_set_seed import seed_sets
from test_organisation_ai import INVESTIGATOR, grant, organisation, people, turn

from harbor import analytical_state
from harbor.config import Settings
from harbor.database import Database
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
ROOT = Path(__file__).parents[1]


async def ask(client: Any, question: str) -> tuple[str, str]:
    created = await client.post("/api/conversations", json={})
    url = f"/api/conversations/{created.json()['id']}"
    body = {
        "question": question,
        "selected_ids": ["P01"],
        "mode": "personal",
        "request_id": str(uuid4()),
    }
    sent = await client.post(url + "/turns", json=body)
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


@pytest.mark.parametrize(
    ("scenario", "tools", "errors"),
    [
        ("objects", ["query_objects", "inspect_object"], [None, None]),
        ("objects_invalid", ["query_objects", "query_objects"], ["invalid_object_set"] * 2),
        ("objects_injection", ["query_objects"], [None]),
    ],
)
async def test_assistant_turns_query_objects_without_loading_the_ontology(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    scenario: str,
    tools: list[str],
    errors: list[str | None],
) -> None:
    loads: list[dict[str, Any]] = []
    load_workspace = analytical_state.load_workspace

    async def watched(session: Any, **options: Any) -> Any:
        loads.append(options)
        return await load_workspace(session, **options)

    monkeypatch.setattr(analytical_state, "load_workspace", watched)
    log = tmp_path / "scripted.jsonl"
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        (ROOT / "tests/qa_profiles/scripted.yml").read_text() + f"    config:\n      log: {log}\n",
        encoding="utf-8",
    )
    config = organisation(settings, assistant_profile_patch=None, assistant_profile_overlay=overlay)
    database = Database(config)
    try:
        await seed_sets(database, {"local-developer": "reviewer"})
    finally:
        await database.close()
    async with people(config) as clients:
        await grant(config, INVESTIGATOR, "investigator")
        url, run_id = await ask(clients["investigator"], f"QA:{scenario} Who works at Northwind?")
        await run_worker(config, once=True)
        assert (await turn(clients["investigator"], url))["status"] == "completed"
        trace = (await clients["investigator"].get(url + f"/turns/{run_id}/trace")).json()
    assert [step["call"]["tool"] for step in trace["tools"]] == tools
    assert all(step["outcome"] == "completed" for step in trace["tools"])
    logged = [e for e in map(json.loads, log.read_text().splitlines()) if "output_bytes" in e]
    outputs = logged[-len(tools) :]
    assert [entry["error"] or (entry["context"] or {}).get("error") for entry in outputs] == errors
    assert all(entry["output_bytes"] <= 24_000 for entry in outputs)
    if scenario == "objects":
        assert outputs[0]["total"] == 3 and outputs[0]["context"]["counts"] == {"person": 3}
    if scenario == "objects_injection":
        assert outputs[0]["total"] == 0
    reads = [options for options in loads if not options.get("locked")]
    assert reads and all(options.get("ontology") is False for options in reads)
