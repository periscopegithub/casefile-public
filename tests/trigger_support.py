from collections.abc import Mapping
from typing import Any

import httpx
import org_fixture
from type_change_support import BASE

FLAG: dict[str, Any] = {
    "id": "flag_shipment",
    "version": 1,
    "label": "Flag shipment",
    "description": "",
    "parameters": [{"name": "shipment", "label": "Shipment", "kind": "object"}],
    "edits": [{"op": "create_task", "title": "Review the flagged shipment"}],
    "review": "automatic",
    "evidence": {"min_sources": 0, "quote_required": False},
}


def high_value(**update: Any) -> dict[str, Any]:
    return {
        "id": "flag_high_value",
        "label": "Flag high-value shipments",
        "watch": {
            "kind": "base",
            "types": ["shipment"],
            "filters": [{"property": "received_crates", "op": "range", "gte": 100}],
        },
        "condition": {"kind": "enters_set"},
        "effect": {
            "action": "flag_shipment",
            "title": "Review high-value shipment",
            "parameters": {"shipment": "$object"},
        },
        **update,
    }


async def activate_action(client: httpx.AsyncClient, definition: dict[str, Any] = FLAG) -> None:
    action = definition["id"]
    saved = await client.post(
        f"{BASE}/action-types/{action}/versions",
        json={"request_id": f"{action}-save", "definition": definition},
    )
    assert saved.status_code == 201, saved.text
    activated = await client.post(
        f"{BASE}/action-types/{action}/activation",
        json={"request_id": f"{action}-on", "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert activated.status_code == 200, activated.text


async def save_trigger(
    client: httpx.AsyncClient, definition: dict[str, Any], request_id: str
) -> httpx.Response:
    return await client.post(
        f"{BASE}/triggers/{definition['id']}/versions",
        json={"request_id": request_id, "definition": definition},
    )


async def activate_trigger(
    client: httpx.AsyncClient,
    trigger_id: str,
    version: int | None,
    expected: int | None,
    request_id: str,
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> httpx.Response:
    """Activate as the helper approver; headers=None activates as the client's own user."""
    return await client.post(
        f"{BASE}/triggers/{trigger_id}/activation",
        json={"request_id": request_id, "version": version, "expected_active_version": expected},
        headers=headers,
    )


async def armed(client: httpx.AsyncClient, definition: dict[str, Any] | None = None) -> str:
    await activate_action(client)
    definition = definition or high_value()
    saved = await save_trigger(client, definition, f"{definition['id']}-v1")
    assert saved.status_code == 201, saved.text
    activated = await activate_trigger(client, definition["id"], 1, None, f"{definition['id']}-on")
    assert activated.status_code == 200, activated.text
    return str(definition["id"])
