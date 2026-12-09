from pathlib import Path
from typing import Final

import pytest
from route_inventory import PREPRODUCTION_ROUTES, ROUTES, C
from test_preproduction_gate import preproduction
from test_preproduction_http import on_test_schema

from harbor.config import Settings
from harbor.main import create_app

pytestmark = pytest.mark.anyio


def api_routes(settings: Settings) -> set[tuple[str, str]]:
    paths = create_app(settings).openapi()["paths"]
    return {
        (method.upper(), path)
        for path, operations in paths.items()
        if path == C or path.startswith(f"{C}/")
        for method in operations
    }


async def test_every_api_route_is_classified(settings: Settings) -> None:
    # Given every /api route the app serves
    registered = api_routes(settings)

    # Then the inventory classifies exactly those routes, each with a reason
    assert sorted(registered - ROUTES.keys()) == [], "unclassified API routes"
    assert sorted(ROUTES.keys() - registered) == [], "stale inventory entries"
    assert all(reason for _, reason in ROUTES.values())


async def test_every_route_only_preproduction_mounts_is_classified(
    settings: Settings, tmp_path: Path
) -> None:
    # Given the /api routes that a pre-production profile serves and the local app doesn't
    local = api_routes(settings)
    added: set[tuple[str, str]] = set()
    for profile in ("preproduction", "preproduction_console"):
        remote = on_test_schema(preproduction(tmp_path, deployment_profile=profile), settings)
        added |= api_routes(remote) - local

    # Then the pre-production inventory classifies exactly those routes, each with a reason
    assert sorted(added - PREPRODUCTION_ROUTES.keys()) == [], "unclassified pre-production routes"
    assert sorted(PREPRODUCTION_ROUTES.keys() - added) == [], "stale pre-production entries"
    assert all(reason for _, reason in PREPRODUCTION_ROUTES.values())


TASK_15_FILTERED: Final = (
    ("GET", f"{C}/operations"),
    ("GET", f"{C}/jobs"),
    ("POST", f"{C}/runs/{{run_id}}/cancel"),
    ("DELETE", f"{C}/graph/views/{{view_id}}"),
    ("GET", f"{C}/object-sets/saved"),
    ("GET", f"{C}/object-sets/saved/{{set_id}}"),
    ("DELETE", f"{C}/object-sets/saved/{{set_id}}"),
    ("GET", f"{C}/dashboards"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}"),
)


def test_task_15_routes_are_filtered() -> None:
    # Given the routes Task 15 projects per reader (D-8, D-13, D-34, D-46, D-53, D-61)
    # Then the inventory marks each of them filtered, so the canary crawls them
    assert {route: ROUTES[route][0] for route in TASK_15_FILTERED} == dict.fromkeys(
        TASK_15_FILTERED, "filtered"
    )


TASK_18_FILTERED: Final = (
    ("POST", f"{C}/entities/query"),
    ("GET", f"{C}/entities/search"),
    ("POST", f"{C}/objects/compare-many"),
    ("GET", f"{C}/objects/{{object_id}}/timeline"),
    ("GET", f"{C}/dashboard/kpis"),
    ("GET", f"{C}/sources"),
    ("GET", f"{C}/sources/{{evidence_id}}"),
)


def test_task_18_routes_are_filtered() -> None:
    # Given the routes Task 18 adds, which read entities, links and evidence per reader
    # Then the inventory marks each of them filtered, so the canary crawls them
    assert {route: ROUTES.get(route, ("missing", ""))[0] for route in TASK_18_FILTERED} == (
        dict.fromkeys(TASK_18_FILTERED, "filtered")
    )


TASK_19_FILTERED: Final = (("POST", f"{C}/assistant/suggestions"),)


def test_task_19_routes_are_filtered() -> None:
    # Given the route Task 19 adds, which names the reader's visible view objects
    # Then the inventory marks it filtered, so the canary crawls it
    assert {route: ROUTES.get(route, ("missing", ""))[0] for route in TASK_19_FILTERED} == (
        dict.fromkeys(TASK_19_FILTERED, "filtered")
    )


ADMIN_API: Final = frozenset(
    {
        ("GET", f"{C}/admin/org"),
        ("POST", f"{C}/admin/teams"),
        ("PATCH", f"{C}/admin/teams/{{team_id}}"),
        ("DELETE", f"{C}/admin/teams/{{team_id}}"),
        ("GET", f"{C}/admin/users"),
        ("POST", f"{C}/admin/users"),
        ("PATCH", f"{C}/admin/users/{{staff_id}}"),
        ("GET", f"{C}/admin/teams/{{team_id}}/access"),
        ("PUT", f"{C}/admin/teams/{{team_id}}/access"),
        ("POST", f"{C}/admin/teams/{{team_id}}/access/replicate"),
        ("GET", f"{C}/admin/teams/{{team_id}}/warnings"),
    }
)


def test_every_admin_route_is_exempt_admin() -> None:
    # Given the inventory's /api/admin routes
    admin = {route: ROUTES[route] for route in ROUTES if route[1].startswith(f"{C}/admin/")}

    # Then they are exactly the eleven admin API routes, each exempt-admin with a reason
    assert sorted(admin) == sorted(ADMIN_API)
    assert all(kind == "exempt-admin" and reason for kind, reason in admin.values())

    # And no pre-production profile adds one
    assert [route for route in PREPRODUCTION_ROUTES if route[1].startswith(f"{C}/admin/")] == []


def test_no_admin_route_is_filtered() -> None:
    # Given every route the inventories mark exempt-admin
    admin = {
        route
        for inventory in (ROUTES, PREPRODUCTION_ROUTES)
        for route, (kind, _) in inventory.items()
        if kind == "exempt-admin"
    }

    # Then none of them is filtered, so the canary crawl never calls an admin route
    filtered = {route for route, (kind, _) in ROUTES.items() if kind == "filtered"}
    assert admin, "the inventory names admin routes"
    assert sorted(admin & filtered) == []
