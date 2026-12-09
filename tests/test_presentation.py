from typing import Any, Final

import httpx
import org_fixture
import pytest
from seed_support import seeded
from type_change_support import approved

from harbor.config import Settings
from harbor.database import Database
from harbor.ontograph_seed_schema import TYPE_ORDER, object_types
from harbor.presentation import load_presentation

pytestmark = pytest.mark.anyio
COLORS: Final = {
    "person": ("#3b82f6", "User", "object"),
    "organization": ("#f97316", "Building", "object"),
    "vehicle": ("#f59e0b", "Car", "object"),
    "account": ("#06b6d4", "Wallet", "object"),
    "phone": ("#10b981", "Phone", "object"),
    "address": ("#8b5cf6", "MapPin", "object"),
    "case_record": ("#ef4444", "Briefcase", "event"),
    "text": ("#6b7280", "FileText", "document"),
}
PLURALS: Final = {
    "person": "People",
    "organization": "Organizations",
    "vehicle": "Vehicles",
    "account": "Accounts",
    "phone": "Phones",
    "address": "Addresses",
    "case_record": "Cases",
    "text": "Texts",
}
LINK_LABELS: Final = {
    "belongs_to": "BELONGS_TO",
    "uses": "USES",
    "owns": "OWNS",
    "authorized_on": "AUTHORIZED_ON",
    "resides_at": "RESIDES_AT",
    "associated_with": "ASSOCIATED_WITH",
    "employed_by": "EMPLOYED_BY",
    "registered_to": "REGISTERED_TO",
    "involved_in": "INVOLVED_IN",
    "suspect_in": "SUSPECT_IN",
    "witness_in": "WITNESS_IN",
    "called": "CALLED",
    "texted": "TEXTED",
    "transferred_to": "TRANSFERRED_TO",
    "references": "REFERENCES",
    "sent_by": "SENT_BY",
    "mentions": "MENTIONS",
}
NAME_COLUMN: Final = {"property": "name", "label": "Name", "sortable": True}
NO_TEAM: Final = {"detail": "Ask a system admin to assign you to a Team."}


def column(name: str, label: str) -> dict[str, Any]:
    return {"property": name, "label": label, "sortable": False}


def definition(type_id: str, label: str, *properties: tuple[str, str, str]) -> dict[str, Any]:
    return {
        "id": type_id,
        "version": 1,
        "label": label,
        "properties": [
            {"name": name, "label": text, "kind": kind, "nullable": True}
            for name, text, kind in properties
        ],
    }


async def create_type(client: httpx.AsyncClient, after: dict[str, Any]) -> None:
    await approved(client, type_id=after["id"], base_version=0, after=after, reason="New type")


def test_the_presentation_file_covers_the_eight_curated_types_and_seventeen_link_types() -> None:
    # Given the curated types and the packaged presentation
    curated = {t.id: {p.name for p in t.properties} for t in object_types()}

    # When the file is loaded
    presentation = load_presentation()

    # Then it covers every curated type in tab order, with Ontograph's colours and icons
    assert list(presentation.object_types) == list(TYPE_ORDER)
    for type_id, entry in presentation.object_types.items():
        known = curated[type_id] | {"name"}
        assert {c.property for c in entry.columns} <= known, type_id
        assert set(entry.search_fields) <= known, type_id
        assert entry.display_field in known, type_id
        assert (entry.color, entry.icon, entry.category) == COLORS[type_id]
        assert entry.plural == PLURALS[type_id]
    assert {k: v.label for k, v in presentation.link_types.items()} == LINK_LABELS
    assert list(presentation.link_types) == list(LINK_LABELS)


async def test_get_presentation_lists_the_seeded_types_and_a_default_for_a_test_created_type(
    client: httpx.AsyncClient, settings: Settings, approver: dict[str, str]
) -> None:
    # Given the seeded database and an approved new object type
    await seeded(settings)
    await create_type(
        client,
        definition(
            "vessel",
            "Vessel",
            ("imo", "IMO", "text"),
            ("flag", "Flag", "text"),
            ("tonnage", "Tonnage", "integer"),
            ("built", "Built", "date"),
            ("owner_name", "Owner", "text"),
        ),
    )

    # When local-developer asks for the presentation
    response = await client.get("/api/presentation")

    # Then it lists the file's eight entries, then the new type with the D14 default
    assert response.status_code == 200, response.text
    body = response.json()
    expected = load_presentation().model_dump(mode="json")
    assert list(body["object_types"]) == [*TYPE_ORDER, "vessel"]
    assert {k: body["object_types"][k] for k in TYPE_ORDER} == expected["object_types"]
    assert body["object_types"]["vessel"] == {
        "label": "Vessel",
        "plural": "Vessel",
        "category": "object",
        "color": "#6b7280",
        "icon": "Circle",
        "columns": [
            NAME_COLUMN,
            column("imo", "IMO"),
            column("flag", "Flag"),
            column("tonnage", "Tonnage"),
            column("built", "Built"),
        ],
        "search_fields": ["name"],
        "display_field": "name",
    }
    assert body["link_types"] == expected["link_types"]


async def test_get_presentation_on_an_empty_database_lists_no_types(
    client: httpx.AsyncClient,
) -> None:
    # Given / When an empty database's presentation
    response = await client.get("/api/presentation")

    # Then it lists no type: no file entry without a registered type
    assert response.status_code == 200, response.text
    assert response.json() == {"object_types": {}, "link_types": {}}


async def test_an_inert_name_property_never_makes_a_second_name_column(
    client: httpx.AsyncClient, approver: dict[str, str]
) -> None:
    # Given a new type whose first property is a legacy name
    await create_type(
        client,
        definition(
            "barge",
            "Barge",
            ("name", "Name", "text"),
            ("hull", "Hull", "text"),
            ("port", "Port", "text"),
            ("crew", "Crew", "integer"),
            ("length", "Length", "number"),
            ("owner", "Owner", "text"),
        ),
    )

    # When the presentation is read
    response = await client.get("/api/presentation")

    # Then the name column appears once, followed by the next four properties
    assert response.status_code == 200, response.text
    assert response.json()["object_types"]["barge"]["columns"] == [
        NAME_COLUMN,
        column("hull", "Hull"),
        column("port", "Port"),
        column("crew", "Crew"),
        column("length", "Length"),
    ]


async def test_get_presentation_needs_a_member(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given no credentials
    anonymous = await client.get("/api/presentation", headers={"Authorization": ""})

    # Then the presentation is refused
    assert anonymous.status_code == 401, anonymous.text

    # Given local-developer without a Team
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")
    finally:
        await database.close()

    # When the presentation is read
    response = await client.get("/api/presentation")

    # Then it is refused with the D6 sentence
    assert response.status_code == 403, response.text
    assert response.json() == NO_TEAM
