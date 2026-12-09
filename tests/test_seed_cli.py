from hashlib import sha256
from pathlib import Path
from typing import Any

import anyio
import org_fixture
import pytest
from qa_graph import load_qa_graph
from seed_support import (
    SEED_SHA256,
    SEEDED_LINE,
    harbor_cli,
    row_counts,
    seed_digest,
    seeded,
)
from sqlalchemy import select, text
from test_chat_backup import restore_settings as restore_settings
from test_database_isolation import cli_environment, sync_schema_holding
from test_org_store import apply_ddl, relations
from typer.testing import CliRunner

from harbor import cli, stamping
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import export_backup, import_backup
from harbor.ontograph_seed_load import SEED_NOT_EMPTY
from harbor.ontograph_seed_schema import LINK_PROPERTIES, object_types
from harbor.ontograph_seed_source import SEED_SOURCES
from harbor.ontology_contracts import EndpointPair, LinkType, OntologySnapshot, PropertyDefinition
from harbor.org_rows import DataSourceRow, OrgEventRow, TeamSourceAccessRow
from harbor.schemas import Evidence, Proposal, Workspace
from harbor.source_policy import ALLOW_ALL, visibility_for
from harbor.store import load_workspace, save_workspace, save_workspace_with_ontology

pytestmark = pytest.mark.anyio
NOT_INITIALIZED = "Run harbor init first"


async def stored(settings: Settings) -> Workspace:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return await load_workspace(session)
    finally:
        await database.close()


async def scalar_list(settings: Settings, statement: Any) -> list[Any]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return list(await session.execute(statement))
    finally:
        await database.close()


async def seed_source_rows(settings: Settings) -> list[tuple[str, str, str]]:
    rows = await scalar_list(
        settings,
        select(DataSourceRow.id, DataSourceRow.kind, DataSourceRow.label)
        .where(DataSourceRow.id.like("seed-%"))
        .order_by(DataSourceRow.id),
    )
    return [tuple(row) for row in rows]


async def admin_events(settings: Settings) -> list[tuple[int, str, str, str]]:
    rows = await scalar_list(
        settings,
        select(OrgEventRow.id, OrgEventRow.actor, OrgEventRow.kind, OrgEventRow.target).order_by(
            OrgEventRow.id
        ),
    )
    return [tuple(row) for row in rows]


async def grants(settings: Settings) -> set[tuple[str, str]]:
    rows = await scalar_list(
        settings, select(TeamSourceAccessRow.team_id, TeamSourceAccessRow.source_id)
    )
    return {(row[0], row[1]) for row in rows}


async def history_causes(settings: Settings, after: int) -> set[tuple[str, str, str]]:
    rows = await scalar_list(
        settings,
        text(
            "SELECT DISTINCT cause_kind, cause_id, actor FROM ontology_record_versions "
            "WHERE id > :after"
        ).bindparams(after=after),
    )
    return {(row[0], row[1], row[2]) for row in rows}


async def last_history_id(settings: Settings) -> int:
    rows = await scalar_list(
        settings, text("SELECT coalesce(max(id), 0) FROM ontology_record_versions")
    )
    return rows[0][0]


async def save(settings: Settings, workspace: Workspace) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await load_workspace(session, locked=True)
            await save_workspace(session, workspace)
    finally:
        await database.close()


async def stored_types(settings: Settings, called: LinkType) -> None:
    phone = next(t for t in object_types() if t.id == "phone")
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, locked=True)
            ontology = OntologySnapshot(
                object_types=[phone], link_types=[called], objects=[], assertions=[], links=[]
            )
            await save_workspace_with_ontology(
                session,
                workspace.model_copy(update={"ontology": ontology}),
                stamping.setup_cause(),
            )
    finally:
        await database.close()


def called_type(*pairs: tuple[str, str], properties: list[PropertyDefinition]) -> LinkType:
    return LinkType(
        id="called",
        version=1,
        label="CALLED",
        directional=True,
        allowed_pairs=[EndpointPair(source=s, target=t) for s, t in pairs],
        properties=properties,
    )


async def test_harbor_seed_loads_the_seed_once_and_prints_its_counts(settings: Settings) -> None:
    # Given an initialized database that holds only the local developer
    before = await stored(settings)
    counts = await row_counts(settings)
    events = await admin_events(settings)
    access = await grants(settings)
    history = await last_history_id(settings)

    # When the operator seeds it
    result = await harbor_cli(settings, "seed")

    # Then it prints the counts and stores the whole seed, under the seed's cause
    assert result.exit_code == 0, result.output
    assert result.stdout == SEEDED_LINE + "\n"
    after = await row_counts(settings)
    assert (
        after["ontology_objects"],
        after["ontology_links"],
        after["ontology_assertions"],
        after["evidence"],
    ) == (165, 200, 1244, 815)
    assert after["data_sources"] == counts["data_sources"] + 15
    assert await seed_source_rows(settings) == sorted(
        (source.id, "seed", source.label) for source in SEED_SOURCES
    )
    assert await history_causes(settings, history) == {("seed", SEED_SHA256, "operator")}
    value = await stored(settings)
    assert value.meta == before.meta.model_copy(update={"version": before.meta.version + 1})
    assert value.proposals == [] and value.audit == before.audit
    for item in value.evidence:
        assert (settings.data_dir / "evidence" / item.file_sha256).is_file(), item.id

    # And it registers the fifteen sources as the operator, granting none of them
    added = (await admin_events(settings))[len(events) :]
    assert [(actor, kind) for _, actor, kind, _ in added] == [
        ("operator", "source.registered")
    ] * 15
    assert await grants(settings) == access


async def test_a_second_harbor_seed_exits_2_and_changes_no_row_counts(settings: Settings) -> None:
    # Given a seeded database
    first = await harbor_cli(settings, "seed")
    assert first.exit_code == 0, first.output
    before = await row_counts(settings)

    # When the operator seeds it again
    second = await harbor_cli(settings, "seed")

    # Then it refuses with the sentence and writes nothing
    assert second.exit_code == 2, second.output
    assert second.stderr == SEED_NOT_EMPTY + "\n"
    assert second.stdout == ""
    assert await row_counts(settings) == before


@pytest.mark.parametrize("held", ["graph", "evidence", "proposal"])
async def test_harbor_seed_refuses_a_database_that_already_holds_records(
    settings: Settings, held: str
) -> None:
    # Given a database that already holds a graph, one evidence item or one pending proposal
    match held:
        case "graph":
            await load_qa_graph(settings)
        case "evidence":
            content = b"An analyst note"
            item = Evidence(
                id="E-held",
                title="Held",
                kind="text",
                content=content.decode(),
                occurred_at="2024-01-01",
                sha256=sha256(content).hexdigest(),
                file_sha256=sha256(content).hexdigest(),
            )
            value = await stored(settings)
            await save(settings, value.model_copy(update={"evidence": [item]}))
        case "proposal":
            proposal = Proposal(
                id="p-held",
                title="Held",
                action="create_task",
                expected_version=1,
                evidence_ids=[],
                proposed_by="local-developer",
                idempotency_key="held-key",
            )
            value = await stored(settings)
            await save(settings, value.model_copy(update={"proposals": [proposal]}))
    before = await row_counts(settings)
    sources = await seed_source_rows(settings)

    # When the operator seeds it
    result = await harbor_cli(settings, "seed")

    # Then it refuses, writes nothing and registers no seed source
    assert result.exit_code == 2, result.output
    assert result.stderr == SEED_NOT_EMPTY + "\n"
    assert await row_counts(settings) == before
    assert await seed_source_rows(settings) == sources


def test_harbor_seed_needs_harbor_init(ontograph_test_database: str, tmp_path: Path) -> None:
    # Given an empty schema
    with sync_schema_holding(ontograph_test_database, tmp_path) as empty:
        # When the operator seeds it
        result = CliRunner().invoke(cli.app, ["seed"], env=cli_environment(empty))

        # Then it asks for harbor init, having created nothing
        assert result.exit_code == 2, result.output
        assert result.stderr.splitlines() == [NOT_INITIALIZED]
        assert anyio.run(relations, empty) == []

    # Given a schema that holds the DDL but that harbor init never set up
    with sync_schema_holding(ontograph_test_database, tmp_path) as ddl_only:
        anyio.run(apply_ddl, ddl_only)

        # When the operator seeds it
        result = CliRunner().invoke(cli.app, ["seed"], env=cli_environment(ddl_only))

        # Then it also asks for harbor init, and writes no record or source
        assert result.exit_code == 2, result.output
        assert result.stderr.splitlines() == [NOT_INITIALIZED]
        counts = anyio.run(row_counts, ddl_only)
        assert counts == dict.fromkeys(counts, 0)


async def test_under_the_d16_org_harbor_seed_finds_its_sources_already_granted(
    settings: Settings, org: org_fixture.Org
) -> None:
    # Given the D16 org, which registered and granted the fifteen seed sources
    events = await admin_events(settings)
    access = await grants(settings)

    # When the operator seeds the database
    result = await harbor_cli(settings, "seed")

    # Then it reports the fifteen present, registers none and changes no grant
    assert result.exit_code == 0, result.output
    assert result.stdout == SEEDED_LINE + "\n"
    assert await admin_events(settings) == events
    assert await grants(settings) == access
    database = Database(settings)
    try:
        async with database.sessions() as session:
            assert await visibility_for(session, Identity(id="cara")) is ALLOW_ALL
    finally:
        await database.close()


async def test_a_seeded_database_backs_up_and_restores_unchanged(
    settings: Settings, org: org_fixture.Org, restore_settings: Settings
) -> None:
    # Given the D16 org, seeded, and its backup
    await seeded(settings)
    digest = await seed_digest(settings)
    sources = await scalar_list(
        settings,
        select(
            DataSourceRow.id, DataSourceRow.kind, DataSourceRow.label, DataSourceRow.team_id
        ).order_by(DataSourceRow.id),
    )
    access = await grants(settings)
    files = {item.file_sha256 for item in (await stored(settings)).evidence}
    destination = settings.data_dir / "seeded-backup.json"
    await export_backup(settings, destination)

    # When the backup is restored into an empty schema
    await import_backup(restore_settings, destination)

    # Then the records, the sources, the grants and every evidence file come back unchanged
    assert await seed_digest(restore_settings) == digest
    assert (
        await scalar_list(
            restore_settings,
            select(
                DataSourceRow.id, DataSourceRow.kind, DataSourceRow.label, DataSourceRow.team_id
            ).order_by(DataSourceRow.id),
        )
        == sources
    )
    assert await grants(restore_settings) == access
    for digest_of_file in files:
        restored = restore_settings.data_dir / "evidence" / digest_of_file
        original = settings.data_dir / "evidence" / digest_of_file
        assert restored.read_bytes() == original.read_bytes()


async def test_harbor_seed_refuses_an_existing_link_type_that_lacks_a_seed_property(
    settings: Settings,
) -> None:
    # Given a stored CALLED link type without the seed's link properties
    await stored_types(settings, called_type(("phone", "phone"), properties=[]))
    before = await row_counts(settings)

    # When the operator seeds the database
    result = await harbor_cli(settings, "seed")

    # Then adoption refuses it, naming the property, and nothing is written
    assert result.exit_code == 2, result.output
    assert result.stderr.splitlines() == [
        "Imported property is not in the existing type: called.duration"
    ]
    assert await row_counts(settings) == before
    assert await seed_source_rows(settings) == []


async def test_harbor_seed_turns_a_write_time_refusal_into_exit_2(settings: Settings) -> None:
    # Given a stored CALLED link type with the seed's properties that allows only phone to person
    await stored_types(settings, called_type(("phone", "person"), properties=list(LINK_PROPERTIES)))
    before = await row_counts(settings)

    # When the operator seeds the database
    result = await harbor_cli(settings, "seed")

    # Then the write's refusal is one line on stderr, exit 2, and nothing is written
    assert result.exit_code == 2, result.output
    assert "Traceback" not in result.output
    assert len(result.stderr.splitlines()) == 1
    assert result.stdout == ""
    assert await row_counts(settings) == before
