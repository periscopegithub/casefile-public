from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from harbor.ontograph_seed_source import SourceError, bundled_snapshot, parse_snapshot

DATA = Path(__file__).parents[1] / "src/harbor/data/ontograph-seed"
SHA256 = "baa3dc0ad44f9ba265a4d37b95faabcf48133e19dfbac065742b97f7ffb4952b"
LICENSE_SHA256 = "db9e34fcc29ffd57014ce37c9607a295fea64a32910594b3e7be6124f3756746"
TRUNCATE = (
    'TRUNCATE "Edge", "attribute_values", "texts", "Account", "Phone", "Vehicle", '
    '"Address", "Organization", "cases", "Person", "edge_type_definitions" CASCADE;'
)


def test_exact_counts_when_bundled_export_is_parsed() -> None:
    # Given / When
    snapshot = bundled_snapshot()
    # Then
    counts = Counter(row.table for row in snapshot.rows)
    assert counts.pop("Edge") == 200
    assert counts.pop("attribute_values") == 407
    assert counts.pop("edge_type_definitions") == 17
    assert sum(counts.values()) == 165
    assert len(snapshot.rows) == 789
    assert len({row.locator for row in snapshot.rows}) == 789
    assert all(row.statement.startswith("INSERT INTO") for row in snapshot.rows)
    assert all(row.statement in snapshot.raw_sql for row in snapshot.rows)
    person = next(row for row in snapshot.rows if row.table == "Person")
    assert person.values["name"] == "Tan Wei Ming"
    assert person.values["aliases"] == ["The Dragon", "Ah Ming"]
    assert person.values["properties"] == {"riskLevel": "critical", "surveillanceActive": True}


def test_bytes_and_license_when_bundled_are_unchanged() -> None:
    # Given
    raw = (DATA / "seed-cloud.sql").read_bytes()
    # When
    snapshot = bundled_snapshot()
    # Then
    assert sha256(raw).hexdigest() == SHA256 == snapshot.sha256
    assert snapshot.raw_sql.encode("utf-8") == raw
    assert sha256((DATA / "LICENSE").read_bytes()).hexdigest() == LICENSE_SHA256


def test_deterministic_json_when_parsed_repeatedly() -> None:
    # Given
    raw = (DATA / "seed-cloud.sql").read_bytes()
    expected = parse_snapshot(raw).model_dump_json()
    # When
    actual = parse_snapshot(raw).model_dump_json()
    # Then
    assert actual == expected


def test_literals_when_strings_contain_sql_punctuation() -> None:
    # Given
    statement = """INSERT INTO "Person" ("id", "name", "aliases", "properties", "notes")
VALUES ('p1', 'O''Brien, -- /* ; \\path
second line', ARRAY['a,b', 'it''s', NULL],
'{"nested":[1,true,null,{"quote":"it''s","text":"a,b;"}]}'::JSONB, NULL),
('p2', '', '{}'::TEXT[], '{"empty":{}}'::jsonb, '');"""
    raw = ("-- ignored SELECT 1;\n" + TRUNCATE + "\n/* DROP TABLE x; */\n" + statement).encode()
    # When
    snapshot = parse_snapshot(raw)
    # Then
    first, second = snapshot.rows
    assert first.values == {
        "id": "p1",
        "name": "O'Brien, -- /* ; \\path\nsecond line",
        "aliases": ["a,b", "it's", None],
        "properties": {"nested": [1, True, None, {"quote": "it's", "text": "a,b;"}]},
        "notes": None,
    }
    assert second.values == {
        "id": "p2",
        "name": "",
        "aliases": [],
        "properties": {"empty": {}},
        "notes": "",
    }
    assert first.statement == second.statement == statement
    assert first.locator != second.locator


def test_scalars_when_numeric_boolean_and_null_values_are_present() -> None:
    # Given
    raw = b'INSERT INTO "Address" ("geoX", "geoY", "notes") VALUES (-12.5e+2, +3, NULL);'
    # When
    row = parse_snapshot(raw).rows[0]
    # Then
    assert row.values == {"geoX": -1250.0, "geoY": 3, "notes": None}


@pytest.mark.parametrize("literal, expected", [("TRUE", True), ("FALSE", False), ("NULL", None)])
def test_boolean_when_export_literal_is_present(literal: str, expected: bool | None) -> None:
    # Given
    raw = b'INSERT INTO "Edge" ("isDirectional") VALUES (' + literal.encode() + b");"
    # When
    snapshot = parse_snapshot(raw)
    # Then
    assert snapshot.rows[0].values["isDirectional"] is expected


@pytest.mark.parametrize(
    "raw",
    [
        b"SELECT 1;",
        b"BEGIN;",
        b"COMMIT;",
        b"DROP TABLE Person;",
        b'INSERT INTO "unknown" ("id") VALUES (1);',
        b'INSERT INTO "Person" ("unknown") VALUES (1);',
        b'INSERT INTO "Person" ("sourceId") VALUES (1);',
        b'INSERT INTO "Person" ("id", "id") VALUES (1, 2);',
        b'INSERT INTO "Person" ("id", "name") VALUES (1);',
        b'INSERT INTO "Person" ("id") VALUES (1, 2);',
        b'INSERT INTO "Person" ("id") VALUES (now());',
        b'INSERT INTO "Person" ("id") VALUES ((SELECT 1));',
        b'INSERT INTO "Person" ("id") VALUES (1+2);',
        b'INSERT INTO "Person" ("id") VALUES (1) RETURNING *;',
        b'INSERT INTO "Person" ("id") VALUES (1); SELECT 1;',
        b'INSERT INTO "Person" ("id") VALUES (1)',
        b'INSERT INTO "Person" ("id") VALUES (1); garbage',
        b'INSERT INTO "Person" ("id") VALUES ($$code$$);',
        b'INSERT INTO "Person" ("id") VALUES (\'x\'::regclass);',
        b'INSERT INTO "Person" ("id") VALUES (\'unterminated);',
        b'INSERT INTO "Person" ("id") VALUES (1e999);',
        b'INSERT INTO "Person" ("properties") VALUES (\'{bad}\'::jsonb);',
        b'INSERT INTO "Person" ("properties") VALUES (\'{"n":NaN}\'::jsonb);',
        b'TRUNCATE "Person" CASCADE;',
        b"/* unfinished",
        b"\xff",
        b"\x00",
    ],
)
def test_rejected_when_input_is_outside_data_grammar(raw: bytes) -> None:
    # Given / When / Then
    with pytest.raises(SourceError):
        parse_snapshot(raw)


def test_no_rows_when_only_comments_and_exported_truncate_are_present() -> None:
    # Given
    raw = ("/* inert */" + TRUNCATE + "-- trailing comment").encode()
    # When
    snapshot = parse_snapshot(raw)
    # Then
    assert snapshot.rows == []


def test_comments_when_blocks_are_nested_and_lines_end_with_cr() -> None:
    # Given
    raw = (
        b'/* outer /* SELECT 1; */ still comment */-- line\rINSERT INTO "Person" ("id") VALUES (1);'
    )
    # When
    snapshot = parse_snapshot(raw)
    # Then
    assert [row.values for row in snapshot.rows] == [{"id": 1}]


@pytest.mark.parametrize("count", [1, 2000])
def test_row_limit_when_at_or_below_bound(count: int) -> None:
    # Given
    raw = b'INSERT INTO "Person" ("id") VALUES ' + b",".join([b"('p')"] * count) + b";"
    # When
    snapshot = parse_snapshot(raw)
    # Then
    assert len(snapshot.rows) == count


@pytest.mark.parametrize(
    "raw",
    [
        b" " * (2 * 1024 * 1024 + 1),
        b'INSERT INTO "Person" ("id") VALUES ' + b",".join([b"('p')"] * 2001) + b";",
        b'INSERT INTO "Person" ("id") VALUES (1);' * 2001,
        b'INSERT INTO "Person" ("id") VALUES (' + b"9" * 10000 + b");",
        b'INSERT INTO "Person" ("aliases") VALUES ('
        + b"ARRAY[" * 1000
        + b"1"
        + b"]" * 1000
        + b");",
        b'INSERT INTO "Person" ("properties") VALUES (\''
        + b"[" * 1000
        + b"1"
        + b"]" * 1000
        + b"'::jsonb);",
    ],
)
def test_rejected_when_resource_bound_is_exceeded(raw: bytes) -> None:
    # Given / When / Then
    with pytest.raises(SourceError):
        parse_snapshot(raw)


def test_byte_limit_when_exactly_at_bound() -> None:
    # Given
    raw = b" " * (2 * 1024 * 1024)
    # When
    snapshot = parse_snapshot(raw)
    # Then
    assert snapshot.rows == []


def test_frozen_when_row_field_is_reassigned() -> None:
    # Given
    row = parse_snapshot(b'INSERT INTO "Person" ("id") VALUES (1);').rows[0]
    # When / Then
    with pytest.raises(ValidationError, match="frozen"):
        row.table = "Edge"
