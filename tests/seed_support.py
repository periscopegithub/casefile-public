"""Pins and helpers shared by the Ontograph seed tests (Task 17)."""

import json
from functools import partial
from hashlib import sha256
from typing import Final

import anyio
from sqlalchemy import text
from test_database_isolation import cli_environment
from typer.testing import CliRunner, Result

from harbor import cli
from harbor.config import Settings
from harbor.database import Database
from harbor.ontograph_seed import SeedCounts
from harbor.ontograph_seed_load import run_seed

SEED_SHA256: Final = "baa3dc0ad44f9ba265a4d37b95faabcf48133e19dfbac065742b97f7ffb4952b"
LICENSE_SHA256: Final = "db9e34fcc29ffd57014ce37c9607a295fea64a32910594b3e7be6124f3756746"
README_SHA256: Final = "85064f5e1f3c03a80bd40336cf6cb17bb3214d2d6ac6e5024c766ab111960c94"
SEEDED_LINE: Final = "objects 165, links 200, values 407 sourced, evidence 815, sources 15"
TAN: Final = "cmnytbpu2000hn4d2o3sunyyx"  # Tan Wei Ming
SOMCHAI: Final = "cmnytbpu2000ln4d22pnylas2"  # Somchai Rattanakorn
CALLED_8M12S: Final = "cmnytbpyh00jkn4d2tm2cqgnr"  # the CALLED edge with duration 8m12s
TABLES: Final = (
    "ontology_objects",
    "ontology_links",
    "ontology_assertions",
    "evidence",
    "data_sources",
    "admin_events",
    "ontology_record_versions",
    "change_sets",
    "import_batches",
    "external_identities",
    "team_source_access",
)


async def harbor_cli(settings: Settings, *arguments: str) -> Result:
    # Each command calls anyio.run, which refuses to start inside this test's event loop.
    invoke = partial(CliRunner().invoke, cli.app, list(arguments), env=cli_environment(settings))
    return await anyio.to_thread.run_sync(invoke)


async def row_counts(settings: Settings) -> dict[str, int]:
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            return {
                table: await connection.scalar(text(f"SELECT count(*) FROM {table}")) or 0  # noqa: S608 - fixed table names
                for table in TABLES
            }
    finally:
        await database.close()


async def seed_digest(settings: Settings) -> str:
    """Every stored object, candidate (without its write time) and link, as sorted JSON lines."""
    database = Database(settings)
    lines: list[str] = []
    try:
        async with database.engine.connect() as connection:
            for table in ("ontology_objects", "ontology_assertions", "ontology_links"):
                for payload in await connection.scalars(text(f"SELECT payload FROM {table}")):  # noqa: S608 - fixed table names
                    value = dict(payload)
                    if table == "ontology_assertions":
                        value.pop("recorded_at", None)
                    lines.append(f"{table}\t{json.dumps(value, sort_keys=True)}")
    finally:
        await database.close()
    return sha256("\n".join(sorted(lines)).encode()).hexdigest()


async def digest_lines(settings: Settings) -> dict[str, int]:
    counts = await row_counts(settings)
    return {t: counts[t] for t in ("ontology_objects", "ontology_assertions", "ontology_links")}


async def seeded(settings: Settings) -> SeedCounts:
    return await run_seed(settings)
