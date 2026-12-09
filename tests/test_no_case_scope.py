"""No case scope is left in the database schema or in the code files of src, tests and web/src.

Task 5 checks the schema, Task 11 added the grep of src and tests, Task 29 added web/src and the
retired tables.
"""

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import text
from test_database_baseline import fresh as fresh

from harbor.database import RETIRED_TABLES, Database

pytestmark = pytest.mark.anyio

APP: Final = Path(__file__).resolve().parents[1]
THIS_MODULE: Final = Path(__file__).resolve().relative_to(APP).as_posix()
CODE_FILES: Final = (".py", ".ts", ".tsx", ".mjs")
CODE_TREES: Final = ("src", "tests", "web/src")
CASE_ERA_TABLES: Final = ("cases", "memberships", "markings", "marking_clearances")
# grep -w: no letter, digit or underscore on either side of the match.
CASE_KEY: Final = re.compile(rb"(?<![A-Za-z0-9_])(?:case_id|caseId)(?![A-Za-z0-9_])")

TABLE_EXISTS: Final = (
    "SELECT to_regclass(quote_ident(:schema) || '.' || quote_ident(:table)) IS NOT NULL"
)

CASE_COLUMNS: Final = (
    "SELECT table_name, column_name FROM information_schema.columns "
    "WHERE table_schema = :schema AND column_name ILIKE '%case%' ORDER BY 1, 2"
)
CASES_GONE: Final = "SELECT to_regclass(quote_ident(:schema) || '.cases') IS NULL"
CASE_TABLES: Final = (
    "SELECT tablename FROM pg_tables WHERE schemaname = :schema AND tablename ILIKE '%case%' "
    "ORDER BY 1"
)
CASE_INDEXES: Final = (
    "SELECT indexname FROM pg_indexes WHERE schemaname = :schema AND indexname ILIKE '%case%' "
    "ORDER BY 1"
)
CASE_CONSTRAINTS: Final = (
    "SELECT c.conname FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
    "WHERE n.nspname = :schema AND c.conname ILIKE '%case%' ORDER BY 1"
)
CASE_FUNCTIONS: Final = (
    r"SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
    r"WHERE n.nspname = :schema AND p.prokind = 'f' AND NOT EXISTS (SELECT 1 FROM pg_depend d "
    r"WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e') "
    r"AND pg_get_functiondef(p.oid) ~* '\mcase_id\M|\mcases\M|\mp_case\M' ORDER BY 1"
)
CASE_TRIGGERS: Final = (
    r"SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
    r"JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema "
    r"AND NOT t.tgisinternal AND pg_get_triggerdef(t.oid) ~* '\mcase_id\M' ORDER BY 1"
)


async def names(database: Database, query: str) -> list[str]:
    async with database.engine.connect() as connection:
        return list(await connection.scalars(text(query), {"schema": database.schema}))


async def tables_present(database: Database, tables: Iterable[str]) -> list[str]:
    """The sorted subset of tables that exist in the database's schema."""
    async with database.engine.connect() as connection:
        return sorted(
            [
                table
                for table in tables
                if await connection.scalar(
                    text(TABLE_EXISTS), {"schema": database.schema, "table": table}
                )
            ]
        )


def grep_case_keys(root: Path, *trees: str) -> list[str]:
    """What `grep -rnwE 'case_id|caseId' <trees>` prints in root, including only CODE_FILES."""
    hits: list[str] = []
    for tree in trees:
        if not (root / tree).is_dir():
            raise FileNotFoundError(root / tree)
        for path in sorted((root / tree).rglob("*")):
            if path.name.endswith(CODE_FILES) and path.is_file():
                name = path.relative_to(root).as_posix()
                hits += [
                    f"{name}:{number}:{line.decode(errors='replace')}"
                    for number, line in enumerate(path.read_bytes().split(b"\n"), start=1)
                    if CASE_KEY.search(line)
                ]
    return hits


async def test_no_column_names_a_case(fresh: Database) -> None:
    # Given a fresh schema
    # When its columns are searched for "case"
    columns = await names(fresh, CASE_COLUMNS)

    # Then none is found, case_id included
    assert columns == []


async def test_no_cases_table_and_no_case_named_objects(fresh: Database) -> None:
    # Given a fresh schema
    # When its cases table is looked up, and its tables, indexes and constraints are searched for
    # "case"
    async with fresh.engine.connect() as connection:
        cases_gone = await connection.scalar(text(CASES_GONE), {"schema": fresh.schema})
    found = {
        "tables": await names(fresh, CASE_TABLES),
        "indexes": await names(fresh, CASE_INDEXES),
        "constraints": await names(fresh, CASE_CONSTRAINTS),
    }

    # Then there is no cases table, and nothing else carries a case in its name
    assert cases_gone is True
    assert found == {"tables": [], "indexes": [], "constraints": []}


async def test_no_function_or_trigger_reads_a_case_key(fresh: Database) -> None:
    # Given a fresh schema
    # When its own functions and triggers are searched for a case key (SQL's CASE WHEN is no
    # match for these words)
    found = {
        "functions": await names(fresh, CASE_FUNCTIONS),
        "triggers": await names(fresh, CASE_TRIGGERS),
    }

    # Then none reads one
    assert found == {"functions": [], "triggers": []}


def test_no_code_file_in_src_tests_or_web_src_names_a_case_key() -> None:
    # Given the .py, .ts, .tsx and .mjs files under src, tests and web/src, but this module
    # When they are searched as grep -rnwE 'case_id|caseId' src tests web/src would search them
    hits = grep_case_keys(APP, *CODE_TREES)

    # Then none names a case key
    assert [hit for hit in hits if not hit.startswith(f"{THIS_MODULE}:")] == []


def test_the_case_key_grep_finds_whole_words_in_code_files_only(tmp_path: Path) -> None:
    # Given code and other files in two trees, some naming a case key as a whole word, and a code
    # file in a third tree
    planted = {
        "src/a/one.py": "first\nmy_case_id = case_id\n",
        "src/two.ts": "const { caseId } = props;\n",
        "tests/.hidden/three.mjs": "export const key = 'case_id';\n",
        "tests/four.tsx": "<Row caseId={id} />\n",
        "tests/near.py": "case_ids my_case_id case_id2 caseIdx xcaseId case_record case-timeline\n",
        "tests/notes.md": "case_id\n",
        "tests/stub.pyi": "case_id\n",
        "docs/five.py": "case_id\n",
    }
    for name, content in planted.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(content)

    # When the two trees are searched
    hits = grep_case_keys(tmp_path, "src", "tests")

    # Then only the whole words in .py, .ts, .tsx and .mjs files are found, on their own lines
    assert hits == [
        "src/a/one.py:2:my_case_id = case_id",
        "src/two.ts:1:const { caseId } = props;",
        "tests/.hidden/three.mjs:1:export const key = 'case_id';",
        "tests/four.tsx:1:<Row caseId={id} />",
    ]


def test_the_case_key_grep_searches_web_src(tmp_path: Path) -> None:
    # Given a case key in a web/src code file, a web/src note, a web/scripts code file, and clean
    # src and tests trees
    planted = {
        "src/keep.py": "ok\n",
        "tests/keep.py": "ok\n",
        "web/src/app.tsx": "const { caseId } = props;\n",
        "web/src/notes.md": "case_id\n",
        "web/scripts/tool.mjs": "export const key = 'case_id';\n",
    }
    for name, content in planted.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(content)

    # When the code trees are searched
    hits = grep_case_keys(tmp_path, *CODE_TREES)

    # Then only the web/src code file is found: other web trees and non-code files are not searched
    assert hits == ["web/src/app.tsx:1:const { caseId } = props;"]


async def test_no_retired_or_case_era_table_exists(fresh: Database) -> None:
    # Given a fresh schema
    # When the case-era tables and every retired table are looked up
    found = await tables_present(fresh, sorted({*CASE_ERA_TABLES, *RETIRED_TABLES}))

    # Then none exists
    assert found == []


async def test_the_table_probe_finds_a_planted_table(fresh: Database) -> None:
    # Given a fresh schema holding a planted marking_clearances table
    async with fresh.engine.begin() as connection:
        schema = fresh.schema.replace('"', '""')
        await connection.execute(text(f'CREATE TABLE "{schema}".marking_clearances (id integer)'))

    # When the case-era tables are looked up
    found = await tables_present(fresh, CASE_ERA_TABLES)

    # Then the probe finds exactly the planted one
    assert found == ["marking_clearances"]
