from uuid import uuid4

import httpx
import pytest
from test_dataset_support import PREFIX, create_people, queue
from test_organisation_ai import INVESTIGATOR, ask, audit_of
from test_organisation_ai import org as org
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection
from test_plugin_eligibility_failure import unavailable
from test_summary_api_support import SUMMARIES, queue_summary, summary_fixture

from harbor.analytical_contracts import AnalyticalTrace
from harbor.assistant import composition
from harbor.assistant.plugin_eligibility import PluginEligibilityUnavailable
from harbor.chat_contracts import ConversationDetail
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.dataset_contracts import DatasetRevision
from harbor.jobs import claim_job
from harbor.summary_run_contracts import SummaryRun
from harbor.worker import process_job, run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]


@pytest.mark.usefixtures("dataset_lab")
async def test_dataset_preview_survives_unavailable_plugin_eligibility(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a valid queued dataset preview and unavailable assistant eligibility.
    value = await queue(client, await create_people(client))
    monkeypatch.setattr(composition, "switch_choices", unavailable)

    # When the worker dispatches the real dataset handler.
    await run_worker(settings, once=True)

    # Then the preview remains usable without an assistant composition.
    response = await client.get(f"{PREFIX}/{value.dataset_id}/revisions/{value.id}")
    result = DatasetRevision.model_validate_json(response.content)
    assert result.status == "ready"
    assert result.counts["new"] == 2


@pytest.mark.usefixtures("dataset_lab")
async def test_summary_preview_survives_unavailable_plugin_eligibility(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a valid queued summary and unavailable assistant eligibility.
    value = await queue_summary(client, await summary_fixture(client, settings))
    monkeypatch.setattr(composition, "switch_choices", unavailable)

    # When the worker dispatches the real summary handler.
    await run_worker(settings, once=True)

    # Then the exact input is calculated without an assistant composition.
    response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
    result = SummaryRun.model_validate_json(response.content)
    assert result.status == "ready"
    assert result.result is not None and result.result.input_rows == 2


async def test_personal_eligibility_refusal_finalizes_trace_and_audit(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given a queued personal turn whose eligibility fails before dispatch.
    config, clients = org
    client = clients["investigator"]
    url, turn_id = await ask(client)
    monkeypatch.setattr(composition, "switch_choices", unavailable)

    # When the worker handles that refusal.
    await run_worker(config, once=True)

    # Then job, trace and audit agree on one terminal failure, without inference.
    detail = ConversationDetail.model_validate_json((await client.get(url)).content)
    trace = AnalyticalTrace.model_validate_json(
        (await client.get(f"{url}/turns/{turn_id}/trace")).content
    )
    events = [event for event in await audit_of(config) if event[2] == turn_id]
    failures = [event for event in events if event[1] == "personal_chat.failed"]
    assert (trace.outcome, failures) == (
        "failed",
        [(INVESTIGATOR, "personal_chat.failed", turn_id)],
    )
    assert detail.turns[-1].run.status == "failed"
    assert detail.turns[-1].run.error == str(PluginEligibilityUnavailable())
    assert trace.dispatches == 0 and connection.calls == 0


@pytest.mark.parametrize("interruption", ["cancelled", "superseded"])
async def test_eligibility_refusal_preserves_cancelled_or_superseded_personal_turn(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    monkeypatch: pytest.MonkeyPatch,
    interruption: str,
) -> None:
    # Given a claimed turn that is cancelled or assigned a different worker lease.
    config, clients = org
    client = clients["investigator"]
    url, turn_id = await ask(client)
    database = Database(config)
    try:
        claimed = await claim_job(database.sessions, config)
        assert claimed is not None and claimed.id == turn_id
        if interruption == "cancelled":
            response = await client.post(f"{url}/turns/{turn_id}/cancel")
            assert response.status_code == 200
        else:
            async with database.sessions.begin() as session:
                active = await session.get(JobRow, turn_id)
                assert active is not None
                active.lease_token = str(uuid4())
        monkeypatch.setattr(composition, "switch_choices", unavailable)

        # When the earlier worker encounters unavailable eligibility.
        await process_job(database, config, claimed)

        # Then it cannot overwrite cancellation or another worker's trace/state.
        detail = ConversationDetail.model_validate_json((await client.get(url)).content)
        trace = AnalyticalTrace.model_validate_json(
            (await client.get(f"{url}/turns/{turn_id}/trace")).content
        )
        expected = (
            ("cancelled", "cancelled") if interruption == "cancelled" else ("running", "queued")
        )
        assert (detail.turns[-1].run.status, trace.outcome) == expected
        assert (INVESTIGATOR, "personal_chat.failed", turn_id) not in await audit_of(config)
    finally:
        await database.close()
