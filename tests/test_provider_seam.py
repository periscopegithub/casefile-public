from pathlib import Path

import pytest
from pydantic import SecretStr
from test_objects import seed
from test_organisation_ai import INVESTIGATOR, ask, grant, organisation, people, turn
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection

from harbor.assistant.seams import MODES, PERSONAL_CONNECTION
from harbor.config import Settings
from harbor.model_connection import ModelTransport
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import ErrorCode, PersonalModel, PersonalStatus
from harbor.personal_reasoning import Effort
from harbor.plugins import Config, Plugin, PluginContext
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
INNER: list[TestConnection] = []


class SeamProvider:
    provider_label = "Seam test provider"

    def __init__(self, inner: TestConnection) -> None:
        self.inner = inner

    @property
    def transport(self) -> ModelTransport:
        return self.inner.transport

    async def status(self) -> PersonalStatus:
        return await self.inner.status()

    async def access_token(self, expected_generation: str | None = None) -> SecretStr:
        return await self.inner.access_token(expected_generation)

    async def invalidate(self, expected_generation: str, reason: ErrorCode) -> PersonalStatus:
        return await self.inner.invalidate(expected_generation, reason)

    async def begin(self, redirect_uri: str) -> str:
        raise NotImplementedError

    async def complete(self, code: str, state: str, client_id: str | None = None) -> PersonalStatus:
        raise NotImplementedError

    async def models(self) -> list[PersonalModel]:
        raise NotImplementedError

    async def select_model(self, slug: str) -> PersonalStatus:
        raise NotImplementedError

    async def select_effort(
        self, model: str, effort: Effort, expected_generation: str
    ) -> PersonalStatus:
        raise NotImplementedError

    async def test(self) -> PersonalStatus:
        return await self.inner.status()

    async def disconnect(self) -> PersonalStatus:
        return await self.inner.disconnect()


def provide(settings: Settings) -> SeamProvider:
    return SeamProvider(INNER[0])


def apply_seam(ctx: PluginContext, config: Config) -> None:
    ctx.get(MODES).add("personal", "Organisation AI through a seam test provider.")
    ctx.provide(PERSONAL_CONNECTION, provide)


SEAM = Plugin(
    name="qa/seam-provider",
    role="model",
    description="A provider that is not the ChatGPT connection.",
    apply=apply_seam,
    provides=(PERSONAL_CONNECTION.name,),
    requires=(MODES.name,),
)


async def test_a_provider_that_is_not_chatgpt_answers_through_the_seam(
    settings: Settings, connection: TestConnection, tmp_path: Path
) -> None:
    assert not issubclass(SeamProvider, PersonalConnection)
    INNER[:] = [connection]
    overlay = tmp_path / "seam.yml"
    overlay.write_text(
        "replace:\n  - id: model-personal-chatgpt\n    disabled: true\n"
        "insert:\n  - id: seam-provider\n    plugin: test_provider_seam:SEAM\n",
        encoding="utf-8",
    )
    config = organisation(settings, assistant_profile_overlay=overlay)
    async with people(config) as clients:
        await seed(clients["reviewer"], config)
        await grant(config, INVESTIGATOR, "investigator")
        url, run_id = await ask(clients["investigator"])
        await run_worker(config, once=True)
        assert (await turn(clients["investigator"], url))["status"] == "completed"
        trace = (await clients["investigator"].get(url + f"/turns/{run_id}/trace")).json()
        assert trace["provider"] == "qa/seam-provider"
        status = (await clients["investigator"].get("/api/personal-ai/status")).json()
        assert status["provider"] == "Seam test provider"
        assert (status["allowance_used"], connection.calls) == (2, 2)
