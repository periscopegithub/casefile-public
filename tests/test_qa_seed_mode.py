"""Task 17: the QA server's seed mode (contract D-18, 4.7)."""

from pathlib import Path
from typing import Any, Final

import manual_ontograph_qa_server
import org_fixture
import pytest
from cli_output import plain
from manual_ontograph_qa_server import Mode, prepare
from qa_graph import FIXTURE
from sqlalchemy import func, select
from typer.testing import CliRunner

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_rows import ObjectRow
from harbor.org_rows import OrgEventRow, TeamRow, TeamSourceAccessRow
from harbor.source_policy import ALLOW_ALL, visibility_for

pytestmark = pytest.mark.anyio
SEED_SOURCES: Final = (
    "seed-cnb-surveillance",
    "seed-cnb-informant",
    "seed-ica",
    "seed-mas-tip-off",
    "seed-spf",
    "seed-interpol-red-notice",
    "seed-osint",
    "seed-ontograph-seed",
    "seed-text-cnb-intercept",
    "seed-text-spf-surveillance",
    "seed-text-mas-str",
    "seed-text-interpol-alert",
    "seed-text-cnb-informant",
    "seed-text-ica-intelligence",
    "seed-text-forensic-report",
)


async def scalar_rows(settings: Settings, statement: Any) -> list[Any]:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return list(await session.scalars(statement))
    finally:
        await database.close()


async def object_count(settings: Settings) -> int:
    return (await scalar_rows(settings, select(func.count()).select_from(ObjectRow)))[0]


async def test_seed_mode_with_org_seeds_after_the_d16_org(settings: Settings) -> None:
    # Given the initialized test schema, when the QA server prepares seed mode with the D16 org.
    await prepare(settings, Mode.seed, org=True, fixtures=[], summary_input=False)

    # Then the D16 Teams exist.
    teams = set(await scalar_rows(settings, select(TeamRow.id)))
    assert {"T0002", "T0003", "T0004", "T0005", "T0006"} <= teams
    # And each seed source is read exactly by the Teams D16 grants it to.
    rows = await scalar_rows(
        settings,
        select(TeamSourceAccessRow).where(TeamSourceAccessRow.source_id.in_(SEED_SOURCES)),
    )
    readers: dict[str, set[str]] = {source: set() for source in SEED_SOURCES}
    for row in rows:
        readers[row.source_id].add(row.team_id)
    agency_readers = {
        "seed-cnb-surveillance": {"T0003"},
        "seed-spf": {"T0003"},
        "seed-mas-tip-off": {"T0004"},
    }
    assert readers == {
        source: set(org_fixture.SEED_READERS) | agency_readers.get(source, set())
        for source in SEED_SOURCES
    }
    # And the seed graph is loaded.
    assert await object_count(settings) == 165
    # And the 15 seed sources were registered once, by D16's actor, never by the seed run.
    registered = await scalar_rows(
        settings, select(OrgEventRow).where(OrgEventRow.kind == "source.registered")
    )
    seeded = [event for event in registered if event.target in SEED_SOURCES]
    assert sorted(event.target for event in seeded) == sorted(SEED_SOURCES)
    assert {event.actor for event in seeded} == {"local-developer"}
    assert not [event for event in registered if event.actor == "operator"]


async def test_seed_mode_without_org_lets_the_root_read_the_seed(settings: Settings) -> None:
    # Given the initialized test schema, when the QA server prepares seed mode without the org.
    await prepare(settings, Mode.seed, org=False, fixtures=[], summary_input=False)

    # Then the local developer, in the root Team, reads every value of the seed.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            visibility = await visibility_for(session, Identity(id="local-developer"))
    finally:
        await database.close()
    assert visibility is ALLOW_ALL
    # And the seed graph is loaded.
    assert await object_count(settings) == 165


def test_seed_mode_refuses_fixtures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given a QA root folder that does not exist yet and a run that records whether it starts.
    roots = tmp_path / "roots"
    started: list[object] = []

    async def recorded(*args: object) -> None:
        started.append(args)

    monkeypatch.setattr(manual_ontograph_qa_server, "ROOTS", roots)
    monkeypatch.setattr(manual_ontograph_qa_server, "run", recorded)
    monkeypatch.setattr(manual_ontograph_qa_server, "create_database", recorded)

    # When seed mode is asked to load a graph fixture as well.
    result = CliRunner().invoke(
        manual_ontograph_qa_server.app,
        ["serve", "8077", "--mode", "seed", "--fixture", str(FIXTURE)],
    )

    # Then serve refuses before it creates a QA root or a database.
    assert result.exit_code == 2, result.output
    assert "--fixture needs --mode empty" in plain(result.output)
    assert started == []
    assert not roots.exists()
