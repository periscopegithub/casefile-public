from typing import Final, Literal, Self, TypeAlias

from pydantic import BaseModel, ConfigDict, model_validator

Effort: TypeAlias = Literal["model_default", "none", "low", "medium", "high", "xhigh", "max"]
REGISTRY_VERSION: Final = "personal-reasoning-20261001-v1"
_BASE: Final[tuple[Effort, ...]] = ("model_default", "low", "medium", "high", "xhigh", "max")
_WITH_NONE: Final[tuple[Effort, ...]] = ("model_default", "none", *_BASE[1:])
_CAPABILITIES: Final = {
    "gpt-6.1-sol": _BASE,
    "gpt-6-astra": _BASE,
    "gpt-6-sol": _WITH_NONE,
    "gpt-6-luna": _WITH_NONE,
    "gpt-5.6": _WITH_NONE,
    "gpt-5.6-sol": _WITH_NONE,
    "gpt-5.6-terra": _WITH_NONE,
    "gpt-5.6-luna": _WITH_NONE,
}
DEFAULT_MODEL: Final = "gpt-5.6-sol"
DEFAULT_EFFORT: Final[Effort] = "high"


def supported_efforts(model: str | None) -> tuple[Effort, ...]:
    return _CAPABILITIES.get(model or "", ("model_default",))


def default_effort(model: str | None) -> Effort:
    return DEFAULT_EFFORT if model == DEFAULT_MODEL else "model_default"


def time_budget(effort: Effort) -> Literal[120, 300]:
    return 300 if effort in {"high", "xhigh", "max"} else 120


class ReasoningConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    effort: Effort
    capability_registry_version: str
    time_budget_seconds: Literal[120, 300]

    @classmethod
    def for_effort(cls, effort: Effort) -> Self:
        return cls(
            effort=effort,
            capability_registry_version=REGISTRY_VERSION,
            time_budget_seconds=time_budget(effort),
        )

    @model_validator(mode="after")
    def consistent_budget(self) -> Self:
        if self.time_budget_seconds != time_budget(self.effort):
            raise ValueError("Thinking effort and time budget do not match")
        if self.capability_registry_version != REGISTRY_VERSION:
            raise ValueError("Unrecognized reasoning capability registry")
        return self
