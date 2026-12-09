import re
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import anyio
import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from harbor.config import QUERY_DATABASE_KEYS, Settings, connected_database
from harbor.database import Database

if TYPE_CHECKING:
    import org_fixture

TEST_DATABASE: Final = "ontograph_test"
CREATED_MEANWHILE: Final = {"42P04", "42710", "23505"}  # by a parallel test run


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def execute_once(url: URL, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    except DBAPIError as error:
        if str(getattr(error.orig, "sqlstate", "")) not in CREATED_MEANWHILE:
            raise
    finally:
        await engine.dispose()


async def prepare_test_database(url: URL) -> None:
    maintenance = url.set(database="postgres")
    engine = create_async_engine(maintenance)
    try:
        async with engine.connect() as connection:
            found = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": TEST_DATABASE}
            )
    finally:
        await engine.dispose()
    if found is None:
        await execute_once(maintenance, f'CREATE DATABASE "{TEST_DATABASE}"')
    # In public, so that no per-test schema owns the extension and drops it at teardown.
    await execute_once(url, "CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")


def ontograph_test_url(configured: str) -> URL:
    # Only the server and credentials come from the environment; the database is always the test
    # one, also when the URL's query names another.
    url = make_url(configured).difference_update_query(QUERY_DATABASE_KEYS)
    url = url.set(database=TEST_DATABASE)
    if connected_database(url) != TEST_DATABASE:
        raise pytest.UsageError(f"Tests run only in {TEST_DATABASE}, not in {url!r}")
    return url


@pytest.fixture(scope="session")
def ontograph_test_database() -> str:
    url = ontograph_test_url(Settings().database_url)
    anyio.run(prepare_test_database, url)
    return url.render_as_string(hide_password=False)


@pytest.fixture
async def settings(
    tmp_path: Path, ontograph_test_database: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Settings]:
    import org_fixture

    from harbor.cli import initialize

    schema = "test_ontograph_" + uuid4().hex
    # Code under test that reads Settings() itself, such as CLI commands, lands here too.
    monkeypatch.setenv("HARBOR_DATABASE_URL", ontograph_test_database)
    config = Settings(
        database_url=ontograph_test_database,
        database_schema=schema,
        data_dir=tmp_path,
        auth_mode="development",
        development_token=SecretStr("test-development-token-never-use-in-production"),
        # The helper approver signs in only once a test creates it (Task 14 D-14).
        development_users={
            org_fixture.APPROVER: SecretStr(org_fixture.HELPER_TOKENS[org_fixture.APPROVER])
        },
        daily_model_calls=20,
    )
    admin = Database(Settings(database_url=ontograph_test_database))
    async with admin.engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    await initialize(config)
    try:
        yield config
    finally:
        async with admin.engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.close()


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    from harbor.main import create_app

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={
                "Authorization": f"Bearer {settings.development_token.get_secret_value()}",
            },
        ) as client:
            yield client


@pytest.fixture
async def org(settings: Settings) -> "org_fixture.Org":
    import org_fixture

    return await org_fixture.d16(settings)


@pytest.fixture
async def approver(settings: Settings) -> dict[str, str]:
    """The helper approver's request headers; request org first when a test needs both."""
    import org_fixture

    return await org_fixture.approver(settings)


@pytest.fixture
async def client_as(
    settings: Settings, org: "org_fixture.Org"
) -> AsyncIterator[Callable[[str], httpx.AsyncClient]]:
    import org_fixture

    from harbor.main import create_app

    config = org_fixture.development_settings(settings)
    app = create_app(config)
    async with app.router.lifespan_context(app), AsyncExitStack() as stack:
        clients = {
            sid: await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    headers={"Authorization": f"Bearer {org_fixture.token_for(config, sid)}"},
                )
            )
            for sid in org_fixture.D16_STAFF_IDS
        }
        yield clients.__getitem__


QUARANTINE = Path(__file__).with_name("quarantine.txt")
QUARANTINE_ENTRY = re.compile(r"(?P<entry>\S+)\s+#\s*task\s+(?P<task>\d+):\s*\S.*")


class Quarantine:
    """Leaves out the tests that quarantine.txt lists while they are rewritten.

    A plugin, not conftest hooks: pytest asks a conftest's pytest_ignore_collect only about
    paths under its own directory, and file entries may name tool plugin tests under src/.
    """

    def __init__(self, path: Path, rootpath: Path) -> None:
        self.files: set[Path] = set()
        self.node_ids: dict[str, str] = {}
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        for number, line in enumerate(lines, start=1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            match = QUARANTINE_ENTRY.fullmatch(text)
            if match is None:
                raise pytest.UsageError(
                    f"{path}:{number}: {text!r} must be a path or node id followed by "
                    "'  # task N: reason'"
                )
            if "::" in match["entry"]:
                self.node_ids[match["entry"]] = match["task"]
            else:
                self.files.add(rootpath / match["entry"])

    def pytest_ignore_collect(self, collection_path: Path) -> bool | None:
        # None, not False: False would also switch off pytest's own ignore rules for the path.
        return True if collection_path in self.files else None

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        for item in items:
            without_parameters = item.nodeid.split("[", 1)[0]
            task = self.node_ids.get(item.nodeid) or self.node_ids.get(without_parameters)
            if task:
                item.add_marker(pytest.mark.skip(reason=f"quarantined by task {task}"))


def pytest_configure(config: pytest.Config) -> None:
    config.pluginmanager.register(Quarantine(QUARANTINE, config.rootpath), "harbor-quarantine")
