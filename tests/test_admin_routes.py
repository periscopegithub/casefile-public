"""Task 16: the system-admin org API under /api/admin (contract section 4.1)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

import anyio
import httpx
import org_fixture
import pytest
from fastapi.routing import APIRoute
from qa_graph import load_qa_graph
from route_inventory import ROUTES, C
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from test_approval_paths import (
    CANNOT_APPROVE,
    NO_TEAM,
    NOT_SET_UP,
    ok,
    propose,
    refused,
    update_team_function,
    write,
)

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database, lock_workspace
from harbor.main import create_app
from harbor.org_rows import OrgEventRow

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
ADMIN: Final = "/api/admin"
ACTOR: Final = org_fixture.ACTOR
ADMINS_ONLY: Final = "System admins only."
UNKNOWN_TEAM: Final = "That Team doesn't exist."
UNKNOWN_USER: Final = "That user doesn't exist."
TEAM_CHANGED: Final = "Someone changed this Team; reload."
ACCESS_CHANGED: Final = "Someone changed this Team's access; reload."
REMOVED_LOCKED: Final = "A removed Team can't be changed."
JOIN_REMOVED: Final = "Users can't join a removed Team."
LAST_ADMIN: Final = "At least one active system admin must remain."
ROOT_REFUSAL: Final = "The root Team can't be removed."
HAS_CHILDREN: Final = "A Team with active child Teams can't be removed."
HAS_USERS: Final = "A Team with active users can't be removed."
ALREADY_REMOVED: Final = "That Team is already removed."
NO_APPROVER_ABOVE: Final = (
    "No Team above this one can approve its changes; only global approvers can."
)
LABELS: Final = {
    "T0001": "Head office Global Global (T0001)",
    "T0002": "Narcotics Singapore APAC (T0002)",
    "T0003": "Intel unit Singapore APAC (T0003)",
    "T0004": "Financial crime Singapore APAC (T0004)",
    "T0005": "Compliance Global Global (T0005)",
    "T0006": "Audit Hong Kong APAC (T0006)",
}
SEEDS: Final = (  # D7: by label, case-insensitively
    ("seed-cnb-informant", "CNB Informant"),
    ("seed-cnb-surveillance", "CNB Surveillance"),
    ("seed-text-cnb-informant", "cnb-informant"),
    ("seed-text-cnb-intercept", "cnb-intercept"),
    ("seed-text-forensic-report", "forensic-report"),
    ("seed-ica", "ICA"),
    ("seed-text-ica-intelligence", "ica-intelligence"),
    ("seed-interpol-red-notice", "Interpol Red Notice"),
    ("seed-text-interpol-alert", "interpol-alert"),
    ("seed-mas-tip-off", "MAS Tip-off"),
    ("seed-text-mas-str", "mas-str"),
    ("seed-ontograph-seed", "Ontograph seed"),
    ("seed-osint", "OSINT"),
    ("seed-spf", "SPF"),
    ("seed-text-spf-surveillance", "spf-surveillance"),
)
SEED_IDS: Final = tuple(source_id for source_id, _ in SEEDS)
TEAM_ORDER: Final = ("T0006", "T0004", "T0003", "T0002", "T0005", "T0001")  # D6 sort key
SOURCE_LABELS: Final = {**dict(SEEDS), **LABELS}
CYBER: Final = {"department": "Cyber", "market": "Hong Kong", "region": "APAC"}
CYBER_LABEL: Final = "Cyber Hong Kong APAC (T0007)"


def item(source_id: str, label: str | None = None) -> dict[str, str]:
    return {"id": source_id, "label": SOURCE_LABELS[source_id] if label is None else label}


def items(ids: list[str] | tuple[str, ...]) -> list[dict[str, str]]:
    return [item(source_id) for source_id in ids]


async def events(settings: Settings) -> list[tuple[str, str, str, dict[str, Any]]]:
    async def read(session: AsyncSession) -> list[tuple[str, str, str, dict[str, Any]]]:
        rows = await session.execute(
            select(
                OrgEventRow.actor, OrgEventRow.kind, OrgEventRow.target, OrgEventRow.payload
            ).order_by(OrgEventRow.id)
        )
        return [tuple(row) for row in rows]

    return await write(settings, read)


async def org_rows(settings: Settings) -> dict[str, list[tuple[Any, ...]]]:
    statements = {
        "teams": "SELECT id, parent_id, department, market, region, function, version, "
        "access_version, removed_at FROM teams ORDER BY id",
        "users": "SELECT staff_id, display_name, sign_in_email, team_id, is_admin, active, "
        "version FROM users ORDER BY staff_id",
        "grants": "SELECT team_id, source_id FROM team_source_access ORDER BY 1, 2",
        "sources": "SELECT id, kind, label, team_id FROM data_sources ORDER BY id",
        "events": "SELECT count(*) FROM admin_events",
    }

    async def read(session: AsyncSession) -> dict[str, list[tuple[Any, ...]]]:
        return {
            name: [tuple(row) for row in await session.execute(text(statement))]
            for name, statement in statements.items()
        }

    return await write(settings, read)


async def new_team(
    settings: Settings, parent_id: str, function: str = "read", **fields: str
) -> str:
    async def create(session: AsyncSession) -> str:
        created = await org_store.create_team(
            session, ACTOR, parent_id=parent_id, function=function, **{**CYBER, **fields}
        )
        return created.node.id

    return await write(settings, create)


async def remove_team(settings: Settings, team_id: str) -> None:
    async def remove(session: AsyncSession) -> None:
        record = await org_store.team_record(session, team_id)
        assert record is not None
        await org_store.remove_team(session, ACTOR, team_id, expected_version=record.version)

    await write(settings, remove)


async def removed_team(settings: Settings, parent_id: str) -> str:
    team_id = await new_team(settings, parent_id)
    await remove_team(settings, team_id)
    return team_id


async def grant(settings: Settings, team_id: str, source_id: str) -> None:
    await write(settings, lambda session: org_fixture.grant_source(session, team_id, source_id))


def walk(team: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = {team["id"]: team}
    for child in team["children"]:
        found.update(walk(child))
    return found


async def org_chart(client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    return walk(ok(await client.get(f"{ADMIN}/org"))["root"])


async def access(client: httpx.AsyncClient, team_id: str) -> dict[str, Any]:
    return ok(await client.get(f"{ADMIN}/teams/{team_id}/access"))


def checked(view: dict[str, Any]) -> list[str]:
    return [i["id"] for section in view["sections"] for i in section["items"] if i["checked"]]


def section_items(view: dict[str, Any], title: str) -> list[dict[str, Any]]:
    return next(section["items"] for section in view["sections"] if section["title"] == title)


async def users(client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    return {user["staff_id"]: user for user in ok(await client.get(f"{ADMIN}/users"))}


Prepared = tuple[str, dict[str, Any] | None]


@dataclass(frozen=True)
class Case:
    method: str
    route: str
    prepare: Callable[[Settings], Awaitable[Prepared]]
    status: int = 200


async def fixed(url: str, body: dict[str, Any] | None = None) -> Prepared:
    return url, body


async def team_patch(settings: Settings) -> Prepared:
    record = await write(settings, lambda session: org_store.team_record(session, "T0004"))
    return f"{ADMIN}/teams/T0004", {"expected_version": record.version, "department": "Fraud"}


async def team_delete(settings: Settings) -> Prepared:
    team_id = await new_team(settings, "T0004")
    return f"{ADMIN}/teams/{team_id}?expected_version=1", None


async def user_patch(settings: Settings) -> Prepared:
    record = await write(settings, lambda session: org_store.user_record(session, "ana"))
    return f"{ADMIN}/users/ana", {"expected_version": record.version, "display_name": "Ana L"}


NEW_TEAM: Final = {"parent_id": "T0004", **CYBER, "function": "read"}
KIM: Final = {"staff_id": "kim", "display_name": "Kim Lee", "is_admin": False}
CASES: Final = (
    Case("GET", f"{C}/admin/org", lambda _: fixed(f"{ADMIN}/org")),
    Case("POST", f"{C}/admin/teams", lambda _: fixed(f"{ADMIN}/teams", NEW_TEAM), 201),
    Case("PATCH", f"{C}/admin/teams/{{team_id}}", team_patch),
    Case("DELETE", f"{C}/admin/teams/{{team_id}}", team_delete),
    Case("GET", f"{C}/admin/users", lambda _: fixed(f"{ADMIN}/users")),
    Case("POST", f"{C}/admin/users", lambda _: fixed(f"{ADMIN}/users", KIM), 201),
    Case("PATCH", f"{C}/admin/users/{{staff_id}}", user_patch),
    Case(
        "GET",
        f"{C}/admin/teams/{{team_id}}/access",
        lambda _: fixed(f"{ADMIN}/teams/T0002/access"),
    ),
    Case(
        "PUT",
        f"{C}/admin/teams/{{team_id}}/access",
        lambda _: fixed(
            f"{ADMIN}/teams/T0003/access",
            {"expected_access_version": 2, "source_ids": ["seed-ica"]},
        ),
    ),
    Case(
        "POST",
        f"{C}/admin/teams/{{team_id}}/access/replicate",
        lambda _: fixed(f"{ADMIN}/teams/T0001/access/replicate", {"mode": "children"}),
    ),
    Case(
        "GET",
        f"{C}/admin/teams/{{team_id}}/warnings",
        lambda _: fixed(f"{ADMIN}/teams/T0001/warnings"),
    ),
)
ADMIN_KEYS: Final = {route for route in ROUTES if route[1].startswith(f"{C}/admin/")}


def test_the_route_table_covers_every_admin_route() -> None:
    # Given the request table of the next test
    # Then it names exactly the inventory's /api/admin routes
    assert sorted((case.method, case.route) for case in CASES) == sorted(ADMIN_KEYS)
    assert len(ADMIN_KEYS) == 11


@pytest.mark.parametrize("case", CASES, ids=[f"{c.method} {c.route}" for c in CASES])
async def test_every_admin_route_refuses_ana_and_serves_local_developer(
    settings: Settings, client_as: Clients, case: Case
) -> None:
    # Given a valid request for the route
    url, body = await case.prepare(settings)
    before = await org_rows(settings)

    # When ana sends it
    answer = await client_as("ana").request(case.method, url, json=body)

    # Then she is refused and nothing changed
    refused(answer, 403, ADMINS_ONLY)
    assert await org_rows(settings) == before

    # And local-developer is served
    served = await client_as("local-developer").request(case.method, url, json=body)
    assert served.status_code == case.status, served.text
    if case.route == f"{C}/admin/teams" and case.method == "POST":
        assert served.json()["id"] == "T0007"


async def test_the_admin_gate_answers_by_identity(settings: Settings, client_as: Clients) -> None:
    requests = (
        ("GET", f"{ADMIN}/org", None),
        (
            "PUT",
            f"{ADMIN}/teams/T0003/access",
            {"expected_access_version": 2, "source_ids": ["seed-spf"]},
        ),
    )
    for method, url, body in requests:
        # Given a request without an Authorization header
        anonymous = client_as("ana").build_request(method, url, json=body)
        del anonymous.headers["Authorization"]

        # Then it is not signed in
        refused(await client_as("ana").send(anonymous), 401, "Sign in to access this workspace")

        # And ida (inactive) is not set up, and non-admins with Teams are refused
        refused(await client_as("ida").request(method, url, json=body), 403, NOT_SET_UP)
        for staff_id in ("vic", "ben", "cara"):
            answer = await client_as(staff_id).request(method, url, json=body)
            refused(answer, 403, ADMINS_ONLY)

    # And zoe, an admin without a Team, is served by the admin API
    assert (await client_as("zoe").get(f"{ADMIN}/org")).status_code == 200
    put = await client_as("zoe").put(
        f"{ADMIN}/teams/T0003/access",
        json={"expected_access_version": 2, "source_ids": ["seed-spf"]},
    )
    assert put.status_code == 200, put.text

    # But not by a data route: the admin flag opens only the admin API and the session
    refused(await client_as("zoe").get("/api/workspace"), 403, NO_TEAM)

    # When zoe is deactivated and vic is moved out of every Team
    await write(settings, lambda session: org_fixture.deactivate(session, "zoe"))
    await write(settings, lambda session: org_fixture.revoke_member(session, "vic"))

    # Then the inactive admin is not set up, and the Team-less non-admin is still refused
    for method, url, body in requests:
        refused(await client_as("zoe").request(method, url, json=body), 403, NOT_SET_UP)
        refused(await client_as("vic").request(method, url, json=body), 403, ADMINS_ONLY)


async def test_every_admin_route_carries_the_admin_dependency(settings: Settings) -> None:
    # Given every APIRoute the app serves, included routers' routes too
    app = create_app(settings)
    gated: dict[tuple[str, str], bool] = {}
    routes = [("", route) for route in app.routes]
    while routes:
        prefix, route = routes.pop()
        included = getattr(route, "original_router", None)
        if included is not None:
            nested = prefix + route.include_context.prefix
            routes.extend((nested, child) for child in included.routes)
        path = prefix + getattr(route, "path", "")
        if isinstance(route, APIRoute) and path.startswith(f"{C}/admin/"):
            names: set[str] = set()
            pending = list(route.dependant.dependencies)
            while pending:
                dependency = pending.pop()
                pending.extend(dependency.dependencies)
                if dependency.call is not None:
                    names.add(getattr(dependency.call, "__name__", ""))
            for method in route.methods:
                gated[(method, path)] = "admin" in names

    # Then the walked admin routes are the inventory's, and each depends on `admin`
    assert sorted(gated) == sorted(ADMIN_KEYS)
    assert sorted(route for route, has_gate in gated.items() if not has_gate) == []


async def blocked_by(database: Database, pid: int) -> bool:
    async with database.sessions() as session:
        waiting = await session.scalar(
            text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
            {"pid": pid},
        )
        return bool(waiting)


async def test_a_write_rechecks_the_admin_under_the_org_lock(
    settings: Settings, client_as: Clients
) -> None:
    database = Database(settings)
    answers: list[httpx.Response] = []

    async def send() -> None:
        answers.append(
            await client_as("zoe").patch(
                f"{ADMIN}/users/ana", json={"expected_version": 1, "display_name": "Ana L"}
            )
        )

    try:
        async with database.sessions() as holder:
            # Given an open transaction that has demoted zoe and holds the org lock
            await org_store.update_user(holder, ACTOR, "zoe", expected_version=1, is_admin=False)
            pid = await holder.scalar(text("SELECT pg_backend_pid()"))
            assert isinstance(pid, int)

            # When zoe's edit of ana waits on that lock, and then the demotion commits
            async with anyio.create_task_group() as group:
                group.start_soon(send)
                with anyio.fail_after(10):
                    while not answers and not await blocked_by(database, pid):
                        await anyio.sleep(0.05)
                await holder.commit()

        # Then zoe is refused, and ana keeps her name
        refused(answers[0], 403, ADMINS_ONLY)
        record = await write(settings, lambda session: org_store.user_record(session, "ana"))
        assert record.display_name == "Ana"
    finally:
        await database.close()


def chart_team(
    team_id: str,
    parent_id: str | None,
    function: str,
    members: int,
    refusal: str,
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    department, market, region = (
        ("Head office", "Global", "Global")
        if team_id == "T0001"
        else org_fixture.D16_FIELDS[team_id]
    )
    return {
        "id": team_id,
        "parent_id": parent_id,
        "label": LABELS[team_id],
        "department": department,
        "market": market,
        "region": region,
        "function": function,
        "active_members": members,
        "version": 1,
        "removed": False,
        "remove_refusal": refusal,
        "children": children,
    }


async def test_the_org_chart_is_the_d16_tree_in_d6_order(client_as: Clients) -> None:
    # When local-developer reads the org chart of D16
    chart = ok(await client_as("local-developer").get(f"{ADMIN}/org"))

    # Then it is the D16 tree, siblings in D6 order, with counts, versions and refusals
    intel = chart_team("T0003", "T0002", "read", 1, HAS_USERS, [])
    audit = chart_team("T0006", "T0005", "global_approver", 1, HAS_USERS, [])
    assert chart == {
        "root": chart_team(
            "T0001",
            None,
            "read_approve",
            2,
            ROOT_REFUSAL,
            [
                chart_team("T0004", "T0001", "read", 1, HAS_USERS, []),
                chart_team("T0002", "T0001", "read_approve", 1, HAS_CHILDREN, [intel]),
                chart_team("T0005", "T0001", "global_approver", 1, HAS_CHILDREN, [audit]),
            ],
        )
    }


async def test_creating_a_team_adds_its_source_and_no_grants(
    settings: Settings, client_as: Clients
) -> None:
    admin = client_as("local-developer")
    body = {"parent_id": "T0002", "department": " Cyber ", "market": "Hong Kong"}
    body |= {"region": "APAC", "function": "read"}
    before = await org_rows(settings)

    # Given refused creations: they create nothing and consume no Team number
    refusals = (
        ({"function": "admin"}, "Function must be Read only, Read and approve or Global approver."),
        ({"parent_id": None}, "A new Team needs a parent Team."),
        ({"parent_id": "T0999"}, "The new parent Team doesn't exist."),
        ({"department": "d" * 81}, "Department must be 1 to 80 characters."),
    )
    for change, detail in refusals:
        refused(await admin.post(f"{ADMIN}/teams", json={**body, **change}), 422, detail)
    extra = await admin.post(f"{ADMIN}/teams", json={**body, "id": "T0099"})
    assert extra.status_code == 422, extra.text
    assert await org_rows(settings) == before

    # When local-developer adds Cyber under T0002
    created = await admin.post(f"{ADMIN}/teams", json=body)

    # Then it is T0007, stripped and labelled, with no members
    assert created.status_code == 201, created.text
    assert created.json() == {
        "id": "T0007",
        "parent_id": "T0002",
        "label": CYBER_LABEL,
        **CYBER,
        "function": "read",
        "active_members": 0,
        "version": 1,
        "removed": False,
        "remove_refusal": None,
    }

    # And the chart shows it under T0002, in D6 order
    chart = await org_chart(admin)
    assert [child["id"] for child in chart["T0002"]["children"]] == ["T0007", "T0003"]

    # And its own source exists, and nothing is granted to it or by it
    own = await access(admin, "T0007")
    assert own["own_source"] == {"id": "T0007", "label": CYBER_LABEL}
    assert checked(own) == []
    for team_id in ("T0002", "T0001"):
        teams = section_items(await access(admin, team_id), "Teams")
        assert {"id": "T0007", "label": CYBER_LABEL, "checked": False} in teams

    # And one team.created event names local-developer, T0007 and the stripped fields
    created_events = [event for event in await events(settings) if event[1] == "team.created"]
    assert created_events[-1] == (
        "local-developer",
        "team.created",
        "T0007",
        {"parent_id": "T0002", **CYBER, "function": "read"},
    )
    assert [event[2] for event in created_events].count("T0007") == 1

    # And a removed parent refuses a new child
    removed = await removed_team(settings, "T0004")
    refused(
        await admin.post(f"{ADMIN}/teams", json={**body, "parent_id": removed}),
        422,
        "A Team can't be added under a removed Team.",
    )


async def test_team_edits_are_version_checked_and_moves_use_the_org_rules_sentences(
    settings: Settings, client_as: Clients
) -> None:
    admin = client_as("local-developer")
    removed = await removed_team(settings, "T0005")

    async def patch(team_id: str, **body: Any) -> httpx.Response:
        return await admin.patch(f"{ADMIN}/teams/{team_id}", json=body)

    # Given a stale version and invalid moves, refused with the org_rules sentences
    refused(await patch("T0002", expected_version=2, function="read"), 409, TEAM_CHANGED)
    moves = (
        ("T0002", "T0003", "A Team can't move under one of its own descendants."),
        ("T0002", "T0002", "A Team can't move under itself."),
        ("T0001", "T0002", "The root Team can't move."),
        ("T0004", "T0999", "The new parent Team doesn't exist."),
        ("T0004", removed, "A Team can't move under a removed Team."),
    )
    for team_id, parent_id, detail in moves:
        refused(await patch(team_id, expected_version=1, parent_id=parent_id), 422, detail)
    refused(await patch(removed, expected_version=2, department="X"), 422, REMOVED_LOCKED)
    refused(
        await patch(removed, expected_version=2, parent_id="T0001"),
        422,
        "A removed Team can't move.",
    )
    before = len(await events(settings))

    # When T0004 moves under T0005
    moved = ok(await patch("T0004", expected_version=1, parent_id="T0005"))

    # Then its version is 2, the chart shows it there and one event records the move
    assert (moved["parent_id"], moved["version"]) == ("T0005", 2)
    chart = await org_chart(admin)
    assert "T0004" in [child["id"] for child in chart["T0005"]["children"]]
    assert (await events(settings))[before:] == [
        ("local-developer", "team.updated", "T0004", {"parent_id": ["T0001", "T0005"]})
    ]

    # And a PATCH that changes nothing keeps the version and records nothing
    assert ok(await patch("T0004", expected_version=2))["version"] == 2
    assert ok(await patch("T0004", expected_version=2, region="APAC"))["version"] == 2
    assert len(await events(settings)) == before + 1

    # And a rename relabels the Team in the chart and in other Teams' access lists
    renamed = ok(await patch("T0004", expected_version=2, department="Fraud"))
    assert (renamed["label"], renamed["version"]) == ("Fraud Singapore APAC (T0004)", 3)
    assert (await org_chart(admin))["T0004"]["label"] == "Fraud Singapore APAC (T0004)"
    teams = section_items(await access(admin, "T0001"), "Teams")
    assert {"id": "T0004", "label": "Fraud Singapore APAC (T0004)", "checked": True} in teams


async def test_a_function_change_applies_to_the_next_approval(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending proposal, which ben may approve
    await load_qa_graph(settings)
    proposal = await propose(client_as("ana"))
    queue = ok(await client_as("ben").get("/api/review/queue", params={"tab": "all"}))
    listed = next(entry for entry in queue["items"] if entry["id"] == proposal["id"])
    assert listed["can_approve"] is True
    review = f"/api/proposals/{proposal['id']}/review"

    # When T0002 becomes read only
    admin = client_as("local-developer")
    ok(await admin.patch(f"{ADMIN}/teams/T0002", json={"expected_version": 1, "function": "read"}))

    # Then ben's next review is refused at once
    refused(await client_as("ben").post(review, json={"decision": "approved"}), 403, CANNOT_APPROVE)

    # And once T0002 may approve again, ben's review goes through
    ok(
        await admin.patch(
            f"{ADMIN}/teams/T0002", json={"expected_version": 2, "function": "read_approve"}
        )
    )
    ok(await client_as("ben").post(review, json={"decision": "approved"}))


async def test_team_removal_is_soft_and_keeps_grants(
    settings: Settings, client_as: Clients
) -> None:
    admin = client_as("local-developer")

    async def delete(team_id: str, version: int) -> httpx.Response:
        return await admin.delete(f"{ADMIN}/teams/{team_id}", params={"expected_version": version})

    # Given Teams that can't be removed, and a stale version
    refused(await delete("T0001", 1), 422, ROOT_REFUSAL)
    refused(await delete("T0002", 1), 422, HAS_CHILDREN)
    refused(await delete("T0004", 1), 422, HAS_USERS)
    refused(await delete("T0004", 5), 409, TEAM_CHANGED)

    # When vic leaves T0004 and T0004 is removed
    ok(await admin.patch(f"{ADMIN}/users/vic", json={"expected_version": 1, "team_id": None}))
    removed = ok(await delete("T0004", 1))

    # Then the answer flags it removed, relabelled, at version 2
    label = "Financial crime Singapore APAC (T0004) (removed)"
    assert (removed["removed"], removed["label"], removed["version"]) == (True, label, 2)

    # And the chart keeps it, already removed
    chart = await org_chart(admin)
    assert (chart["T0004"]["removed"], chart["T0004"]["remove_refusal"]) == (True, ALREADY_REMOVED)

    # And T0001 still reads it, under its removed label
    teams = section_items(await access(admin, "T0001"), "Teams")
    assert {"id": "T0004", "label": label, "checked": True} in teams

    # And its Team, source and grant rows all stay
    rows = await org_rows(settings)
    assert any(row[0] == "T0004" and row[8] is not None for row in rows["teams"])
    assert ("T0004", "team", label, "T0004") in rows["sources"]
    assert ("T0004", "seed-mas-tip-off") in rows["grants"]
    assert ("T0001", "T0004") in rows["grants"]

    # And removing it again, or without a version, is refused
    refused(await delete("T0004", 2), 422, ALREADY_REMOVED)
    missing = await admin.delete(f"{ADMIN}/teams/T0004")
    assert missing.status_code == 422, missing.text


def user_view(
    staff_id: str,
    display_name: str,
    team_id: str | None,
    *,
    is_admin: bool = False,
    active: bool = True,
    email: str | None = None,
) -> dict[str, Any]:
    return {
        "staff_id": staff_id,
        "display_name": display_name,
        "sign_in_email": email,
        "team": None
        if team_id is None
        else {"id": team_id, "label": LABELS[team_id], "removed": False},
        "is_admin": is_admin,
        "active": active,
        "version": 1,
    }


async def test_users_are_listed_created_and_validated(
    settings: Settings, client_as: Clients
) -> None:
    admin = client_as("local-developer")

    # When local-developer lists the users
    listed = ok(await admin.get(f"{ADMIN}/users"))

    # Then all nine come back by staff id, ignoring case, with exactly the user fields
    d16 = {
        staff_id: user_view(
            staff_id, name, team, is_admin=is_admin, active=active, email=f"{staff_id}@example.org"
        )
        for staff_id, name, team, is_admin, active in org_fixture.D16_USERS
    }
    d16["local-developer"] = user_view("local-developer", "Local developer", "T0001", is_admin=True)
    order = ["ana", "ben", "cara", "gil", "hal", "ida", "local-developer", "vic", "zoe"]
    assert listed == [d16[staff_id] for staff_id in order]

    # And kim is created with a normalised e-mail, in a new Team, active
    team_id = await new_team(settings, "T0004")
    before = len(await events(settings))
    body = {"staff_id": "kim", "display_name": "Kim Lee", "sign_in_email": "Kim@Example.org "}
    body |= {"team_id": team_id, "is_admin": False}
    created = await admin.post(f"{ADMIN}/users", json=body)
    assert created.status_code == 201, created.text
    assert created.json() == {
        "staff_id": "kim",
        "display_name": "Kim Lee",
        "sign_in_email": "kim@example.org",
        "team": {"id": "T0007", "label": CYBER_LABEL, "removed": False},
        "is_admin": False,
        "active": True,
        "version": 1,
    }
    assert [event[1:3] for event in (await events(settings))[before:]] == [("user.created", "kim")]

    # And invalid users are refused with the org_store sentences
    removed = await removed_team(settings, "T0004")
    lee = {"staff_id": "lee", "display_name": "Lee", "is_admin": False}
    refusals = (
        (
            {"staff_id": "bad id!"},
            422,
            "Staff ids use letters, digits, dot, underscore or hyphen (up to 40).",
        ),
        ({"staff_id": "System"}, 422, "That staff id is reserved for the system."),
        ({"staff_id": "ANA"}, 409, "That staff id is already in use."),
        ({"display_name": "n" * 121}, 422, "Display names must be 1 to 120 characters."),
        (
            {"sign_in_email": "no-at"},
            422,
            "A sign-in e-mail needs a name, one @ and a domain (up to 254 characters).",
        ),
        ({"sign_in_email": "ANA@example.org"}, 409, "That sign-in e-mail is already in use."),
        ({"team_id": "T0999"}, 422, UNKNOWN_TEAM),
        ({"team_id": removed}, 422, JOIN_REMOVED),
    )
    before_refusals = await org_rows(settings)
    for change, status, detail in refusals:
        refused(await admin.post(f"{ADMIN}/users", json={**lee, **change}), status, detail)
    for bad in ({"staff_id": "lee", "display_name": "Lee"}, {**lee, "active": False}):
        answer = await admin.post(f"{ADMIN}/users", json=bad)
        assert answer.status_code == 422, answer.text
    answer = await admin.post(f"{ADMIN}/users", json={**lee, "version": 3})
    assert answer.status_code == 422, answer.text
    assert await org_rows(settings) == before_refusals


async def test_user_edits_are_version_checked_and_keep_absent_fields(
    settings: Settings, client_as: Clients
) -> None:
    admin = client_as("local-developer")

    async def patch(staff_id: str, **body: Any) -> httpx.Response:
        return await admin.patch(f"{ADMIN}/users/{staff_id}", json=body)

    # Given a stale version, refused
    stale = await patch("ana", expected_version=2, display_name="Ana Lim")
    refused(stale, 409, "Someone changed this user; reload.")
    before = len(await events(settings))

    # When ana's display name changes
    renamed = ok(await patch("ana", expected_version=1, display_name="Ana Lim"))

    # Then only the name and the version changed, and one event records it
    assert renamed == {
        **user_view("ana", "Ana Lim", "T0003", email="ana@example.org"),
        "version": 2,
    }
    assert (await events(settings))[before:] == [
        ("local-developer", "user.updated", "ana", {"display_name": ["Ana", "Ana Lim"]})
    ]

    # And a null Team removes ana's Team, so data routes refuse her
    moved = ok(await patch("ana", expected_version=2, team_id=None))
    assert (moved["team"], moved["sign_in_email"], moved["version"]) == (
        None,
        "ana@example.org",
        3,
    )
    refused(await client_as("ana").get("/api/workspace"), 403, NO_TEAM)

    # And a null e-mail clears it
    cleared = ok(await patch("ana", expected_version=3, sign_in_email=None))
    assert (cleared["sign_in_email"], cleared["version"]) == (None, 4)

    # And a null display name, an unknown path and a taken e-mail are refused
    nulled = await patch("ana", expected_version=4, display_name=None)
    assert nulled.status_code == 422, nulled.text
    refused(await patch("ANA", expected_version=4, display_name="A"), 404, UNKNOWN_USER)
    refused(
        await patch("ana", expected_version=4, sign_in_email="ben@example.org"),
        409,
        "That sign-in e-mail is already in use.",
    )
    assert (await users(admin))["ana"]["version"] == 4


async def test_moving_a_user_into_a_removed_team_gets_the_join_removed_sentence(
    settings: Settings, client_as: Clients
) -> None:
    # Given kim in T0007 under T0004, then kim deactivated and T0007 removed
    team_id = await new_team(settings, "T0004")

    async def kim(session: AsyncSession) -> None:
        await org_store.create_user(
            session, ACTOR, staff_id="kim", display_name="Kim", team_id=team_id
        )
        await org_fixture.deactivate(session, "kim")

    await write(settings, kim)
    await remove_team(settings, team_id)
    admin = client_as("local-developer")
    before = await org_rows(settings)

    # When vic is moved into T0007
    moved = await admin.patch(
        f"{ADMIN}/users/vic", json={"expected_version": 1, "team_id": team_id}
    )

    # Then he is refused and unchanged
    refused(moved, 422, JOIN_REMOVED)

    # And re-activating kim in the removed Team is refused the same way
    refused(
        await admin.patch(f"{ADMIN}/users/kim", json={"expected_version": 2, "active": True}),
        422,
        JOIN_REMOVED,
    )
    assert await org_rows(settings) == before
    listed = await users(admin)
    assert (listed["vic"]["team"]["id"], listed["vic"]["version"]) == ("T0004", 1)
    assert listed["kim"]["active"] is False


async def test_the_last_active_admin_stays(settings: Settings, client_as: Clients) -> None:
    admin = client_as("local-developer")
    own = f"{ADMIN}/users/local-developer"

    # Given zoe deactivated, so local-developer is the only active admin
    ok(await admin.patch(f"{ADMIN}/users/zoe", json={"expected_version": 1, "active": False}))
    before = await org_rows(settings)

    # When local-developer drops its own admin flag or deactivates itself
    # Then both are refused and nothing changed
    unflagged = await admin.patch(own, json={"expected_version": 1, "is_admin": False})
    refused(unflagged, 409, LAST_ADMIN)
    refused(await admin.patch(own, json={"expected_version": 1, "active": False}), 409, LAST_ADMIN)
    assert await org_rows(settings) == before

    # And once zoe is active again, local-developer may drop its own flag
    ok(await admin.patch(f"{ADMIN}/users/zoe", json={"expected_version": 2, "active": True}))
    ok(await admin.patch(own, json={"expected_version": 1, "is_admin": False}))

    # And its next admin request is refused
    refused(await admin.get(f"{ADMIN}/org"), 403, ADMINS_ONLY)


BAD_TEAM_IDS: Final = ("t0002", "T0002x", "T" + "9" * 30, "x" * 500, "T0002%00", "%F0%9F%98%80")
BAD_STAFF_IDS: Final = ("a" * 41, "ana%00", "-ana", "x" * 500)
TEAM_REQUESTS: Final = (
    ("PATCH", "/teams/{}", {"expected_version": 1}),
    ("DELETE", "/teams/{}?expected_version=1", None),
    ("GET", "/teams/{}/access", None),
    ("PUT", "/teams/{}/access", {"expected_access_version": 1, "source_ids": []}),
    ("POST", "/teams/{}/access/replicate", {"mode": "parent"}),
    ("GET", "/teams/{}/warnings", None),
)


async def test_malformed_or_over_long_path_ids_answer_like_unknown_ones(
    client_as: Clients,
) -> None:
    admin = client_as("local-developer")

    for method, template, body in TEAM_REQUESTS:
        # Given the answer for an unknown Team id
        reference = await admin.request(method, ADMIN + template.format("T0999"), json=body)
        assert (reference.status_code, reference.json()) == (404, {"detail": UNKNOWN_TEAM})

        # Then malformed and over-long ids get the same answer, byte for byte
        for team_id in BAD_TEAM_IDS:
            answer = await admin.request(method, ADMIN + template.format(team_id), json=body)
            assert (answer.status_code, answer.content) == (404, reference.content), (
                method,
                template,
                team_id,
                answer.text,
            )

    reference = await admin.patch(f"{ADMIN}/users/nobody", json={"expected_version": 1})
    assert (reference.status_code, reference.json()) == (404, {"detail": UNKNOWN_USER})
    for staff_id in BAD_STAFF_IDS:
        answer = await admin.patch(f"{ADMIN}/users/{staff_id}", json={"expected_version": 1})
        assert (answer.status_code, answer.content) == (404, reference.content), (
            staff_id,
            answer.text,
        )


def access_items(ids: tuple[str, ...], ticked: set[str]) -> list[dict[str, Any]]:
    return [{**item(source_id), "checked": source_id in ticked} for source_id in ids]


async def test_access_sections_follow_d7(client_as: Clients) -> None:
    admin = client_as("local-developer")

    # When local-developer reads T0002's access
    view = await access(admin, "T0002")

    # Then the Team, its locked own source and both D7 sections come back exactly
    assert view == {
        "team": {
            "id": "T0002",
            "parent_id": "T0001",
            "label": LABELS["T0002"],
            "department": "Narcotics",
            "market": "Singapore",
            "region": "APAC",
            "function": "read_approve",
            "active_members": 1,
            "version": 1,
            "removed": False,
            "remove_refusal": HAS_CHILDREN,
        },
        "own_source": {"id": "T0002", "label": LABELS["T0002"]},
        "sections": [
            {"title": "External sources", "items": access_items(SEED_IDS, set(SEED_IDS))},
            {
                "title": "Teams",
                "items": access_items(
                    tuple(team for team in TEAM_ORDER if team != "T0002"), {"T0003"}
                ),
            },
        ],
        "access_version": 2,
    }

    # And T0003 reads only CNB Surveillance and SPF
    intel = await access(admin, "T0003")
    assert checked(intel) == ["seed-cnb-surveillance", "seed-spf"]
    assert [i["id"] for i in section_items(intel, "Teams")] == [
        team for team in TEAM_ORDER if team != "T0003"
    ]


async def test_saving_access_replaces_the_selection(settings: Settings, client_as: Clients) -> None:
    admin = client_as("local-developer")
    url = f"{ADMIN}/teams/T0003/access"
    body = {"expected_access_version": 2, "source_ids": ["seed-ica", "T0003", "seed-ica"]}
    before = len(await events(settings))

    # When T0003's selection is saved with its own id and a duplicate
    saved = ok(await admin.put(url, json=body))

    # Then the own id is dropped, the duplicate collapses and one event records the change
    assert (saved["access_version"], checked(saved)) == (3, ["seed-ica"])
    assert (await events(settings))[before:] == [
        (
            "local-developer",
            "access.changed",
            "T0003",
            {
                "added": ["seed-ica"],
                "removed": ["seed-cnb-surveillance", "seed-spf"],
                "access_version": 3,
            },
        )
    ]

    # And saving the same selection again changes nothing
    again = ok(await admin.put(url, json={**body, "expected_access_version": 3}))
    assert (again["access_version"], len(await events(settings))) == (3, before + 1)

    # And a stale version, an unknown source and a removed Team are refused
    refused(await admin.put(url, json=body), 409, ACCESS_CHANGED)
    unknown = {"expected_access_version": 3, "source_ids": ["seed-nope"]}
    refused(await admin.put(url, json=unknown), 422, "That data source doesn't exist.")
    assert (await access(admin, "T0003"))["access_version"] == 3
    removed = await removed_team(settings, "T0004")
    refused(
        await admin.put(
            f"{ADMIN}/teams/{removed}/access",
            json={"expected_access_version": 1, "source_ids": []},
        ),
        422,
        REMOVED_LOCKED,
    )

    # And a removed Team's source may be granted
    granted = ok(
        await admin.put(
            url, json={"expected_access_version": 3, "source_ids": ["seed-ica", removed]}
        )
    )
    assert checked(granted) == ["seed-ica", removed]
    assert {"id": removed, "label": f"{CYBER_LABEL} (removed)", "checked": True} in section_items(
        granted, "Teams"
    )


async def test_an_access_change_applies_to_the_next_request(
    settings: Settings, client_as: Clients
) -> None:
    # Given the QA graph, where ana reads Ada Lim's name through SPF
    await load_qa_graph(settings)
    ana = client_as("ana")
    listed = ok(await ana.get("/api/objects"))
    assert "P1" in [entry["id"] for entry in listed["items"]]

    # When T0003 keeps only CNB Surveillance
    ok(
        await client_as("local-developer").put(
            f"{ADMIN}/teams/T0003/access",
            json={"expected_access_version": 2, "source_ids": ["seed-cnb-surveillance"]},
        )
    )

    # Then ana's next request no longer lists Ada Lim
    listed = ok(await ana.get("/api/objects"))
    assert "P1" not in [entry["id"] for entry in listed["items"]]


def cannot_read(team_id: str) -> str:
    return f"{LABELS[team_id]} can approve this Team's changes but can't read its data."


async def test_warning_sentences_are_exact(settings: Settings, client_as: Clients) -> None:
    admin = client_as("local-developer")

    async def warnings(team_id: str) -> Any:
        return ok(await admin.get(f"{ADMIN}/teams/{team_id}/warnings"))

    # Given D16: only the root has no approver above it
    assert await warnings("T0001") == [NO_APPROVER_ABOVE]
    for team_id in ("T0002", "T0003", "T0004", "T0005", "T0006"):
        assert await warnings(team_id) == [], team_id

    # When a Team is added under T0002, both approvers above it can't read it, nearest first
    cyber = await new_team(settings, "T0002")
    assert await warnings(cyber) == [cannot_read("T0002"), cannot_read("T0001")]

    # And once T0002 reads it, only the root's sentence stays
    await grant(settings, "T0002", cyber)
    assert await warnings(cyber) == [cannot_read("T0001")]

    # And once the root can't approve, nothing is left
    await write(settings, lambda session: update_team_function(session, "T0001", "read"))
    assert await warnings(cyber) == []

    # And a Team under T0004 then has no approver above it at all
    fraud = await new_team(settings, "T0004", department="Fraud")
    assert await warnings(fraud) == [NO_APPROVER_ABOVE]

    # And with the root approving again, a Team under T0005 gets T0005's sentence, then the root's
    await write(settings, lambda session: update_team_function(session, "T0001", "read_approve"))
    audit = await new_team(settings, "T0005", department="Review")
    assert await warnings(audit) == [cannot_read("T0005"), cannot_read("T0001")]

    # And an unknown Team is not found
    refused(await admin.get(f"{ADMIN}/teams/T0999/warnings"), 404, UNKNOWN_TEAM)


async def test_admin_routes_never_take_the_workspace_lock(
    settings: Settings, client_as: Clients
) -> None:
    admin = client_as("local-developer")
    database = Database(settings)
    try:
        async with database.sessions() as holder:
            # Given another transaction holding the workspace lock
            await lock_workspace(holder)

            # When the admin API is used meanwhile
            # Then every request completes
            with anyio.fail_after(10):
                answers = (
                    await admin.patch(
                        f"{ADMIN}/users/ana", json={"expected_version": 1, "display_name": "Ana L"}
                    ),
                    await admin.put(
                        f"{ADMIN}/teams/T0003/access",
                        json={"expected_access_version": 2, "source_ids": ["seed-spf"]},
                    ),
                    await admin.post(f"{ADMIN}/teams", json=NEW_TEAM),
                    await admin.get(f"{ADMIN}/org"),
                )
            await holder.rollback()
        assert [answer.status_code for answer in answers] == [200, 200, 201, 200], [
            answer.text for answer in answers
        ]
    finally:
        await database.close()


GRAPH_TEXT: Final = (
    "Ada Lim",
    "Ben Tan",
    "Chen Wei",
    "Northwind",
    "Blue Line",
    "Harbour Bank",
    "Account 001",
    "Singaporean",
    "Indonesian",
    "staff list",
    "account opening record",
    "company filing",
    "Partnership announcement",
)
GRAPH_IDS: Final = tuple(
    f'"{record_id}"'
    for record_id in (
        *("P1", "P2", "P3", "O1", "O2", "A1", "A2"),
        *("E1", "E2", "E3", "E4", "L1", "L2", "L3", "L4", "L5"),
    )
)


async def test_admin_answers_carry_org_metadata_and_source_labels_only(
    settings: Settings, client_as: Clients
) -> None:
    # Given the QA graph
    await load_qa_graph(settings)
    requests = (
        ("GET", f"{ADMIN}/org", None),
        ("GET", f"{ADMIN}/users", None),
        ("GET", f"{ADMIN}/teams/T0001/access", None),
        ("POST", f"{ADMIN}/teams/T0001/access/replicate", {"mode": "children"}),
        ("POST", f"{ADMIN}/teams/T0003/access/replicate", {"mode": "parent"}),
        ("GET", f"{ADMIN}/teams/T0001/warnings", None),
        ("GET", f"{ADMIN}/teams/T0003/warnings", None),
    )
    for method, url, body in requests:
        # When local-developer and zoe (who reads nothing) send the request
        developer = await client_as("local-developer").request(method, url, json=body)
        zoe = await client_as("zoe").request(method, url, json=body)

        # Then neither answer names a record, a value or an evidence title
        assert developer.status_code == 200, developer.text
        found = [word for word in (*GRAPH_TEXT, *GRAPH_IDS) if word in developer.text]
        assert found == [], (url, found)

        # And the admin's own Team plays no part
        assert (zoe.status_code, zoe.content) == (200, developer.content), url
