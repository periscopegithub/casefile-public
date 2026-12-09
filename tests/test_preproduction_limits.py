from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from test_preproduction_gate import preproduction, request

from harbor.preproduction_limits import SubjectRateLimit
from harbor.preproduction_middleware import PreproductionMiddleware


def test_subject_limit_is_separate_and_resets() -> None:
    now = [0.0]
    limit = SubjectRateLimit(lambda: now[0])
    for _ in range(180):
        limit.check("https://preproduction.test", "first")
    with pytest.raises(HTTPException) as error:
        limit.check("https://preproduction.test", "first")
    assert error.value.status_code == 429
    limit.check("https://preproduction.test", "second")
    now[0] = 60.0
    limit.check("https://preproduction.test", "first")


def test_subject_limit_memory_is_bounded() -> None:
    limit = SubjectRateLimit()
    for index in range(1025):
        limit.check("https://preproduction.test", str(index))
    assert len(limit.windows) == 1024


def test_rotating_invalid_tokens_cannot_bypass_global_limit(tmp_path: Path) -> None:
    settings = preproduction(tmp_path)
    limiter = PreproductionMiddleware(FastAPI(), settings)
    for index in range(600):
        incoming = request(settings.preproduction_origin)
        incoming.scope["headers"].append((b"authorization", f"Bearer invalid-{index}".encode()))
        limiter.limit(incoming)
    with pytest.raises(HTTPException) as error:
        limiter.limit(request(settings.preproduction_origin))
    assert error.value.status_code == 429
