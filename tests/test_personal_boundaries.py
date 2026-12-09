import pytest
from fastapi import HTTPException
from starlette.requests import Request

from harbor.analytical_contracts import AnalyticalClaim, EvidenceReference, ModelAnswer
from harbor.analytical_validation import validate_answer
from harbor.auth import Identity
from harbor.cli import demo_settings
from harbor.config import Settings
from harbor.inference import InferenceUnavailable
from harbor.personal_gate import (
    require_ai_admin,
    require_ai_member,
    require_loopback,
    require_personal_enabled,
)


def request(
    *,
    host: str = "127.0.0.1",
    peer: str = "127.0.0.1",
    origin: str = "http://127.0.0.1:8010",
    forwarded: bool = False,
) -> Request:
    headers = [(b"host", f"{host}:8010".encode()), (b"origin", origin.encode())]
    if forwarded:
        headers.append((b"x-forwarded-for", b"127.0.0.1"))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "path": "/api/personal-ai/test",
            "query_string": b"",
            "headers": headers,
            "client": (peer, 12345),
            "server": ("127.0.0.1", 8010),
        }
    )


@pytest.mark.parametrize(
    "change",
    [
        {"host": "attacker.example"},
        {"peer": "192.168.1.20"},
        {"origin": "https://attacker.example"},
        {"origin": "null"},
        {"forwarded": True},
        {"origin": "http://127.0.0.1:9000"},
    ],
)
def test_remote_or_cross_origin_personal_access_denied(change: dict[str, str | bool]) -> None:
    with pytest.raises(HTTPException) as error:
        require_loopback(request(**change))
    assert error.value.status_code == 403


def test_same_origin_local_identities_and_explicit_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    require_loopback(request())
    settings = Settings(auth_mode="development")
    require_ai_admin(settings, Identity(id="local-developer"))
    require_ai_member(settings, Identity(id="local-developer"))
    for gate in (require_ai_admin, require_ai_member):
        with pytest.raises(HTTPException):
            gate(settings, Identity(id="another-reviewer"))
    with pytest.raises(HTTPException):
        require_personal_enabled(settings)
    monkeypatch.setenv("HARBOR_PERSONAL_AI_ENABLED", "true")
    monkeypatch.setenv("HARBOR_AUTH_MODE", "development")
    monkeypatch.setenv("HARBOR_NVIDIA_FREE_PLAN_CONFIRMED", "true")
    assert not demo_settings().personal_ai_enabled
    personal = demo_settings(personal_ai=True)
    assert personal.personal_ai_enabled and not personal.ai_available


def answer(text: str, reference_id: str = "ref-known") -> ModelAnswer:
    return ModelAnswer(
        interpretation="Inspect the original assertion.",
        claims=(AnalyticalClaim(interpretation=text, reference_ids=(reference_id,)),),
        limitations=("Source assertions are not verified facts.",),
        abstained=False,
    )


REFERENCE = EvidenceReference(
    id="ref-known",
    evidence_id="E001",
    quote="Total: 12000",
    locator="line 1",
)


@pytest.mark.parametrize(
    "text",
    [
        "Total is 12001",
        "There are 2 accounts",
        "Total is １２０００",
        "Total [[ref-unknown]]",
    ],
)
def test_generated_numbers_or_unknown_markers_block_completion(text: str) -> None:
    with pytest.raises(InferenceUnavailable):
        validate_answer(answer(text), {REFERENCE.id: REFERENCE})


def test_result_values_and_quotes_are_copied_only_from_retrieved_references() -> None:
    result = validate_answer(answer("The source reports [[ref-known]]."), {REFERENCE.id: REFERENCE})
    assert result.references == (REFERENCE,)
    with pytest.raises(InferenceUnavailable):
        validate_answer(answer("Unsupported statement", "invented"), {REFERENCE.id: REFERENCE})
    abstention = ModelAnswer(
        interpretation="Insufficient evidence.",
        claims=(),
        limitations=("No supporting records were retrieved.",),
        abstained=True,
    )
    assert validate_answer(abstention, {}).abstained
    with pytest.raises(InferenceUnavailable):
        validate_answer(abstention.model_copy(update={"abstained": False}), {})
