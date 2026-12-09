import httpx
import pytest
from object_set_seed import user_client
from test_dataset_support import dataset_lab as dataset_lab
from test_dataset_support import role

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import ObjectType, PropertyDefinition
from harbor.ontology_rows import ObjectTypeRow
from harbor.org_rules import ACCOUNT_NOT_SET_UP
from harbor.type_contracts import TypeRegistry

pytestmark = pytest.mark.anyio
BASE = "/api/types"


async def test_registry_lists_the_workspace_types(
    dataset_lab: None, client: httpx.AsyncClient
) -> None:
    response = await client.get(BASE)
    assert response.status_code == 200, response.text
    registry = TypeRegistry.model_validate(response.json())
    objects = {e.id: e for e in registry.object_types}
    assert set(objects) == {"person", "organization"}
    assert (objects["person"].status, objects["person"].latest_version) == ("active", 1)
    assert objects["person"].versions == [1]
    assert [e.id for e in registry.link_types] == ["employed"]
    assert registry.value_types == registry.interfaces == []


async def test_registry_reports_the_latest_version(
    dataset_lab: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    following = ObjectType(
        id="person",
        version=2,
        label="Person",
        properties=[
            PropertyDefinition(name="country", label="Country", kind="text", nullable=True)
        ],
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(
                ObjectTypeRow(
                    id="person",
                    version=2,
                    payload=following.model_dump(mode="json"),
                )
            )
    finally:
        await database.close()
    registry = TypeRegistry.model_validate((await client.get(BASE)).json())
    person = next(e for e in registry.object_types if e.id == "person")
    assert (person.latest_version, person.versions) == (2, [1, 2])
    response = await client.get(f"{BASE}/object/person/versions")
    assert [d["version"] for d in response.json()] == [1, 2]


async def test_registry_access(
    dataset_lab: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await role(settings, "investigator")
    assert (await client.get(BASE)).status_code == 200
    assert (await client.get(f"{BASE}/object/person/versions")).status_code == 200
    response = await client.get(f"{BASE}/table/person/versions")
    assert (response.status_code, response.json()) == (404, {"detail": "Type not found"})
    assert (await client.get(f"{BASE}/object/vessel/versions")).status_code == 404
    async with user_client(settings, "outsider") as outsider:
        refused = await outsider.get(BASE)
        assert (refused.status_code, refused.json()) == (403, {"detail": ACCOUNT_NOT_SET_UP})
