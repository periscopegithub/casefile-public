"""Pins and helpers shared by the Task 18 entities tests (contract section 4.0).

Not a test module, so it raises RuntimeError: pytest does not rewrite its asserts.
"""

from collections.abc import Callable, Sequence
from datetime import date
from functools import cache
from typing import Any, Final

import httpx
from seed_support import SOMCHAI, TAN
from sqlalchemy import text

from harbor.config import Settings
from harbor.database import Database
from harbor.ontograph_seed import Seed, build_seed
from harbor.ontograph_seed_source import bundled_snapshot
from harbor.ontology_contracts import NAME_KEY, PropertyAssertion, PropertyValue
from harbor.ontology_writes import Cause, add_assertions
from harbor.source_policy import SourcePolicy, displayed, effective_readable

__all__ = ["SOMCHAI", "TAN"]

AHMAD: Final = "cmnytbpu2000jn4d2xeeimudw"  # Ahmad bin Ismail (ana sees him)
TAN_SOMCHAI_TEXT: Final = "cmnytbpww00bin4d2l8nq1pym"  # their common neighbour (a Text)
FIRST_CASE: Final = "cmnytbpwn00ayn4d2n4k3iebk"  # a case_record ana can't see
SENT_BY_TAN: Final = "cmnytbpyh00l3n4d2hyr1yj6m"  # Text -> Tan, SENT_BY (directional)
JADE_CONSTRUCTION: Final = "cmnytbpxj00fdn4d2mci1tr35"  # Jade Construction Pte Ltd
TANS_PHONE: Final = "cmnytbpvs006zn4d23aaapgr4"  # the phone Tan USES (2025-06-10)
ANAS_PHONE: Final = "cmnytbpvs0068n4d2u5rx2aly"  # +65 8123 4567, visible to ana
TANS_VEHICLE: Final = "cmnytbpv80040n4d28kf8ozhp"  # VIN SGVIN2024TAN00001
TANS_VIN: Final = "SGVIN2024TAN00001"
ANA_SOURCES: Final = frozenset({"seed-cnb-surveillance", "seed-spf", "T0003"})
ANA_LABELS: Final = frozenset({"CNB Surveillance", "SPF", "Intel unit Singapore APAC (T0003)"})
CARA_KPIS: Final = (
    ("person", "Person", 40),
    ("organization", "Organization", 10),
    ("vehicle", "Vehicle", 20),
    ("account", "Account", 15),
    ("phone", "Phone", 30),
    ("address", "Address", 20),
    ("case_record", "Case", 5),
    ("text", "Text", 25),
)
ANA_KPIS: Final = (
    ("person", "Person", 21),
    ("organization", "Organization", 0),
    ("vehicle", "Vehicle", 0),
    ("account", "Account", 0),
    ("phone", "Phone", 30),
    ("address", "Address", 20),
    ("case_record", "Case", 0),
    ("text", "Text", 0),
)
CARA_LINKS: Final = 200
ANA_LINKS: Final = 48
ANA_TAN_TIMELINE: Final = (  # (link id, type, date)
    ("cmnytbpyh00gzn4d2v6eaiv68", "uses", "2025-06-10"),
    ("cmnytbpyh00gfn4d2satqb3q0", "belongs_to", "2024-05-20"),
    ("cmnytbpyh00gen4d2gcb6jwhy", "belongs_to", "2024-03-15"),
    ("cmnytbpyh00hmn4d24jx5oe3m", "resides_at", "2024-02-01"),
    ("cmnytbpyh00hln4d2nh6cq6e1", "resides_at", "2024-01-25"),
    ("cmnytbpyh00gdn4d21b8zzn2k", "belongs_to", "2024-01-20"),
)
CARA_TAN_LINKS: Final = 21
ANA_EVIDENCE: Final = 310  # seed-cnb-surveillance 176 + seed-spf 134
ALL_EVIDENCE: Final = 815
PERSON_COLUMNS: Final = ("name", "nationality", "dateOfBirth", "gender", "idType", "idNumber")
PERSON_LABELS: Final = ("Name", "Nationality", "Date of Birth", "Gender", "ID Type", "ID Number")
UNSORTABLE: Final = {"detail": "You can't sort by that column."}
UNKNOWN_TYPE: Final = {"detail": "Unknown entity type."}
SIGN_IN: Final = {"detail": "Sign in to access this workspace"}
NO_TEAM: Final = {"detail": "Ask a system admin to assign you to a Team."}
OBJECT_NOT_FOUND: Final = {"detail": "Object not found"}


@cache
def seed() -> Seed:
    return build_seed(bundled_snapshot())


def seeded_candidates() -> list[PropertyAssertion]:
    ontology = seed().workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    return list(ontology.assertions)


def seeded_ids(type_id: str) -> set[str]:
    ontology = seed().workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    return {record.id for record in ontology.objects if record.type_id == type_id}


def containing(type_id: str, keys: Sequence[str], needle: str) -> set[str]:
    """Seeded objects of the type with a candidate of these keys that contains the text."""
    wanted = seeded_ids(type_id)
    return {
        c.object_id
        for c in seeded_candidates()
        if c.object_id in wanted
        and c.property_name in keys
        and isinstance(c.value, str)
        and needle.lower() in c.value.lower()
    }


async def plant(settings: Settings, *candidates: PropertyAssertion) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await add_assertions(
                session,
                list(candidates),
                Cause("test", "test", "task-18", candidates[0].data_source_id),
            )
    finally:
        await database.close()


def candidate(
    object_id: str, key: str, value: PropertyValue, source: str, source_date: date
) -> PropertyAssertion:
    return PropertyAssertion(
        id=f"T18-{object_id}-{key}-{source}",
        object_id=object_id,
        property_name=key,
        value=value,
        data_source_id=source,
        source_date=source_date,
    )


async def db_order(settings: Settings, values: Sequence[str]) -> list[str]:
    """The values sorted by the database collation, as ORDER BY sorts them."""
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            rows = await connection.scalars(
                text("SELECT v FROM unnest(CAST(:values AS text[])) AS v ORDER BY v"),
                {"values": list(values)},
            )
            return list(rows)
    finally:
        await database.close()


def ok(response: httpx.Response) -> Any:
    if response.status_code != 200:
        raise RuntimeError(f"{response.request.url}: {response.status_code} {response.text}")
    return response.json()


async def entities(client: httpx.AsyncClient, **body: Any) -> dict[str, Any]:
    payload = {"type_id": "person", "page": 1, "per_page": 50} | body
    return ok(await client.post("/api/entities/query", json=payload))


async def every_row(client: httpx.AsyncClient, **body: Any) -> list[dict[str, Any]]:
    """Every row of the query, page by page (50 a page)."""
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        found = await entities(client, **body, page=page, per_page=50)
        rows += found["items"]
        if len(rows) >= found["total"] or not found["items"]:
            return rows
        page += 1


def runs(rows: Sequence[Any], key: Callable[[Any], Any]) -> list[list[Any]]:
    """Consecutive rows that share a key, in order."""
    grouped: list[list[Any]] = []
    for row in rows:
        if grouped and key(grouped[-1][0]) == key(row):
            grouped[-1].append(row)
        else:
            grouped.append([row])
    return grouped


async def names_then_ids(
    settings: Settings, rows: Sequence[dict[str, Any]], *, descending: bool = False
) -> bool:
    """Whether the rows follow their names in database order, equal names by id ascending."""
    names = [row["name"] for row in rows]
    expected = await db_order(settings, names)
    if descending:
        expected.reverse()
    if names != expected:
        return False
    for run in runs(rows, lambda row: row["name"]):
        ids = [row["id"] for row in run]
        if ids != await db_order(settings, ids):
            return False
    return True


def visible_for(readable: frozenset[str]) -> set[str]:
    """Seeded objects with a displayed name for this reader's effective sources."""
    policy = SourcePolicy(effective_readable(readable))
    ontology = seed().workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    names: dict[str, list[PropertyAssertion]] = {}
    for c in ontology.assertions:
        if c.property_name == NAME_KEY:
            names.setdefault(c.object_id, []).append(c)
    return {
        record.id
        for record in ontology.objects
        if displayed(names.get(record.id, []), record.pinned, policy) is not None
    }


async def needs_a_member(
    clients: Callable[[str], httpx.AsyncClient], method: str, url: str, body: Any = None
) -> None:
    """No token answers 401, and zoe (no Team) answers the D6 403 sentence."""
    anonymous = clients("ana").build_request(method, url, json=body)
    del anonymous.headers["Authorization"]
    refused = await clients("ana").send(anonymous)
    if (refused.status_code, refused.json()) != (401, SIGN_IN):
        raise RuntimeError(f"{method} {url} without a token: {refused.status_code} {refused.text}")
    zoe = await clients("zoe").request(method, url, json=body)
    if (zoe.status_code, zoe.json()) != (403, NO_TEAM):
        raise RuntimeError(f"{method} {url} as zoe: {zoe.status_code} {zoe.text}")
