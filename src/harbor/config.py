import json
import re
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

from harbor.org_rules import STAFF_ID

TOKEN: Final = re.compile(r"[\x21-\x7e]{32,}")
SYSTEM_ACTORS: Final = frozenset(
    {"ai-administrator", "automatic", "operator", "provider", "system"}
)
QUERY_DATABASE_KEYS: Final = ("database", "dbname")


def connected_database(url: str | URL) -> str:
    """The database a connection opens: SQLAlchemy passes the URL's query after its path."""
    parsed = make_url(url)
    _, options = parsed.get_dialect()().create_connect_args(parsed)
    return str(options.get("database") or options.get("dbname") or "")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HARBOR_",
        env_file=(".env", ".env.development"),
        extra="ignore",
        hide_input_in_errors=True,
    )
    database_url: str = "postgresql+asyncpg://harbor:harbor@127.0.0.1:55432/ontograph"
    database_schema: str = Field(default="public", pattern=r"^[a-z_][a-z0-9_]*$")
    data_dir: Path = Path(".data")
    web_dir: Path = Path("web/dist")
    auth_mode: Literal["supabase", "development"] = "supabase"
    development_token: SecretStr = SecretStr("")
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    ai_provider: Literal["cloudflare", "nvidia"] = "cloudflare"
    cloudflare_account_id: str = ""
    cloudflare_api_token: SecretStr = SecretStr("")
    cloudflare_free_plan_confirmed: bool = False
    cloudflare_model: str = "@cf/meta/llama-3.1-8b-instruct-fp8-fast"
    nvidia_api_key: SecretStr = SecretStr("")
    nvidia_free_plan_confirmed: bool = False
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_model: str = "z-ai/glm-5.3-flash"
    daily_model_calls: Annotated[int, Field(ge=0, le=100)] | Literal["unlimited"] = 20
    personal_ai_enabled: bool = False
    personal_owner_id: str = "local-developer"
    development_users: Annotated[dict[str, SecretStr], NoDecode] = Field(default_factory=dict)
    ai_admin_ids: str = ""
    assistant_profile: str = Field(default="default", pattern=r"^[a-z][a-z0-9-]{0,40}$")
    assistant_profile_patch: Path | None = None
    assistant_profile_overlay: Path | None = None
    assistant_card_release_manifest: Path | None = None
    assistant_allow_installed_cards: bool = False
    assistant_installed_card_directories: tuple[Path, ...] = ()
    job_lease_seconds: int = Field(default=300, ge=30, le=3600)
    job_max_attempts: int = Field(default=3, ge=1, le=5)
    deployment_profile: Literal["local", "preproduction", "preproduction_console"] = "local"
    preproduction_user_ids: tuple[str, ...] = ()
    preproduction_admin_ids: tuple[str, ...] = ()
    preproduction_origin: str = ""
    preproduction_origin_secret: SecretStr = SecretStr("")
    preproduction_console_origin: str = ""
    preproduction_release_id: str = ""
    qa_mode: bool = False

    @field_validator("development_users", mode="before")
    @classmethod
    def decode_development_users(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        try:
            return json.loads(value) if value.strip() else {}
        except json.JSONDecodeError:
            raise ValueError(
                "HARBOR_DEVELOPMENT_USERS must be a JSON object of id to token"
            ) from None

    @model_validator(mode="after")
    def check_identities(self) -> Self:
        tokens = [token.get_secret_value() for token in self.development_users.values()]
        users = list(self.development_users)
        names = [
            *users,
            *(self.listed_administrators if not self.preproduction_enabled else ()),
        ]
        owner = self.personal_owner_id
        # The pattern clause comes first: a JSON list of AI admin ids may hold values that are
        # not strings, and only strings can be casefolded.
        if (
            len(tokens) > 20
            or not all(isinstance(name, str) and STAFF_ID.fullmatch(name) for name in names)
            or any(user.casefold() == "local-developer" for user in users)
            or len({user.casefold() for user in users}) != len(users)
            or not SYSTEM_ACTORS.isdisjoint(name.casefold() for name in names)
            or not all(TOKEN.fullmatch(token) for token in tokens)
            or len(set(tokens)) != len(tokens)
            or self.development_token.get_secret_value() in tokens
            or not STAFF_ID.fullmatch(owner)
            or owner.casefold() in SYSTEM_ACTORS
        ):
            raise ValueError(
                "Development identities need distinct, unreserved staff ids and distinct "
                "printable ASCII tokens of at least 32 characters without spaces"
            )
        return self

    @model_validator(mode="after")
    def check_qa_mode(self) -> Self:
        if self.qa_mode and (self.auth_mode != "development" or self.deployment_profile != "local"):
            raise ValueError("QA mode needs development sign-in on a local deployment")
        return self

    @model_validator(mode="after")
    def check_preproduction(self) -> Self:
        if self.preproduction_enabled:
            from harbor.preproduction_config import validate_preproduction

            validate_preproduction(self)
        return self

    @property
    def preproduction_enabled(self) -> bool:
        return self.deployment_profile != "local"

    @property
    def maintenance_database_url(self) -> str:
        url = make_url(self.database_url).difference_update_query(QUERY_DATABASE_KEYS)
        return url.set(database="postgres").render_as_string(hide_password=False)

    @property
    def listed_administrators(self) -> tuple[str, ...]:
        text = self.ai_admin_ids.strip()
        names = json.loads(text) if text.startswith("[") else text.split(",")
        return tuple(name.strip() if isinstance(name, str) else name for name in names if name)

    @property
    def ai_administrators(self) -> tuple[str, ...]:
        if self.preproduction_enabled:
            return self.preproduction_admin_ids
        return self.listed_administrators or (self.personal_owner_id,)

    @property
    def ai_available(self) -> bool:
        match self.ai_provider:
            case "cloudflare":
                return bool(
                    self.cloudflare_free_plan_confirmed
                    and self.cloudflare_account_id
                    and self.cloudflare_api_token.get_secret_value()
                )
            case "nvidia":
                return bool(
                    self.nvidia_free_plan_confirmed
                    and self.nvidia_base_url
                    and self.nvidia_model
                    and self.nvidia_api_key.get_secret_value()
                )

    @property
    def active_model(self) -> str:
        match self.ai_provider:
            case "cloudflare":
                return self.cloudflare_model
            case "nvidia":
                return self.nvidia_model
