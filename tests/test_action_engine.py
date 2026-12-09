from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from pydantic import SecretStr
from test_dataset_support import approve, create_people, finish_preview, role, workspace

from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.ontology_writes import Cause, delete_records
from harbor.schemas import Proposal, Workspace

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
ROOT = "/api"
SECOND = "second-reviewer"
SECOND_TOKEN = f"second-reviewer-{uuid4().hex}"


async def lab(client: httpx.AsyncClient, settings: Settings) -> Workspace:
    await approve(client, await finish_preview(client, settings, await create_people(client)))
    return await workspace(client)


def person_and_quote(value: Workspace) -> tuple[str, str, str]:
    assert value.ontology is not None
    person = value.ontology.objects[0]
    source = (
        next(e for e in value.evidence if e.id == person.source.evidence_id)
        if person.source
        else value.evidence[0]
    )
    return (
        person.id,
        source.id,
        f'"name": "{person.name}"'
        if f'"name": "{person.name}"' in source.content
        else source.content[:20],
    )


async def propose(
    client: httpx.AsyncClient, body: dict[str, Any], version: int | None = None
) -> httpx.Response:
    if version is None:
        version = (await workspace(client)).meta.version
    return await client.post(
        f"{ROOT}/proposals",
        json={
            "title": body.pop("title", "Reviewed change"),
            "expected_version": version,
            "idempotency_key": str(uuid4()),
            **body,
        },
    )


async def decide(
    client: httpx.AsyncClient,
    proposal_id: str,
    decision: str = "approved",
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> httpx.Response:
    return await client.post(
        f"{ROOT}/proposals/{proposal_id}/review", json={"decision": decision}, headers=headers
    )


async def organization(
    client: httpx.AsyncClient, settings: Settings
) -> tuple[Workspace, str, str, str]:
    value = await lab(client, settings)
    person, evidence, quote = person_and_quote(value)
    created = await propose(
        client,
        {
            "action": "create_object",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"object_type": "organization", "name": "Northwind"},
        },
    )
    assert created.status_code == 200, created.text
    assert (await decide(client, created.json()["id"])).status_code == 200
    value = await workspace(client)
    assert value.ontology is not None
    org = next(o for o in value.ontology.objects if o.name == "Northwind")
    return value, person, org.id, quote


async def history(client: httpx.AsyncClient, object_id: str) -> list[tuple[str, str, str]]:
    response = await client.get(f"{ROOT}/objects/{object_id}/history")
    return [(e["kind"], e["operation"], e["cause_id"]) for e in response.json()]


async def test_create_object_link_and_retire_through_reviewed_proposals(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    value, person, org, quote = await organization(client, settings)
    evidence = person_and_quote(value)[1]
    link = await propose(
        client,
        {
            "action": "create_link",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"link_type": "employed", "source": person, "target": org},
        },
    )
    assert link.status_code == 200, link.text
    proposal = Proposal.model_validate(link.json())
    assert proposal.changes is not None and len(proposal.changes.links) == 1
    assert proposal.citation is not None and proposal.citation.quote == quote
    assert (await decide(client, proposal.id)).status_code == 200
    created = proposal.changes.links[0].id
    assert ("link", "created", proposal.id) in await history(client, person)

    retire = await propose(
        client,
        {
            "action": "retire_link",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"link": created, "reason": "Recorded in error"},
        },
    )
    assert retire.status_code == 200, retire.text
    assert (await decide(client, retire.json()["id"])).status_code == 200
    after = await workspace(client)
    assert after.ontology is not None and not any(
        link.id == created for link in after.ontology.links
    )
    assert ("link", "deleted", retire.json()["id"]) in await history(client, person)
    log = (await client.get(f"{ROOT}/action-types/create_link/log")).json()
    assert [entry["id"] for entry in log] == [proposal.id]


async def test_a_custom_type_needs_no_code(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    value, person, org, quote = await organization(client, settings)
    definition = {
        "id": "record_employment",
        "label": "Record employment",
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
    }
    saved = await client.post(
        f"{ROOT}/action-types/record_employment/versions",
        json={"request_id": str(uuid4()), "definition": definition},
    )
    assert saved.status_code == 201, saved.text
    assert (
        await client.post(
            f"{ROOT}/action-types/record_employment/activation",
            json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
            headers=org_fixture.APPROVER_HEADERS,
        )
    ).status_code == 200
    evidence = person_and_quote(value)[1]
    proposed = await propose(
        client,
        {
            "action": "record_employment",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"person": person, "employer": org},
        },
    )
    assert proposed.status_code == 200, proposed.text
    assert proposed.json()["action_version"] == 1
    assert (await decide(client, proposed.json()["id"])).status_code == 200
    after = await workspace(client)
    assert after.ontology is not None
    assert any(link.source_id == person and link.target_id == org for link in after.ontology.links)


@pytest.mark.parametrize(
    "problem",
    [
        "wrong endpoints",
        "quote not in source",
        "no source",
        "unknown parameter",
        "missing parameter",
        "wrong object type",
    ],
)
async def test_invalid_proposals_are_refused_and_change_nothing(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None, problem: str
) -> None:
    value, person, org, quote = await organization(client, settings)
    evidence = person_and_quote(value)[1]
    body: dict[str, Any] = {
        "action": "create_link",
        "evidence_ids": [evidence],
        "quote": quote,
        "parameters": {"link_type": "employed", "source": person, "target": org},
    }
    match problem:
        case "wrong endpoints":
            body["parameters"] = {"link_type": "employed", "source": org, "target": person}
        case "quote not in source":
            body["quote"] = "This sentence is not in the source"
        case "no source":
            body["evidence_ids"] = []
        case "unknown parameter":
            body["parameters"] = {**body["parameters"], "extra": "x"}
        case "missing parameter":
            body["parameters"] = {"link_type": "employed", "source": person}
        case "wrong object type":
            body = {
                "action": "create_object",
                "evidence_ids": [evidence],
                "quote": quote,
                "parameters": {"object_type": "vessel", "name": "Nope"},
            }
    before = await workspace(client)

    response = await propose(client, body)

    assert response.status_code == 422, response.text
    after = await workspace(client)
    assert after.proposals == before.proposals and after.ontology == before.ontology


async def test_every_member_with_a_team_may_propose_and_nobody_approves_their_own(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given an active custom task type and a proposer in a read-only Team
    await lab(client, settings)
    definition = {
        "id": "reviewer_note",
        "label": "Reviewer note",
        "parameters": [],
        "edits": [{"op": "create_task"}],
    }
    saved = await client.post(
        f"{ROOT}/action-types/reviewer_note/versions",
        json={"request_id": str(uuid4()), "definition": definition},
    )
    assert saved.status_code == 201, saved.text
    activated = await client.post(
        f"{ROOT}/action-types/reviewer_note/activation",
        json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert activated.status_code == 200, activated.text
    await role(settings, "investigator")

    # When the read-only member proposes it and then decides her own proposal
    proposed = await propose(client, {"action": "reviewer_note", "evidence_ids": []})
    assert proposed.status_code == 200, proposed.text
    own = await decide(client, proposed.json()["id"], headers=None)

    # Then she may propose but not approve her own change
    assert own.status_code == 403
    assert own.json() == {"detail": "You proposed this change"}

    # And a user without a Team may not propose at all
    version = (await workspace(client)).meta.version
    await role(settings, "viewer")
    refused = await propose(client, {"action": "create_task", "evidence_ids": []}, version)
    assert refused.status_code == 403
    assert refused.json() == {"detail": "Ask a system admin to assign you to a Team."}


async def test_automatic_task_types_are_approved_at_once(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    await lab(client, settings)
    definition = {
        "id": "quick_task",
        "label": "Quick task",
        "parameters": [{"name": "note", "label": "Note", "kind": "text"}],
        "edits": [{"op": "create_task", "title": "$note"}],
        "review": "automatic",
    }
    await client.post(
        f"{ROOT}/action-types/quick_task/versions",
        json={"request_id": str(uuid4()), "definition": definition},
    )
    await client.post(
        f"{ROOT}/action-types/quick_task/activation",
        json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )

    response = await propose(
        client,
        {"action": "quick_task", "evidence_ids": [], "parameters": {"note": "Call the registry"}},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved" and response.json()["reviewed_by"] == "automatic"
    assert [t.title for t in (await workspace(client)).tasks] == ["Call the registry"]


@pytest.fixture
async def second_reviewer(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    users = {**(settings.development_users or {}), SECOND: SecretStr(SECOND_TOKEN)}
    config = settings.model_copy(update={"development_users": users})
    database = Database(config)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, SECOND, "reviewer")
    finally:
        await database.close()
    app = create_app(config)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {SECOND_TOKEN}"},
        ) as other:
            yield other


async def test_the_approver_policy_needs_a_second_person_above_the_proposer(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    second_reviewer: httpx.AsyncClient,
) -> None:
    value, person, org, quote = await organization(client, settings)
    definition = {
        "id": "checked_employment",
        "label": "Checked employment",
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
        "review": "approver",
        "evidence": {"min_sources": 1, "quote_required": True},
    }
    await client.post(
        f"{ROOT}/action-types/checked_employment/versions",
        json={"request_id": str(uuid4()), "definition": definition},
    )
    await client.post(
        f"{ROOT}/action-types/checked_employment/activation",
        json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    proposed = await propose(
        client,
        {
            "action": "checked_employment",
            "evidence_ids": [person_and_quote(value)[1]],
            "quote": quote,
            "parameters": {"person": person, "employer": org},
        },
    )
    assert proposed.status_code == 200, proposed.text

    # When the proposer, a colleague in her own Team and the global approver decide it
    own = await decide(client, proposed.json()["id"], headers=None)
    colleague = await second_reviewer.post(
        f"{ROOT}/proposals/{proposed.json()['id']}/review", json={"decision": "approved"}
    )
    other = await decide(client, proposed.json()["id"])

    # Then only the approver above the proposer's Team may approve it
    assert own.status_code == 403 and own.json() == {"detail": "You proposed this change"}
    assert colleague.status_code == 403
    assert colleague.json() == {
        "detail": "Only a higher Team or a global approver can approve this change"
    }
    assert other.status_code == 200, other.text
    assert other.json()["reviewed_by"] == org_fixture.APPROVER


async def test_stale_changes_are_refused_at_approval(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    value, person, org, quote = await organization(client, settings)
    evidence = person_and_quote(value)[1]
    link = await propose(
        client,
        {
            "action": "create_link",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"link_type": "employed", "source": person, "target": org},
        },
    )
    assert (await decide(client, link.json()["id"])).status_code == 200
    link_id = link.json()["changes"]["links"][0]["id"]
    retire = {
        "action": "retire_link",
        "evidence_ids": [evidence],
        "quote": quote,
        "parameters": {"link": link_id, "reason": "Duplicate"},
    }
    first, second = await propose(client, dict(retire)), await propose(client, dict(retire))
    assert (await decide(client, first.json()["id"])).status_code == 200
    assert (await decide(client, second.json()["id"])).status_code == 409

    pending = await propose(
        client,
        {
            "action": "create_link",
            "evidence_ids": [evidence],
            "quote": quote,
            "parameters": {"link_type": "employed", "source": person, "target": org},
        },
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await delete_records(session, "object", [org], Cause("test", "reset", "test"))
    finally:
        await database.close()
    response = await decide(client, pending.json()["id"])
    assert response.status_code == 409, response.text
    statuses = {p.id: p.status for p in (await workspace(client)).proposals}
    assert (
        statuses[second.json()["id"]] == "pending" and statuses[pending.json()["id"]] == "pending"
    )


def test_proposals_saved_before_action_types_still_parse() -> None:
    legacy = Proposal.model_validate(
        {
            "id": "p1",
            "title": "Old task",
            "action": "create_task",
            "expected_version": 1,
            "evidence_ids": [],
            "status": "approved",
            "proposed_by": "a",
            "idempotency_key": "legacy-key",
        }
    )
    assert legacy.action_version == 1 and legacy.parameters == {} and legacy.changes is None


async def replay(client: httpx.AsyncClient, body: dict[str, Any]) -> httpx.Response:
    return await client.post(f"{ROOT}/proposals", json=body)


async def test_built_in_proposals_replay_in_either_parameter_shape(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    value = await lab(client, settings)
    task = await propose(client, {"action": "create_task", "title": "Check payroll"})
    assert (await decide(client, task.json()["id"])).status_code == 200
    task_id = (await workspace(client)).tasks[-1].id
    body = {
        "title": "Payroll checked",
        "action": "complete_task",
        "parameters": {"target": task_id},
        "evidence_ids": [],
        "expected_version": (await workspace(client)).meta.version,
        "idempotency_key": str(uuid4()),
    }
    first = await replay(client, body)
    assert first.status_code == 200, first.text
    # The dialog sends parameters; the older callers send target_id. Both replay the proposal.
    assert (await replay(client, body)).json()["id"] == first.json()["id"]
    legacy = {k: v for k, v in body.items() if k != "parameters"} | {"target_id": task_id}
    assert (await replay(client, legacy)).json()["id"] == first.json()["id"]
    changed = body | {"parameters": {"target": "another-task"}}
    assert (await replay(client, changed)).status_code == 409
    unknown = body | {"idempotency_key": str(uuid4()), "parameters": {"target": task_id, "x": "1"}}
    assert (await replay(client, unknown)).status_code == 422

    assert value.ontology is not None
    first_id, second_id = value.ontology.objects[0].id, value.ontology.objects[1].id
    merge = {
        "title": "Same person",
        "action": "merge_entities",
        "target_id": first_id,
        "other_id": second_id,
        "evidence_ids": [],
        "expected_version": (await workspace(client)).meta.version,
        "idempotency_key": str(uuid4()),
    }
    merged = await replay(client, merge)
    assert merged.status_code == 200, merged.text
    assert merged.json()["parameters"] == {"other": second_id, "target": first_id}
    assert (await replay(client, merge)).json()["id"] == merged.json()["id"]


async def test_proposals_follow_the_active_version_while_a_draft_waits(
    settings: Settings,
    org: org_fixture.Org,
    dataset_lab: None,
    client: httpx.AsyncClient,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given an active version 1 and a waiting draft that drops the evidence rule
    value, person, org_id, quote = await organization(client, settings)
    definition: dict[str, Any] = {
        "id": "record_employment",
        "label": "Record employment",
        "parameters": [
            {"name": "person", "label": "Person", "kind": "object", "object_types": ["person"]},
            {"name": "employer", "label": "Employer", "kind": "object"},
        ],
        "edits": [
            {"op": "create_link", "type": "employed", "source": "$person", "target": "$employer"}
        ],
        "evidence": {"min_sources": 1, "quote_required": True},
    }
    draft = {"label": "Record employer", "evidence": {"min_sources": 0, "quote_required": False}}
    for current in [definition, definition | draft]:
        saved = await client.post(
            f"{ROOT}/action-types/record_employment/versions",
            json={"request_id": str(uuid4()), "definition": current},
        )
        assert saved.status_code == 201, saved.text
    activated = await client.post(
        f"{ROOT}/action-types/record_employment/activation",
        json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert activated.status_code == 200, activated.text

    # When local-developer and vic, a read-only Team's member, list the action types
    listed = (await client.get(f"{ROOT}/action-types")).json()
    viewed = (await client_as("vic").get(f"{ROOT}/action-types")).json()

    # Then both see version 1 active and version 2 as the draft: definitions are for every user
    entry = next(e for e in listed if not e["builtin"])
    assert (entry["definition"]["version"], entry["definition"]["label"]) == (
        1,
        "Record employment",
    )
    assert (entry["draft"]["version"], entry["draft"]["label"]) == (2, "Record employer")
    assert next(e for e in viewed if not e["builtin"]) == entry

    # And a proposal follows version 1: it waits for an approver, who approves it
    proposed = await propose(
        client,
        {
            "action": "record_employment",
            "evidence_ids": [person_and_quote(value)[1]],
            "quote": quote,
            "parameters": {"person": person, "employer": org_id},
        },
    )
    assert proposed.status_code == 200, proposed.text
    assert (proposed.json()["action_version"], proposed.json()["status"]) == (1, "pending")
    approved = await decide(client, proposed.json()["id"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["reviewed_by"] == org_fixture.APPROVER


async def test_every_user_reads_the_action_log_and_saved_versions(
    settings: Settings,
    org: org_fixture.Org,
    dataset_lab: None,
    client: httpx.AsyncClient,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given a lab workspace, a task proposed by local-developer (root Team) and one by vic
    await lab(client, settings)
    vic = client_as("vic")
    for proposer, title in [(client, "Root task"), (vic, "Vic task")]:
        proposed = await propose(
            proposer, {"title": title, "action": "create_task", "evidence_ids": []}
        )
        assert proposed.status_code == 200, proposed.text

    # When vic and cara read the built-in type's versions and its log
    versions = await vic.get(f"{ROOT}/action-types/create_task/versions")
    log = await vic.get(f"{ROOT}/action-types/create_task/log")
    full = await client_as("cara").get(f"{ROOT}/action-types/create_task/log")

    # Then vic reads the versions as everyone does, and the log lists only what D11 shows her
    assert versions.status_code == 200, versions.text
    assert versions.json() == (await client.get(f"{ROOT}/action-types/create_task/versions")).json()
    assert log.status_code == 200, log.text
    assert [p["title"] for p in log.json()] == ["Vic task"]
    assert full.status_code == 200, full.text
    assert sorted(p["title"] for p in full.json()) == ["Root task", "Vic task"]
