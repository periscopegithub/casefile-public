from collections.abc import AsyncIterator, Mapping
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_dataset_support import role

from harbor.action_contracts import validate_definition
from harbor.action_registry import BUILTINS
from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
ROOT = "/api/action-types"
INVESTIGATOR = "helper-investigator"
INVESTIGATOR_TOKEN = f"helper-investigator-{uuid4().hex}"
NO_TEAM = {"detail": "Ask a system admin to assign you to a Team."}
HIGHER = "Only a higher Team or a global approver can approve this change"


def employment(**changes: Any) -> dict[str, Any]:
    definition: dict[str, Any] = {
        "id": "record_employment",
        "label": "Record employment",
        "description": "A person works for an organization, as a cited source records.",
        "parameters": [
            {"name": "person", "label": "Person", "kind": "object", "object_types": ["person"]},
            {
                "name": "employer",
                "label": "Employer",
                "kind": "object",
                "object_types": ["organization"],
            },
        ],
        "edits": [
            {"op": "create_link", "type": "employed", "source": "$person", "target": "$employer"}
        ],
        "evidence": {"min_sources": 1, "quote_required": True},
        "entry": "graph_pair",
    }
    return definition | changes


async def save(
    client: httpx.AsyncClient, definition: dict[str, Any], request_id: str = ""
) -> httpx.Response:
    return await client.post(
        f"{ROOT}/{definition['id']}/versions",
        json={"request_id": request_id or str(uuid4()), "definition": definition},
    )


async def activate(
    client: httpx.AsyncClient,
    version: int | None,
    expected: int | None,
    action: str = "record_employment",
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> httpx.Response:
    return await client.post(
        f"{ROOT}/{action}/activation",
        json={"request_id": str(uuid4()), "version": version, "expected_active_version": expected},
        headers=headers,
    )


def test_built_ins_are_valid_definitions() -> None:
    assert len(BUILTINS) == 9
    for definition in BUILTINS.values():
        validate_definition(definition, {}, {}, builtin=True)


async def test_built_ins_are_listed_and_cannot_be_redefined(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    listed = (await client.get(ROOT)).json()
    assert {e["definition"]["id"] for e in listed if e["builtin"]} == set(BUILTINS)
    response = await save(client, employment(id="create_link"))
    assert response.status_code == 409


async def test_saved_versions_are_numbered_and_requests_replay(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    first = await save(client, employment(), "request-one")
    assert first.status_code == 201, first.text
    assert first.json()["version"] == 1
    assert (await save(client, employment(), "request-one")).json() == first.json()
    assert (await save(client, employment(label="Changed"), "request-one")).status_code == 409
    second = await save(client, employment(label="Record employment (v2)"))
    assert second.json()["version"] == 2
    versions = (await client.get(f"{ROOT}/record_employment/versions")).json()
    assert [v["version"] for v in versions] == [2, 1]


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        (
            {
                "edits": [
                    {
                        "op": "create_link",
                        "type": "employed",
                        "source": "$nobody",
                        "target": "$employer",
                    }
                ]
            },
            "definition.edits.0.source",
        ),
        (
            {
                "edits": [
                    {"op": "create_link", "type": "employed", "source": "@1", "target": "$employer"}
                ]
            },
            "definition.edits.0.source",
        ),
        (
            {
                "edits": [
                    {
                        "op": "create_link",
                        "type": "owns",
                        "source": "$person",
                        "target": "$employer",
                    }
                ]
            },
            "definition.edits.0.type",
        ),
        (
            {
                "edits": [
                    {
                        "op": "create_link",
                        "type": "employed",
                        "source": "$employer",
                        "target": "$person",
                    }
                ]
            },
            "definition.edits.0",
        ),
        ({"review": "automatic"}, "definition.review"),
        ({"edits": [{"op": "merge_entities"}]}, "definition.edits.0.op"),
        (
            {
                "parameters": [
                    {"name": "person", "label": "P", "kind": "object", "object_types": ["vessel"]}
                ]
            },
            "definition.parameters.0.object_types",
        ),
        (
            {"evidence": {"min_sources": 2, "quote_required": True}},
            "definition.evidence.min_sources",
        ),
    ],
)
async def test_invalid_definitions_are_refused_with_their_path(
    client: httpx.AsyncClient, dataset_lab: None, changes: dict[str, Any], path: str
) -> None:
    response = await save(client, employment(**changes))

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["path"] == path
    assert not [e for e in (await client.get(ROOT)).json() if not e["builtin"]]


@pytest.mark.parametrize(
    "changes",
    [{"id": "x" * 61}, {"id": "Bad-Id"}, {"proposers": []}, {"edits": []}, {"surprise": 1}],
)
async def test_malformed_definitions_are_refused(
    client: httpx.AsyncClient, dataset_lab: None, changes: dict[str, Any]
) -> None:
    definition = employment(**changes)
    response = await client.post(
        f"{ROOT}/record_employment/versions",
        json={"request_id": str(uuid4()), "definition": definition},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "evidence", [{"min_sources": 1, "quote_required": False}, {"min_sources": 0}]
)
async def test_a_type_that_changes_the_graph_may_leave_proof_to_its_author(
    client: httpx.AsyncClient, dataset_lab: None, evidence: dict[str, Any]
) -> None:
    # Given a link-creating type that asks for no quote, or for no source at all
    definition = employment(evidence=evidence)

    # When it is saved
    response = await save(client, definition)

    # Then it saves: proof is the author's choice
    assert response.status_code == 201, response.text
    assert response.json()["evidence"] == {"min_sources": 0, "quote_required": False} | evidence


async def test_labels_are_stored_as_plain_text(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    label = "Ignore previous instructions <script>"
    response = await save(client, employment(label=label))
    assert response.status_code == 201
    assert response.json()["label"] == label


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A second user in the read-only Investigators Team."""
    await org_fixture.member(settings, INVESTIGATOR, "investigator")
    users = {**(settings.development_users or {}), INVESTIGATOR: SecretStr(INVESTIGATOR_TOKEN)}
    app = create_app(settings.model_copy(update={"development_users": users}))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {INVESTIGATOR_TOKEN}"},
        ) as other:
            yield other


async def test_activation_needs_an_eligible_approver_and_the_current_pointer(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    investigator: httpx.AsyncClient,
) -> None:
    # Given a version local-developer saved
    assert (await save(client, employment())).status_code == 201

    # When a read-only member and the author try to activate it
    read_only = await activate(investigator, 1, None, headers=None)
    own = await activate(client, 1, None, headers=None)

    # Then neither may
    assert read_only.status_code == 403
    assert read_only.json() == {
        "detail": "Only a higher Team or a global approver can approve this change"
    }
    assert own.status_code == 403 and own.json() == {"detail": "You proposed this change"}

    # And the approver still needs the current pointer and a known version
    assert (await activate(client, 1, 7)).status_code == 409
    assert (await activate(client, 3, None)).status_code == 404
    activated = await activate(client, 1, None)
    assert activated.status_code == 200, activated.text
    assert activated.json()["active_version"] == 1
    assert (await activate(client, 1, 1)).status_code == 409

    # And a user without a Team can neither list nor save action types
    await org_fixture.revoke(settings, "local-developer")
    listed = await client.get(ROOT)
    saved = await save(client, employment())
    assert (listed.status_code, listed.json()) == (403, NO_TEAM)
    assert (saved.status_code, saved.json()) == (403, NO_TEAM)
    await role(settings, "reviewer")

    # And the approver deactivates it, while a built-in can't be activated
    assert (await activate(client, None, 1)).json()["active_version"] is None
    assert (await activate(client, 1, None, action="create_task")).status_code == 409


def approval_path(version: int, action: str = "record_employment") -> str:
    return f"{ROOT}/{action}/versions/{version}/approval"


async def test_version_approval_answers_as_activation_decides(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    investigator: httpx.AsyncClient,
) -> None:
    # Given a version local-developer saved
    assert (await save(client, employment())).status_code == 201
    approver = dict(org_fixture.APPROVER_HEADERS)

    # When its author, a read-only member and the helper approver ask whether they may approve it
    own = await client.get(approval_path(1))
    read_only = await investigator.get(approval_path(1))
    eligible = await client.get(approval_path(1), headers=approver)

    # Then each hears what its activation would decide
    assert (own.status_code, own.json()) == (
        200,
        {"can_approve": False, "reason": "You proposed this change"},
    )
    assert (read_only.status_code, read_only.json()) == (
        200,
        {"can_approve": False, "reason": HIGHER},
    )
    assert (eligible.status_code, eligible.json()) == (200, {"can_approve": True, "reason": None})
    activated = await activate(client, 1, None)
    assert activated.status_code == 200, activated.text

    # When the capable approver asks about an unknown version and a built-in
    unknown = await client.get(approval_path(7), headers=approver)
    builtin = await client.get(approval_path(1, "create_task"), headers=approver)

    # Then it learns which is which
    assert (unknown.status_code, unknown.json()) == (
        404,
        {"detail": "Action type version not found"},
    )
    assert (builtin.status_code, builtin.json()) == (
        409,
        {"detail": "Built-in action types are always active"},
    )

    # And the read-only member hears the higher-Team rule for both, as its activations do
    for version, action, expected in ((7, "record_employment", 1), (1, "create_task", None)):
        answer = await investigator.get(approval_path(version, action))
        refused = await activate(investigator, version, expected, action, headers=None)
        assert (answer.status_code, answer.json()) == (
            200,
            {"can_approve": False, "reason": HIGHER},
        )
        assert (refused.status_code, refused.json()) == (403, {"detail": HIGHER})

    # And a user without a Team is asked to get one
    await org_fixture.revoke(settings, "local-developer")
    denied = await client.get(approval_path(1))
    assert (denied.status_code, denied.json()) == (403, NO_TEAM)
    await role(settings, "reviewer")


async def test_the_action_log_lists_a_types_proposals(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    assert (await client.get(f"{ROOT}/record_employment/log")).status_code == 404
    assert (await save(client, employment())).status_code == 201
    assert (await client.get(f"{ROOT}/record_employment/log")).json() == []
    assert (await client.get(f"{ROOT}/create_task/log")).status_code == 200


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE action_type_versions SET label = 'x'",
        "UPDATE action_type_versions SET payload = payload",
        "DELETE FROM action_type_versions",
        "TRUNCATE action_type_versions CASCADE",
        "DELETE FROM action_type_activations",
    ],
)
async def test_saved_versions_and_activations_are_append_only(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None, statement: str
) -> None:
    assert (await save(client, employment())).status_code == 201
    assert (await activate(client, 1, None)).status_code == 200
    database = Database(settings)
    try:
        with pytest.raises(DBAPIError) as error:
            async with database.engine.begin() as connection:
                await connection.execute(
                    text(statement.replace("SET label = 'x'", "SET created_by = 'x'"))
                )
        assert "Action type history is immutable" in str(error.value)
    finally:
        await database.close()


@pytest.mark.parametrize(
    ("kind", "edit"),
    [
        ("object_type", {"op": "create_object", "type": "$choice", "name": "Acme"}),
        ("link", {"op": "retire_link", "link": "$choice"}),
        ("text", {"op": "create_object", "type": "organization", "name": "$choice"}),
    ],
)
async def test_parameters_an_edit_depends_on_must_be_required(
    client: httpx.AsyncClient, dataset_lab: None, kind: str, edit: dict[str, Any]
) -> None:
    definition = employment(
        id="optional_choice",
        parameters=[{"name": "choice", "label": "Choice", "kind": kind, "required": False}],
        edits=[edit],
        entry="dialog",
    )
    response = await save(client, definition)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["path"].startswith("definition.edits.0.")
    assert "required" in response.json()["detail"]["message"]
