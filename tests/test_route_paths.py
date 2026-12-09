import httpx
import pytest
import route_inventory

from harbor.config import Settings
from harbor.main import create_app

pytestmark = pytest.mark.anyio


def registered(settings: Settings) -> set[tuple[str, str]]:
    paths = create_app(settings).openapi()["paths"]
    return {(method.upper(), path) for path, operations in paths.items() for method in operations}


async def test_no_api_path_names_a_case(settings: Settings) -> None:
    # Given the app's OpenAPI paths
    paths = create_app(settings).openapi()["paths"]

    # When they are searched for a case segment, then none has one
    assert [p for p in paths if "/cases" in p or "{case" in p] == []


async def test_every_former_case_route_is_served_without_the_case_segment(
    settings: Settings,
) -> None:
    # Given the route inventory, which lists each former case route at its path without the case
    # segment, and no seed route
    expected = set(route_inventory.ROUTES)

    # When the app's routes are listed, then each of them is there
    assert sorted(expected - registered(settings)) == []


async def test_the_case_listing_and_seed_routes_are_gone(client: httpx.AsyncClient) -> None:
    # Given a running app
    # When the case listing and a seed are requested
    listing = await client.get("/api/cases")
    seed = await client.post("/api/seed")

    # Then neither route exists
    assert listing.status_code == 404, listing.text
    assert seed.status_code in {404, 405}, seed.text
