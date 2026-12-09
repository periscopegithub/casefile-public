from enum import StrEnum
from typing import Final, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_serializer

from harbor.personal_auth_response import PersonalUsage
from harbor.personal_reasoning import (
    DEFAULT_MODEL,
    REGISTRY_VERSION,
    Effort,
    ReasoningConfiguration,
)

ISSUER: Final = "https://auth.openai.com"
RESOURCE: Final = "https://api.openai.com/v1"
AUTHORIZE_URL: Final = ISSUER + "/api/accounts/authorize"
TOKEN_URL: Final = ISSUER + "/api/accounts/oauth/token"
JWKS_URL: Final = ISSUER + "/.well-known/jwks.json"
DISCOVERY_URL: Final = ISSUER + "/.well-known/openid-configuration"
CALLBACK_PATH: Final = "/api/personal-ai/callback"
SCOPES: Final = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED_SCOPES: Final = frozenset(SCOPES.split())


class ErrorCode(StrEnum):
    INVALID_CALLBACK = "invalid_callback"
    INVALID_IDENTITY = "invalid_identity"
    MISSING_SCOPE = "missing_scope"
    REAUTH_REQUIRED = "reauth_required"
    NOT_CONNECTED = "not_connected"
    MODEL_UNAVAILABLE = "model_unavailable"
    STORAGE_UNAVAILABLE = "storage_unavailable"
    BUSY = "busy"
    REQUEST_FAILED = "request_failed"
    USAGE_LIMIT_EXCEEDED = "subscription_sharing_usage_limit_exceeded"
    USAGE_UNAVAILABLE = "subscription_sharing_usage_unavailable"
    RATE_LIMITED = "rate_limited"
    INVALID_RESPONSE = "invalid_response"
    INVALID_INPUT = "invalid_input"
    STREAM_INTERRUPTED = "stream_interrupted"
    RESPONSE_FAILED = "response_failed"
    RESPONSE_INCOMPLETE = "response_incomplete"
    RESPONSE_TOO_LARGE = "response_too_large"
    TOOL_NOT_ALLOWED = "tool_not_allowed"
    SESSION_CHANGED = "session_changed"
    RECONNECT_REQUIRED = "reconnect_required"


class PersonalAuthError(RuntimeError):
    def __init__(self, code: ErrorCode):
        self.code = code
        super().__init__(code.value)


class PersonalModel(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    slug: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    visibility: str


class PersonalStatus(BaseModel):
    model_config = ConfigDict(frozen=True)
    connected: bool = False
    ready: bool = False
    model: str | None = None
    generation: str
    tested_model: str | None = None
    effort: Effort = "model_default"
    supported_efforts: tuple[Effort, ...] = ("model_default",)
    tested_effort: Effort | None = None
    time_budget_seconds: Literal[120, 300] = 120
    capability_registry_version: str = REGISTRY_VERSION
    subject: str | None = None
    email: str | None = None
    client_id: str | None = None
    host_id: str
    expires_at: float | None = None
    remote_revoked: bool | None = None
    last_test_usage: PersonalUsage | None = None
    paused_reason: str | None = None
    paused_at: float | None = None


class Identity(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    sub: str = Field(min_length=1)
    iss: Literal["https://auth.openai.com"]
    aud: str | list[str]
    exp: int
    iat: int
    nonce: str | None = None
    azp: str | None = None
    email: str | None = None


class Registration(BaseModel):
    model_config = ConfigDict(frozen=True)
    client_id: str
    subject: str
    email: str | None = None


class Tokens(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    access_token: SecretStr = Field(min_length=1)
    refresh_token: SecretStr = Field(min_length=1)
    id_token: SecretStr | None = None
    token_type: str
    expires_in: int = Field(gt=0, le=86400)
    scope: str | None = None


class Credentials(BaseModel):
    model_config = ConfigDict(frozen=True)
    access_token: SecretStr
    refresh_token: SecretStr
    id_token: SecretStr
    expires_at: float
    scopes: tuple[str, ...]

    @field_serializer("access_token", "refresh_token", "id_token", when_used="json")
    def serialize_secret(self, value: SecretStr) -> str:
        return value.get_secret_value()


class Pending(BaseModel):
    model_config = ConfigDict(frozen=True)
    state: SecretStr
    nonce: SecretStr
    verifier: SecretStr
    redirect_uri: str
    client_id: str
    expires_at: float

    @field_serializer("state", "nonce", "verifier", when_used="json")
    def serialize_secret(self, value: SecretStr) -> str:
        return value.get_secret_value()


class SavedState(BaseModel):
    model_config = ConfigDict(frozen=True)
    registration: Registration | None = None
    credentials: Credentials | None = None
    pending: Pending | None = None
    selected_model: str | None = DEFAULT_MODEL
    tested_model: str | None = None
    effort_preferences: dict[str, dict[str, Effort]] = Field(default_factory=dict)
    tested_reasoning: ReasoningConfiguration | None = None
    tested_subject: str | None = None
    readiness_operation: str | None = None
    generation: str = Field(default_factory=lambda: str(uuid4()))
    remote_revoked: bool | None = None
    last_test_usage: PersonalUsage | None = None
    paused_reason: str | None = None
    paused_at: float | None = None
