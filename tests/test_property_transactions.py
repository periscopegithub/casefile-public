from typing import Any

import anyio
import httpx
import org_fixture
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_dataset_support import approve, create_people, finish_preview, role, workspace
from test_property_api import ROOT, selection_request

import harbor.action_access as access_module
import harbor.property_actions as property_actions
from harbor.auth import Identity, Member, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import NO_TEAM
from harbor.schemas import Proposal
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]


class InjectedStorageFailure(RuntimeError):
    pass


async def pending_proposal(client: httpx.AsyncClient, settings: Settings) -> Proposal:
    fixture = await create_people(client)
    await approve(client, await finish_preview(client, settings, fixture))
    request = await selection_request(client)
    response = await client.post(f"{ROOT}/proposals", json=request.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    return Proposal.model_validate(response.json())


async def test_revocation_while_waiting_for_workspace_lock_prevents_approval(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = await pending_proposal(client, settings)
    before = await workspace(client)
    checked = anyio.Event()
    responses: list[httpx.Response] = []

    async def observe_member(
        session: AsyncSession, identity: Identity, *, needs_team: bool = True, lock: bool = False
    ) -> Member:
        member = await require_member(session, identity, needs_team=needs_team, lock=lock)
        checked.set()
        return member

    async def attempt() -> None:
        responses.append(
            await client.post(
                f"{ROOT}/proposals/{pending.id}/review",
                json={"decision": "approved"},
            )
        )

    monkeypatch.setattr(access_module, "require_member", observe_member)
    database = Database(settings)
    try:
        with anyio.fail_after(10):
            async with anyio.create_task_group() as tasks:
                async with database.sessions.begin() as session:
                    await load_workspace(session, locked=True)
                    tasks.start_soon(attempt)
                    await checked.wait()
                    await org_fixture.revoke_member(session, "local-developer")
        assert (responses[0].status_code, responses[0].json()) == (403, {"detail": NO_TEAM})
        await role(settings, "reviewer")
        assert await workspace(client) == before
    finally:
        await database.close()


async def test_storage_failure_rolls_back_decision_display_and_audit(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = await pending_proposal(client, settings)
    before = await workspace(client)
    original = property_actions.pin_value

    async def fail_after_write(*args: Any, **kwargs: Any) -> None:
        await original(*args, **kwargs)
        raise InjectedStorageFailure

    monkeypatch.setattr(property_actions, "pin_value", fail_after_write)
    with pytest.raises(InjectedStorageFailure):
        await client.post(
            f"{ROOT}/proposals/{pending.id}/review",
            json={"decision": "approved"},
            headers=org_fixture.APPROVER_HEADERS,
        )
    assert await workspace(client) == before
