import httpx
import pytest
from test_organisation_ai import ask, turn
from test_organisation_ai import org as org
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection

from harbor.assistant import composition
from harbor.assistant.plugin_eligibility import PluginEligibilityUnavailable
from harbor.assistant.runtime import Assistant
from harbor.config import Settings
from harbor.plugin_switch_contracts import PluginChoice
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio


def unavailable(_: Assistant, settings: Settings) -> tuple[PluginChoice, ...]:
    raise PluginEligibilityUnavailable()


async def test_inventory_failure_is_a_clear_api_refusal(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a release eligibility failure at its filesystem seam.
    _, clients = org
    monkeypatch.setattr(composition, "switch_choices", unavailable)
    # When the administrator inspects plugins, then no default composition is returned.
    response = await clients["admin"].get("/api/personal-ai/plugins")
    assert response.status_code == 503
    assert "plugin eligibility is unavailable" in response.json()["detail"]


async def test_inventory_failure_finishes_queued_turn_without_dispatch(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given a queued personal turn and an inventory that becomes unreadable.
    config, clients = org
    url, _ = await ask(clients["investigator"])
    monkeypatch.setattr(composition, "switch_choices", unavailable)
    # When the worker claims it, then failure is recorded instead of abandoning its lease.
    await run_worker(config, once=True)
    result = await turn(clients["investigator"], url)
    assert result["status"] == "failed"
    assert "plugin eligibility is unavailable" in result["error"]
    assert connection.calls == 0
