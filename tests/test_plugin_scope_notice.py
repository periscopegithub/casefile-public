import httpx
import pytest
from test_organisation_ai import org as org
from test_personal_workflow import connection as connection
from test_plugin_switch_runtime import BASE, persisted_switch

from harbor.config import Settings

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("overrides", [{"tool-case-timeline": False}, {}])
async def test_dormant_nonempty_switch_scope_is_reported_without_reapplying(
    org: tuple[Settings, dict[str, httpx.AsyncClient]], overrides: dict[str, bool]
) -> None:
    # Given saved switches for a different release/profile identity.
    config, clients = org
    before = (await clients["admin"].get(BASE)).json()
    await persisted_switch(config, scope="0" * 64, overrides=overrides)
    # When the administrator opens the current plugin list.
    after = (await clients["admin"].get(BASE)).json()
    # Then dormant choices are disclosed but never applied or rewritten.
    assert after["controls"]["saved_switches_out_of_scope"] is bool(overrides)
    assert after["prompt_version"] == before["prompt_version"]
    assert after["tools"] == before["tools"]
    assert after["controls"]["choices"] == before["controls"]["choices"]
    assert (await clients["admin"].get("/api/personal-ai/admin/events")).json() == []
