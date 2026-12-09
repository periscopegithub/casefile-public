import json
import re

import httpx
import pytest
from pydantic import SecretStr
from test_objects import scenario_evidence

from harbor.chat_context import CONTEXT_INSTRUCTIONS
from harbor.config import Settings
from harbor.database import Database
from harbor.inference import Inference, InferenceUnavailable, RetrievalPlan
from harbor.investigation import verify_citations
from harbor.schemas import Citation, Finding, Investigation

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "evidence_id,quote", [("secret-case", "secret"), ("E001", "invented quote"), ("E001", " ")]
)
def test_fabricated_sources_are_rejected(evidence_id: str, quote: str) -> None:
    result = Investigation(
        summary="Finding",
        findings=[
            Finding(
                statement="Assertion",
                kind="source_assertion",
                citations=[Citation(evidence_id=evidence_id, quote=quote, locator="lines 1-4")],
            )
        ],
        alternatives=[],
        gaps=[],
        next_steps=[],
    )
    with pytest.raises(InferenceUnavailable):
        verify_citations(result, scenario_evidence())


def test_nvidia_ai_requires_explicit_free_plan_confirmation() -> None:
    # Given: an NVIDIA credential without a confirmed no-cost allowance.
    settings = Settings(
        ai_provider="nvidia",
        nvidia_api_key=SecretStr("test-nvidia-key"),
    )

    # When: Harbor checks whether live inference may be used.
    available = settings.ai_available

    # Then: the credential alone does not authorize a provider call.
    assert not available


async def test_nvidia_provider_uses_openai_compatible_contract(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: a confirmed NVIDIA free allowance and a fake provider response.
    config = settings.model_copy(
        update={
            "ai_provider": "nvidia",
            "nvidia_api_key": SecretStr("test-nvidia-key"),
            "nvidia_free_plan_confirmed": True,
            "nvidia_model": "z-ai/glm-5.3-flash",
        }
    )
    requests: list[
        tuple[
            str,
            dict[str, str],
            dict[str, str | int | float | bool | list[dict[str, str]]],
        ]
    ] = []

    class FakeClient:
        def __init__(self, **_kwargs: str | bool | httpx.Timeout | httpx.Limits) -> None:
            pass

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *_args: str | None) -> None:
            return None

        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str],
            json: dict[str, str | int | float | bool | list[dict[str, str]]],
        ) -> httpx.Response:
            requests.append((url, headers, json))
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "choices": [
                        {
                            "message": {
                                "content": RetrievalPlan(queries=["shipment"]).model_dump_json()
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr("harbor.inference.httpx.AsyncClient", FakeClient)
    database = Database(settings)
    try:
        # When: Harbor requests one structured model result.
        result = await Inference(config, database.sessions).generate("question", RetrievalPlan)
    finally:
        await database.close()

    # Then: the NVIDIA endpoint receives the OpenAI-compatible request shape.
    assert result == RetrievalPlan(queries=["shipment"])
    assert len(requests) == 1
    url, headers, payload = requests[0]
    assert url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer test-nvidia-key"
    assert payload["model"] == "z-ai/glm-5.3-flash"


async def test_no_live_mode_instruction_speaks_of_cases(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a confirmed NVIDIA allowance whose fake endpoint records each system message.
    config = settings.model_copy(
        update={
            "ai_provider": "nvidia",
            "nvidia_api_key": SecretStr("test-nvidia-key"),
            "nvidia_free_plan_confirmed": True,
        }
    )
    systems: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        systems.append(json.loads(request.content)["messages"][0]["content"])
        content = RetrievalPlan(queries=["shipment"]).model_dump_json()
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "harbor.inference.httpx.AsyncClient",
        lambda **_kwargs: real_client(transport=httpx.MockTransport(reply)),
    )
    database = Database(settings)
    try:
        # When Harbor requests one structured result in live mode.
        await Inference(config, database.sessions).generate("question", RetrievalPlan)
    finally:
        await database.close()

    # Then neither the system message nor the conversation-context rules speak of cases.
    word = re.compile(r"\bcases?\b", re.IGNORECASE)
    assert len(systems) == 1
    assert word.findall(systems[0]) == []
    assert word.findall(CONTEXT_INSTRUCTIONS) == []
