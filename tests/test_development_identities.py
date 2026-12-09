import json

import httpx
import org_fixture
import pytest
from pydantic import SecretStr, ValidationError

from harbor.config import Settings
from harbor.main import create_app

pytestmark = pytest.mark.anyio
DEVELOPMENT = "test-development-token-never-use-in-production"
INVESTIGATOR = "investigator-token-for-local-identity-tests"
ADMIN = "administrator-token-for-local-identity-tests"


def configured(**extra: object) -> Settings:
    return Settings.model_validate(
        {"auth_mode": "development", "development_token": DEVELOPMENT, **extra}
    )


def test_identity_list_and_administrators_load_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "HARBOR_DEVELOPMENT_USERS",
        json.dumps({"investigator-one": INVESTIGATOR, "ai-admin": ADMIN}),
    )
    monkeypatch.setenv("HARBOR_AI_ADMIN_IDS", "ai-admin, local-developer")
    settings = Settings(auth_mode="development", development_token=SecretStr(DEVELOPMENT))
    assert settings.development_users["investigator-one"].get_secret_value() == INVESTIGATOR
    assert settings.ai_administrators == ("ai-admin", "local-developer")


def test_empty_identity_settings_load_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARBOR_DEVELOPMENT_USERS", "")
    monkeypatch.setenv("HARBOR_AI_ADMIN_IDS", "")
    settings = Settings(auth_mode="development", development_token=SecretStr(DEVELOPMENT))
    assert settings.development_users == {}
    assert settings.ai_administrators == ("local-developer",)


def test_raw_strings_from_a_launcher_are_accepted() -> None:
    settings = configured(
        development_users=json.dumps({"ai-admin": ADMIN}), ai_admin_ids='["ai-admin"]'
    )
    assert set(settings.development_users) == {"ai-admin"}
    assert settings.ai_administrators == ("ai-admin",)


def test_administrators_default_to_the_connection_owner() -> None:
    assert configured().ai_administrators == ("local-developer",)
    assert configured(personal_owner_id="someone-else").ai_administrators == ("someone-else",)


@pytest.mark.parametrize(
    "extra",
    [
        {"development_users": {"Bad Id": INVESTIGATOR}},
        {"development_users": {"local-developer": INVESTIGATOR}},
        {"development_users": {"short-token": "too-short"}},
        {"development_users": {"one-identity": INVESTIGATOR, "two-identity": INVESTIGATOR}},
        {"development_users": {"same-as-development": DEVELOPMENT}},
        {"development_users": {f"identity-{n:02d}": f"{INVESTIGATOR}-{n:02d}" for n in range(21)}},
        {"ai_admin_ids": "Not An Id"},
        {"development_users": {"unicode-token": "\u00fc" * 40}},
        {"development_users": {"spaced-token": "a token with spaces that is long enough to pass"}},
        {"development_users": {"provider": INVESTIGATOR}},
        {"development_users": {"ai-administrator": INVESTIGATOR}},
        {"ai_admin_ids": "operator"},
        {"ai_admin_ids": '[{"id": "ai-admin"}]'},
    ],
)
def test_malformed_identity_settings_are_refused(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        configured(**extra)


LEAKY = "kX7qZ9mW2vT8rB4nH6yL3pD5sF1gJ0cQ8uEw"


@pytest.mark.parametrize(
    "users",
    [
        '{"investigator-one": "' + LEAKY + '",}',
        json.dumps({"investigator-one": LEAKY[:31]}),
        json.dumps({"one-identity": LEAKY, "two-identity": LEAKY}),
        json.dumps({"provider": LEAKY}),
    ],
)
def test_refused_identity_lists_never_echo_a_token(
    users: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValidationError) as launcher:
        configured(development_users=users)
    monkeypatch.setenv("HARBOR_DEVELOPMENT_USERS", users)
    with pytest.raises(ValidationError) as environment:
        Settings(auth_mode="development", development_token=SecretStr(DEVELOPMENT))
    windows = {LEAKY[start : start + 8] for start in range(len(LEAKY) - 7)}
    for caught in (launcher, environment):
        text = str(caught.value)
        for fragment in (*windows, DEVELOPMENT[:12], DEVELOPMENT[-12:]):
            assert fragment not in text


async def session_for(settings: Settings, token: str, **headers: str) -> httpx.Response:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url=headers.pop("base_url", "http://127.0.0.1:8010"),
        ) as client,
    ):
        return await client.get(
            "/api/session", headers={"Authorization": f"Bearer {token}", **headers}
        )


async def test_each_listed_token_signs_in_as_its_own_identity(settings: Settings) -> None:
    await org_fixture.member(settings, "investigator-one", "investigator")
    await org_fixture.member(settings, "ai-admin", "investigator")
    config = settings.model_copy(
        update={
            "development_users": {
                "investigator-one": SecretStr(INVESTIGATOR),
                "ai-admin": SecretStr(ADMIN),
            },
            "ai_admin_ids": "ai-admin",
        }
    )
    developer = await session_for(config, config.development_token.get_secret_value())
    investigator = await session_for(config, INVESTIGATOR)
    admin = await session_for(config, ADMIN)
    assert (developer.json()["user"]["staff_id"], developer.json()["ai_admin"]) == (
        "local-developer",
        False,
    )
    assert (investigator.json()["user"]["staff_id"], investigator.json()["ai_admin"]) == (
        "investigator-one",
        False,
    )
    assert (admin.json()["user"]["staff_id"], admin.json()["ai_admin"]) == ("ai-admin", True)
    assert (
        await session_for(config, "unknown-token-that-is-long-enough-to-pass")
    ).status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"x-forwarded-for": "127.0.0.1"},
        {"cf-ray": "8f0000000000"},
        {"base_url": "http://casefile.example"},
    ],
)
async def test_listed_identities_stay_local_only(
    settings: Settings, headers: dict[str, str]
) -> None:
    config = settings.model_copy(
        update={"development_users": {"investigator-one": SecretStr(INVESTIGATOR)}}
    )
    assert (await session_for(config, INVESTIGATOR, **headers)).status_code in {400, 403}


async def test_an_empty_list_keeps_a_single_identity(settings: Settings) -> None:
    config = settings.model_copy(update={"development_users": {}})
    assert config.development_users == {}
    assert (await session_for(config, INVESTIGATOR)).status_code == 401
    response = await session_for(config, config.development_token.get_secret_value())
    assert response.json()["user"]["staff_id"] == "local-developer"


async def test_a_non_ascii_bearer_token_is_refused_without_a_server_error(
    settings: Settings,
) -> None:
    config = settings.model_copy(
        update={"development_users": {"investigator-one": SecretStr(INVESTIGATOR)}}
    )
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8010",
        ) as client,
    ):
        response = await client.get(
            "/api/session", headers={"Authorization": b"Bearer \xfc" + b"x" * 40}
        )
    assert response.status_code == 401
