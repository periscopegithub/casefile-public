from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx
import org_fixture
from pydantic import SecretStr

from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.ontology_contracts import (
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
)
from harbor.ontology_writes import Cause
from harbor.schemas import Evidence
from harbor.store import load_workspace, save_workspace_with_ontology


def prop(name: str, kind: str) -> PropertyDefinition:
    return PropertyDefinition.model_validate(
        {"name": name, "label": name.title(), "kind": kind, "nullable": True}
    )


TYPES = [
    ObjectType(
        id="person",
        label="Person",
        properties=[
            prop("age", "integer"),
            prop("score", "number"),
            prop("joined", "date"),
            prop("seen", "timestamp"),
            prop("active", "boolean"),
            prop("nickname", "text"),
            prop("extra", "json"),
            prop("country", "text"),
        ],
    ),
    ObjectType(
        id="organization",
        label="Organization",
        properties=[prop("code", "integer"), prop("country", "text")],
    ),
    ObjectType(
        id="vessel", label="Vessel", properties=[prop("tonnage", "number"), prop("code", "text")]
    ),
]
LINK_TYPES = [
    LinkType(
        id="employed",
        label="Employed by",
        directional=True,
        allowed_pairs=[EndpointPair(source="person", target="organization")],
    ),
    LinkType(
        id="knows", label="Knows", allowed_pairs=[EndpointPair(source="person", target="person")]
    ),
    LinkType(
        id="operates",
        label="Operates",
        directional=True,
        allowed_pairs=[EndpointPair(source="organization", target="vessel")],
    ),
]


def person(i: int) -> ObjectRecord:
    properties: dict[str, Any] = {
        "age": 18 + i * 2,
        "score": i * 1.5 if i % 2 else i,
        "joined": f"20{10 + i % 12:02}-{1 + i % 12:02}-{1 + i % 27:02}",
        "seen": f"2024-03-{1 + i % 28:02}T{i % 24:02}:00:00+0{i % 9}:00",
        "active": i % 3 == 0,
        "nickname": f"nick{i:02}",
        "extra": {"rank": i},
        "country": ["GB", "US", "HK"][i % 3],
    }
    if i % 5 == 0:
        del properties["country"]
    elif i % 7 == 0:
        properties["country"] = None
    name = "Same Name" if i <= 3 else f"Person {i:02}"
    return ObjectRecord(id=f"P{i:02}", type_id="person", name=name, properties=properties)


OBJECTS = [
    *(person(i) for i in range(1, 31)),
    *(
        ObjectRecord(
            id=f"O{i}",
            type_id="organization",
            name=["Northwind", "North Star", "Acme", "Harbor Freight", "Blue Line"][i - 1],
            properties={"code": i * 10, "country": ["GB", "US", "HK", "GB", "US"][i - 1]},
        )
        for i in range(1, 6)
    ),
    *(
        ObjectRecord(
            id=f"V{i}",
            type_id="vessel",
            name=f"Vessel {i}",
            properties={"tonnage": [1000, 2500.5, 3000, 4200.25, 800][i - 1]},
        )
        for i in range(1, 6)
    ),
]
LINKS = [
    *(
        LinkRecord(
            id=f"E{i:02}",
            type_id="employed",
            source_id=f"P{i:02}",
            target_id=f"O{1 + i % 5}",
            evidence_ids=["EV1"],
        )
        for i in range(1, 21)
    ),
    *(
        LinkRecord(
            id=f"K{i:02}",
            type_id="knows",
            source_id=f"P{i:02}",
            target_id=f"P{i + 1:02}",
            evidence_ids=["EV1"],
        )
        for i in range(1, 10)
    ),
    *(
        LinkRecord(
            id=f"R{i}",
            type_id="operates",
            source_id=f"O{i}",
            target_id=f"V{i}",
            evidence_ids=["EV1"],
        )
        for i in range(1, 6)
    ),
]


async def seed_sets(
    database: Database, members: Mapping[str, org_fixture.HelperRole] | None = None
) -> None:
    evidence = Evidence(
        id="EV1", title="Register", kind="text", content="Register.", occurred_at="2024-01-01"
    )
    snapshot = OntologySnapshot(
        object_types=TYPES, link_types=LINK_TYPES, objects=OBJECTS, assertions=[], links=LINKS
    )
    async with database.sessions.begin() as session:
        current = await load_workspace(session, locked=True, ontology=False)
        workspace = current.model_copy(update={"evidence": [evidence], "ontology": snapshot})
        await save_workspace_with_ontology(session, workspace, Cause("test", "setup", "sets"))
        for user_id, role in (members or {"local-developer": "reviewer"}).items():
            await org_fixture.add_member(session, user_id, role)


@asynccontextmanager
async def user_client(settings: Settings, user_id: str) -> AsyncIterator[httpx.AsyncClient]:
    token = f"{user_id}-token-for-tests-only"
    config = settings.model_copy(update={"development_users": {user_id: SecretStr(token)}})
    app = create_app(config)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as other:
            yield other
