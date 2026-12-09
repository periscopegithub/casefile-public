from pathlib import Path

import httpx
import manual_ontograph_qa_server
import pytest
from pydantic import ValidationError

from harbor.config import Settings
from harbor.main import create_app

pytestmark = pytest.mark.anyio
QA_REFUSAL = "QA mode needs development sign-in on a local deployment"


async def test_config_reports_qa_false_by_default(client: httpx.AsyncClient) -> None:
    # Given the default test settings.
    # When the public configuration is read.
    response = await client.get("/api/config")
    # Then it reports that QA mode is off.
    assert response.status_code == 200
    assert response.json()["qa"] is False


async def test_config_reports_qa_when_qa_mode_is_on(settings: Settings) -> None:
    # Given development sign-in on a local deployment with QA mode on.
    app = create_app(settings.model_copy(update={"qa_mode": True}))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # When the public configuration is read.
            response = await client.get("/api/config")
    # Then it reports that QA mode is on.
    assert response.status_code == 200
    assert response.json()["qa"] is True


def test_qa_mode_needs_development_sign_in_on_a_local_deployment() -> None:
    # Given Supabase sign-in, when QA mode is switched on, then the settings are refused.
    with pytest.raises(ValidationError, match=QA_REFUSAL):
        Settings(_env_file=None, auth_mode="supabase", qa_mode=True)  # pyright: ignore[reportCallIssue]  # pydantic-settings init option


def test_the_qa_server_turns_qa_mode_on(tmp_path: Path) -> None:
    # Given the QA server's development tokens, when it builds its settings (no database is made).
    tokens = {
        "local-developer": "qa-token-local-developer-000000000000001",
        "cara": "qa-token-cara-0000000000000000000000000002",
    }
    settings = manual_ontograph_qa_server.qa_settings(
        tmp_path, "ontograph_qa_" + "0" * 32, tokens, None, tmp_path / "patch.yml"
    )
    # Then QA mode is on.
    assert settings.qa_mode is True
