import httpx
import pytest
from sqlalchemy import func, select
from test_objects import seed
from visibility_stubs import DenyAll, deny_all

from harbor import source_policy
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.source_policy import ALLOW_ALL

pytestmark = pytest.mark.anyio


async def test_allow_all_leaves_statements_unchanged() -> None:
    objects = select(ObjectRow.id).where(ObjectRow.type_id == "c")
    links = select(LinkRow.id).where(LinkRow.type_id == "c")
    assert str(ALLOW_ALL.objects(objects)) == str(objects)
    assert str(ALLOW_ALL.links(links)) == str(links)


async def test_step_one_visibility_allows_all(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            scope = await source_policy.visibility_for(session, Identity(id="u"))
        assert scope is ALLOW_ALL
    finally:
        await database.close()


async def test_deny_all_stub_hides_every_row(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(client, settings)
    deny_all(monkeypatch)
    database = Database(settings)
    try:
        async with database.sessions() as session:
            scope = await source_policy.visibility_for(session, Identity(id="u"))
            assert isinstance(scope, DenyAll)
            count = select(func.count()).select_from(ObjectRow)
            assert await session.scalar(count) > 0
            assert await session.scalar(scope.objects(count)) == 0
            assert await session.scalar(scope.links(select(func.count()).select_from(LinkRow))) == 0
    finally:
        await database.close()
