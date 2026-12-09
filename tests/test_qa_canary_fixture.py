"""Task 15: the QA canary fixture and the QA server's revoke subcommand (contract D-27, 4.6, 7)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
import httpx
import manual_ontograph_qa_server
import org_fixture
import pytest
from qa_graph import CANARY_FIXTURE, FIXTURE, load_qa_fixtures
from sqlalchemy import select
from typer.testing import CliRunner, Result

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rows import OrgEventRow, TeamSourceAccessRow
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
CANARY = "CANARY-7f3a"


async def scalar_rows(settings: Settings, statement: Any) -> list[Any]:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return list(await session.scalars(statement))
    finally:
        await database.close()


async def access_of(settings: Settings, team_id: str) -> org_store.TeamAccess:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            access = await org_store.team_access(session, team_id)
    finally:
        await database.close()
    assert access is not None
    return access


async def access_events(settings: Settings, team_id: str) -> list[dict[str, Any]]:
    return await scalar_rows(
        settings,
        select(OrgEventRow.payload)
        .where(OrgEventRow.kind == "access.changed", OrgEventRow.target == team_id)
        .order_by(OrgEventRow.id),
    )


def body(response: httpx.Response) -> str:
    assert response.status_code == 200, response.text
    return response.text


async def invoke(*args: str) -> Result:
    runner = CliRunner()
    return await anyio.to_thread.run_sync(
        lambda: runner.invoke(manual_ontograph_qa_server.app, list(args))
    )


async def test_the_canary_fixture_loads_beside_the_graph(
    settings: Settings, client_as: Clients
) -> None:
    # Given the D16 org, when the QA graph and the canary fixture load together in one load.
    await load_qa_fixtures(settings, [FIXTURE, CANARY_FIXTURE])

    # Then seed-canary is granted to exactly T0001, T0005 and T0006.
    granted = await scalar_rows(
        settings,
        select(TeamSourceAccessRow.team_id).where(TeamSourceAccessRow.source_id == "seed-canary"),
    )
    assert sorted(granted) == ["T0001", "T0005", "T0006"]
    # And every canary record is stored with source seed-canary beside the QA graph.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session)
    finally:
        await database.close()
    assert workspace.ontology is not None
    assertions = {item.id: item for item in workspace.ontology.assertions}
    candidate = assertions[f"{CANARY}-O1-country"]
    assert (candidate.object_id, candidate.property_name, candidate.value) == (
        "O1",
        "country",
        CANARY,
    )
    assert candidate.data_source_id == "seed-canary"
    objects = {item.id: item for item in workspace.ontology.objects}
    assert objects[f"{CANARY}-P"].name_source_id == "seed-canary"
    assert objects["O1"].name == "Northwind Trading"
    assert {link.id: link.data_source_id for link in workspace.ontology.links}[f"{CANARY}-L"] == (
        "seed-canary"
    )
    assert [(note.id, note.data_source_id) for note in workspace.notes] == [
        (f"{CANARY}-N", "seed-canary")
    ]
    assert [(item.id, item.data_source_id) for item in workspace.hypotheses] == [
        (f"{CANARY}-H", "seed-canary")
    ]
    assert {item.id: item.data_source_id for item in workspace.evidence}[f"{CANARY}-E"] == (
        "seed-canary"
    )

    # When vic (T0004, no seed-canary) and cara (T0005) search for the token.
    vic = body(await client_as("vic").get("/api/search", params={"q": CANARY}))
    cara = body(await client_as("cara").get("/api/search", params={"q": CANARY}))
    # Then vic's search names no canary item and cara's finds the canary evidence.
    assert "canary" not in vic.lower()
    assert f"{CANARY}-E" in cara
    # And cara's workspace holds every canary family; vic's holds none of them.
    cara_workspace = body(await client_as("cara").get("/api/workspace"))
    for item in ("N", "H", "E", "P", "O1-country"):
        assert f"{CANARY}-{item}" in cara_workspace, item
    assert "canary" not in body(await client_as("vic").get("/api/workspace")).lower()

    # When ana (T0003 reads seed-spf, not seed-canary) reads O1.
    ana = body(await client_as("ana").get("/api/objects/O1"))
    # Then she sees O1 with its readable values and without the canary candidate.
    assert "Northwind Trading" in ana
    assert "Singapore" in ana
    assert "canary" not in ana.lower()


async def test_revoke_narrows_a_teams_access_through_org_store(
    settings: Settings, org: org_fixture.Org, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given the QA graph on the D16 org, where T0003 reads seed-spf.
    await load_qa_fixtures(settings, [FIXTURE])
    before = await access_of(settings, "T0003")
    assert "seed-spf" in before.grants
    events = len(await access_events(settings, "T0003"))
    # And a QA root that resolves to this test schema.
    root = tmp_path / "qa-root"
    original = manual_ontograph_qa_server.root_settings

    def resolved(path: Path) -> Settings:
        return settings if path == root.resolve() else original(path)

    monkeypatch.setattr(manual_ontograph_qa_server, "root_settings", resolved)

    # When the revoke subcommand removes seed-spf from T0003.
    result = await invoke("revoke", str(root), "T0003", "seed-spf")

    # Then it exits 0 and prints the new access version.
    assert result.exit_code == 0, result.output
    assert f"access version {before.access_version + 1}" in result.output
    # And the grant is gone, the access version rose by one and one access.changed event names it.
    after = await access_of(settings, "T0003")
    assert after.grants == before.grants - {"seed-spf"}
    assert after.access_version == before.access_version + 1
    payloads = await access_events(settings, "T0003")
    assert len(payloads) == events + 1
    assert payloads[-1] == {
        "added": [],
        "removed": ["seed-spf"],
        "access_version": before.access_version + 1,
    }

    # When the subcommand names an unknown Team or an unknown source.
    team = await invoke("revoke", str(root), "T0999", "seed-spf")
    source = await invoke("revoke", str(root), "T0003", "seed-no-such-source")
    # Then each exits 2 with the org_store sentence, and nothing changes.
    assert team.exit_code == 2, team.output
    assert "That Team doesn't exist." in team.output
    assert source.exit_code == 2, source.output
    assert "That data source doesn't exist." in source.output
    assert (await access_of(settings, "T0003")).access_version == after.access_version

    # When the root is not an Ontograph QA root.
    refused = await invoke("revoke", str(tmp_path / "elsewhere"), "T0003", "seed-cnb-surveillance")
    # Then it is refused with exit 2 before any database work.
    assert refused.exit_code == 2, refused.output
    assert "Not an Ontograph QA root" in refused.output
    assert "seed-cnb-surveillance" in (await access_of(settings, "T0003")).grants
    assert len(await access_events(settings, "T0003")) == events + 1
