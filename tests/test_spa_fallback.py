from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

import httpx
import pytest

from harbor.config import Settings
from harbor.main import create_app

pytestmark = pytest.mark.anyio
INDEX: Final = '<!doctype html><html class="dark" lang="en"><title>Ontograph</title></html>'
FAVICON: Final = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"></svg>'
SCRIPT: Final = "console.log('ontograph');"
NOT_FOUND: Final = {"detail": "Not Found"}


def web_dir(root: Path) -> Path:
    built = root / "web-build"
    (built / "assets").mkdir(parents=True)
    (built / "index.html").write_text(INDEX, encoding="utf-8")
    (built / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    (built / "assets" / "app.js").write_text(SCRIPT, encoding="utf-8")
    return built


@asynccontextmanager
async def serving(settings: Settings, directory: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings.model_copy(update={"web_dir": directory}))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client


def is_index(response: httpx.Response) -> bool:
    return (
        response.status_code == 200
        and response.headers["content-type"].startswith("text/html")
        and response.text == INDEX
    )


def is_json_404(response: httpx.Response) -> bool:
    return (
        response.status_code == 404
        and response.headers["content-type"].startswith("application/json")
        and response.json() == NOT_FOUND
    )


async def test_a_client_route_gets_index_html(settings: Settings, tmp_path: Path) -> None:
    # Given the built web app is served.
    async with serving(settings, web_dir(tmp_path)) as client:
        # When the browser loads a deep link to an entity.
        response = await client.get("/entities/person/x")
    # Then it gets the app's index.html, so the router can show the screen.
    assert is_index(response)


async def test_the_root_and_a_deep_link_with_a_query_get_index_html(
    settings: Settings, tmp_path: Path
) -> None:
    # Given the built web app is served.
    async with serving(settings, web_dir(tmp_path)) as client:
        # When the browser loads the root and a graph link carrying a query.
        root = await client.get("/")
        graph = await client.get("/graph?seed=a,b")
    # Then both get index.html.
    assert is_index(root)
    assert is_index(graph)


async def test_an_unknown_api_path_gets_a_json_404(settings: Settings, tmp_path: Path) -> None:
    # Given the built web app is served.
    async with serving(settings, web_dir(tmp_path)) as client:
        # When a client asks for API paths that do not exist.
        nope = await client.get("/api/nope")
        bare = await client.get("/api")
    # Then each is a JSON 404, never the app's HTML.
    assert is_json_404(nope)
    assert is_json_404(bare)


async def test_existing_files_are_served_as_themselves(settings: Settings, tmp_path: Path) -> None:
    # Given the built web app is served.
    async with serving(settings, web_dir(tmp_path)) as client:
        # When the browser asks for the favicon and a built script.
        favicon = await client.get("/favicon.svg")
        script = await client.get("/assets/app.js")
    # Then each file comes back as itself with its own media type.
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")
    assert favicon.text == FAVICON
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert script.text == SCRIPT


async def test_missing_assets_and_health_subpaths_are_not_index_html(
    settings: Settings, tmp_path: Path
) -> None:
    # Given the built web app is served.
    async with serving(settings, web_dir(tmp_path)) as client:
        # When the browser asks for a missing asset, a health sub-path and the health check.
        asset = await client.get("/assets/missing.js")
        subpath = await client.get("/health/x")
        health = await client.get("/health")
    # Then the missing ones are JSON 404s and the health check still answers.
    assert is_json_404(asset)
    assert is_json_404(subpath)
    assert health.status_code == 200
    assert health.json() == "ok"


async def test_a_post_to_a_client_route_is_refused(settings: Settings, tmp_path: Path) -> None:
    # Given the built web app is served.
    async with serving(settings, web_dir(tmp_path)) as client:
        # When something posts to a client route.
        response = await client.post("/entities")
    # Then the static app refuses the method instead of answering with index.html.
    assert response.status_code == 405


async def test_no_web_app_is_served_without_a_web_dir(settings: Settings, tmp_path: Path) -> None:
    # Given a web directory that does not exist.
    async with serving(settings, tmp_path / "missing") as client:
        # When the browser loads a deep link.
        response = await client.get("/entities/person/x")
    # Then nothing serves the app, so it is a JSON 404.
    assert is_json_404(response)
