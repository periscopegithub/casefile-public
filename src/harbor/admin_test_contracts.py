from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, Field

from harbor.config import Settings
from harbor.personal_reasoning import ReasoningConfiguration
from harbor.schemas import Contract


def environment_profile(settings: Settings) -> Literal["local", "preproduction"]:
    return "preproduction" if settings.preproduction_enabled else "local"


class StartAdminTest(Contract):
    expected_generation: str = Field(min_length=1, max_length=100)
    idempotency_key: str = Field(min_length=1, max_length=100, pattern=r"^\S+$")


class AdminTestStatus(Contract):
    id: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    error: str | None = None


class AdminTestPayload(Contract):
    expected_generation: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    reasoning: ReasoningConfiguration
    assistant_fingerprint: str
    assistant_profile: str
    deployment_profile: Literal["local", "preproduction"]
    deadline: AwareDatetime | None = None
    usage_reserved: bool = False
    dispatched_at: datetime | None = None
    # The id the AI gates compare when it is not the job's user_id (pre-production: the
    # Supabase subject, while user_id is the staff id).
    signed_id: str | None = Field(
        default=None, min_length=1, max_length=100, exclude_if=lambda value: value is None
    )
