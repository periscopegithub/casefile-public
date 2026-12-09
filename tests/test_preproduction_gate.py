from pathlib import Path
from secrets import token_urlsafe

import pytest
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError
from starlette.requests import Request

from harbor.auth import Identity
from harbor.config import Settings
from harbor.personal_gate import require_ai_admin, require_ai_member

ADMIN = "11111111-1111-4111-8111-111111111111"
MEMBER = "22222222-2222-4222-8222-222222222222"
SECRET = token_urlsafe(32)


def preproduction(tmp_path: Path, **changes: str) -> Settings:
    values = {
        "auth_mode": "supabase",
        "data_dir": tmp_path / "preproduction",
        "database_url": "postgresql+asyncpg://test:test@127.0.0.1/casefile_preproduction_test",
        "supabase_url": "https://auth.example.test",
        "supabase_publishable_key": "public-test-key",
        "preproduction_user_ids": (ADMIN, MEMBER),
        "preproduction_admin_ids": (ADMIN,),
        "preproduction_origin": "https://casefile.example.test",
        "preproduction_origin_secret": SecretStr(SECRET),
        "preproduction_console_origin": "http://127.0.0.1:61801",
        "preproduction_release_id": "a" * 64,
        "deployment_profile": "preproduction",
        **changes,
    }
    return Settings(_env_file=None, **values)


def request(origin: str, secret: str = SECRET) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/personal-ai/model",
            "scheme": "http",
            "server": ("127.0.0.1", 61800),
            "client": ("127.0.0.1", 32100),
            "query_string": b"",
            "headers": [
                (b"host", b"127.0.0.1:61800"),
                (b"origin", origin.encode()),
                (b"x-origin-secret", secret.encode()),
            ],
        }
    )


def test_remote_admin_uses_explicit_subjects(tmp_path: Path) -> None:
    settings = preproduction(tmp_path)
    require_ai_admin(settings, Identity(id=ADMIN))
    require_ai_member(settings, Identity(id=MEMBER))
    with pytest.raises(HTTPException):
        require_ai_admin(settings, Identity(id=MEMBER))
    with pytest.raises(HTTPException):
        require_ai_member(settings, Identity(id="local-developer"))


@pytest.mark.parametrize(
    "changes",
    [
        {"auth_mode": "development"},
        {"preproduction_origin": "http://casefile.example.test"},
        {"preproduction_origin": 'https://casefile.example.test"; bad'},
        {"preproduction_console_origin": "http://127.0.0.1:0"},
        {"preproduction_release_id": ""},
        {"preproduction_console_origin": "http://127.0.0.1:8010"},
        {"database_url": "postgresql+asyncpg://test:test@127.0.0.1/casefile_live_20261005"},
    ],
)
def test_remote_configuration_fails_closed(tmp_path: Path, changes: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        preproduction(tmp_path, **changes)


def test_remote_transport_requires_origin_and_proxy_secret(tmp_path: Path) -> None:
    from harbor.personal_gate import require_ai_transport

    settings = preproduction(tmp_path)
    require_ai_transport(request(settings.preproduction_origin), settings)
    for bad in (
        request("https://evil.example.test"),
        request(settings.preproduction_origin, "bad"),
    ):
        with pytest.raises(HTTPException):
            require_ai_transport(bad, settings)


def test_local_admin_boundary_is_unchanged() -> None:
    settings = Settings(_env_file=None, auth_mode="supabase")
    with pytest.raises(HTTPException):
        require_ai_admin(settings, Identity(id="local-developer"))
