import httpx
import org_fixture
import pytest
from e10_support import activate_policy, quality_decision
from test_dataset_support import PREFIX, create_people, finish_preview, workspace

from harbor.config import Settings
from harbor.dataset_contracts import DatasetRevision

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]


async def test_server_applies_blocker_without_client_policy_selection(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client, b"id,name,country\n001,Ada,\n")
    version = await activate_policy(client, fixture.dataset, "blocking")
    value = await finish_preview(client, settings, fixture)
    assert value.quality_policy_version == version
    assert value.status == "blocked", (await client.get("/api/jobs")).text
    assert value.quality_report is not None
    assert value.quality_report.results[0].status == "failed"
    response = await client.post(
        f"{PREFIX}/{value.dataset_id}/revisions/{value.id}/approve",
        json=quality_decision(value).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409
    assert not (await workspace(client)).evidence


async def test_warning_requires_exact_acknowledgement_and_retry_is_idempotent(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client, b"id,name,country\n001,Ada,\n")
    await activate_policy(client, fixture.dataset, "warning")
    value = await finish_preview(client, settings, fixture)
    assert value.status == "ready"
    payload = quality_decision(value).model_dump(mode="json")
    path = f"{PREFIX}/{value.dataset_id}/revisions/{value.id}/approve"
    denied = await client.post(path, json=payload, headers=org_fixture.APPROVER_HEADERS)
    assert denied.status_code == 409, denied.text
    payload["acknowledged_warning_ids"] = ["country-required"]
    response = await client.post(path, json=payload, headers=org_fixture.APPROVER_HEADERS)
    assert response.status_code == 200, response.text
    approved = DatasetRevision.model_validate(response.json())
    assert approved.acknowledged_warning_ids == ["country-required"]
    before = await workspace(client)
    replay = await client.post(path, json=payload, headers=org_fixture.APPROVER_HEADERS)
    assert replay.status_code == 200, replay.text
    assert await workspace(client) == before
    payload["acknowledged_warning_ids"] = []
    assert (
        await client.post(path, json=payload, headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 409


async def test_new_active_policy_requires_fresh_preview_even_for_identical_upload(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    await activate_policy(client, fixture.dataset, "warning")
    first = await finish_preview(client, settings, fixture)
    response = await client.post(
        f"{PREFIX}/{first.dataset_id}/revisions/{first.id}/approve",
        json=quality_decision(first).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    before = await workspace(client)
    next_version = await activate_policy(client, fixture.dataset, "blocking")
    second = await finish_preview(client, settings, fixture)
    assert second.id != first.id
    assert second.quality_policy_version == next_version
    response = await client.post(
        f"{PREFIX}/{second.dataset_id}/revisions/{second.id}/approve",
        json=quality_decision(second).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    after = await workspace(client)
    assert after.ontology == before.ontology
    assert after.evidence == before.evidence


async def test_policy_activation_makes_existing_preview_stale(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    original = await finish_preview(client, settings, fixture)
    await activate_policy(client, fixture.dataset, "blocking")
    response = await client.post(
        f"{PREFIX}/{original.dataset_id}/revisions/{original.id}/approve",
        json=quality_decision(original).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409, response.text


async def test_forged_quality_binding_does_not_publish(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    await activate_policy(client, fixture.dataset, "blocking")
    value = await finish_preview(client, settings, fixture)
    payload = quality_decision(value).model_dump(mode="json")
    payload["quality_report_digest"] = "0" * 64
    response = await client.post(
        f"{PREFIX}/{value.dataset_id}/revisions/{value.id}/approve",
        json=payload,
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409, response.text
    assert not (await workspace(client)).evidence
