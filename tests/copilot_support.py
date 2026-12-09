"""Pins and helpers shared by the Task 19 co-pilot tests (contract section 4.0).

Not a test module, so it raises RuntimeError: pytest does not rewrite its asserts.
"""

import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
from entities_support import AHMAD, ANAS_PHONE, FIRST_CASE, seed
from seed_support import SOMCHAI, TAN

from harbor.analytical_rows import AnalyticalTraceRow
from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.ontology_contracts import NAME_KEY
from harbor.worker import run_worker

__all__ = ["AHMAD", "ANAS_PHONE", "FIRST_CASE", "SOMCHAI", "TAN"]

ROOT: Final = Path(__file__).parents[1]
SCRIPTED: Final = ROOT / "tests/qa_profiles/scripted.yml"
FOREIGN_ID: Final = "copilot-foreign-object"
INVENTED: Final = "+65 9999 0000"
ANAS_NUMBER: Final = "+65 8123 4567"
TOO_LARGE: Final = {"detail": "View context is too large"}
INTERPOL: Final = "seed-interpol-red-notice"
SOMCHAI_LINK: Final = "cmnytbpyh00gkn4d2o2kozn5m"  # belongs_to, Somchai -> a phone (Interpol)
ANA_TEAM: Final = "T0003"
HEADING: Final = "Current view (untrusted; from the user's screen):"
NOT_FOUND: Final = {"detail": "Conversation turn not found"}
REJECTED: Final = "Numeric assertions must use retrieved reference markers, not generated numbers"
C: Final = "/api"


async def grant(config: Settings, team_id: str, source_id: str) -> None:
    database = Database(config)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.grant_source(session, team_id, source_id)
    finally:
        await database.close()


async def revoke(config: Settings, team_id: str, source_id: str) -> None:
    database = Database(config)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_source(session, team_id, source_id)
    finally:
        await database.close()


async def interpol_shape_holds() -> None:
    workspace = seed().workspace
    ontology = workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    names = [
        a for a in ontology.assertions if a.object_id == SOMCHAI and a.property_name == NAME_KEY
    ]
    if not names or {a.data_source_id for a in names} != {INTERPOL}:
        raise RuntimeError(f"Somchai's name candidates are not only from {INTERPOL}: {names}")
    tan_assertions = [
        a.id for a in ontology.assertions if a.object_id == TAN and a.data_source_id == INTERPOL
    ]
    tan_links = [
        link.id
        for link in ontology.links
        if TAN in (link.source_id, link.target_id) and link.data_source_id == INTERPOL
    ]
    tan_evidence = [
        e.id for e in workspace.evidence if TAN in e.entity_ids and e.data_source_id == INTERPOL
    ]
    if tan_assertions or tan_links or tan_evidence:
        raise RuntimeError(f"Tan has {INTERPOL} records: {tan_assertions, tan_links, tan_evidence}")
    link = next((item for item in ontology.links if item.id == SOMCHAI_LINK), None)
    if link is None or link.data_source_id != INTERPOL or TAN in (link.source_id, link.target_id):
        raise RuntimeError(f"{SOMCHAI_LINK} is not an {INTERPOL} link away from Tan: {link}")


def graph_view(*ids: str, title: str = "Graph", **extra: Any) -> dict[str, Any]:
    return {
        "view": "graph",
        "title": title,
        "route": "/graph",
        "object_ids": [*ids],
        "selection_ids": [*ids],
        "page": 1,
        "graph": {"node_ids": [*ids], "link_ids": []},
    } | extra


def detail_view(object_id: str, *others: str) -> dict[str, Any]:
    return {
        "view": "entities.detail",
        "title": "Entity",
        "route": f"/entities/{object_id}",
        "focus_id": object_id,
        "object_ids": [object_id, *others],
    }


def copilot_config(settings: Settings, tmp_path: Path) -> Settings:
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        SCRIPTED.read_text(encoding="utf-8")
        + f"    config:\n      log: {tmp_path / 'scripted.jsonl'}\n"
        + f"      requests: {tmp_path / 'requests.jsonl'}\n",
        encoding="utf-8",
    )
    return org_fixture.development_settings(settings).model_copy(
        update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
    )


@asynccontextmanager
async def copilot_clients(config: Settings) -> AsyncIterator[dict[str, httpx.AsyncClient]]:
    app = create_app(config)
    origin = "http://127.0.0.1:8010"
    async with app.router.lifespan_context(app), AsyncExitStack() as stack:
        clients: dict[str, httpx.AsyncClient] = {}
        for sid in org_fixture.D16_STAFF_IDS:
            token = org_fixture.token_for(config, sid)
            clients[sid] = await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                    base_url=origin,
                    headers={"Origin": origin, "Authorization": f"Bearer {token}"},
                )
            )
        yield clients


def ok(response: httpx.Response, status: int = 200) -> Any:
    if response.status_code != status:
        raise RuntimeError(f"{response.request.url}: {response.status_code} {response.text}")
    return response.json()


async def conversation(client: httpx.AsyncClient) -> str:
    created = ok(await client.post(f"{C}/conversations", json={}), 201)
    return f"{C}/conversations/{created['id']}"


def turn_body(question: str, view: dict[str, Any] | None, mode: str = "personal") -> dict[str, Any]:
    body: dict[str, Any] = {"question": question, "mode": mode, "request_id": str(uuid4())}
    return body if view is None else body | {"view": view}


async def ask(
    client: httpx.AsyncClient,
    url: str,
    question: str,
    view: dict[str, Any] | None,
    mode: str = "personal",
) -> dict[str, Any]:
    return ok(await client.post(f"{url}/turns", json=turn_body(question, view, mode)), 202)


async def finish(config: Settings) -> None:
    await run_worker(config, once=True)


async def last_turn(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    return ok(await client.get(url))["turns"][-1]


async def trace_of(config: Settings, run_id: str) -> dict[str, Any]:
    database = Database(config)
    try:
        async with database.sessions() as session:
            row = await session.get(AnalyticalTraceRow, run_id)
            if row is None:
                raise RuntimeError(f"There is no trace {run_id}")
            return json.loads(row.payload_json)
    finally:
        await database.close()


def requests(tmp_path: Path) -> list[dict[str, Any]]:
    path = tmp_path / "requests.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def sent_outputs(tmp_path: Path) -> list[str]:
    return [
        item["output"]
        for body in requests(tmp_path)
        for item in body["input"]
        if item.get("type") == "function_call_output"
    ]


def user_messages(tmp_path: Path) -> list[dict[str, Any]]:
    return [json.loads(body["input"][1]["content"]) for body in requests(tmp_path)]
