from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalReference,
    AnalyticalResult,
    AnalyticalToolCall,
    AnalyticalToolResult,
    AnalyticalTrace,
    ModelAnswer,
)
from harbor.analytical_tools import ToolHandler
from harbor.assistant.ui_actions import RecordIds
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import JobRow, SessionFactory
from harbor.dataset_records import IngestionSession
from harbor.inference import Inference
from harbor.model_connection import ModelConnection
from harbor.plugins import PluginContext, ServiceKey
from harbor.schemas import Run, Workspace

if TYPE_CHECKING:
    from harbor.view_context import ResolvedView

Mode = Literal["evidence_search", "live", "personal"]

TOOL_ADMIT: Final = "tool/admit"
TOOL_PREPARE: Final = "tool/prepare"
TOOL_BEFORE: Final = "tool/before"
TOOL_AFTER: Final = "tool/after"
TOOL_OBSERVED: Final = "tool/observed"


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    version: str
    handler: ToolHandler
    pinned_scope: bool = False
    plugin: str = ""


@dataclass(slots=True)
class TurnState:
    context: AnalyticalContext
    tools: "ToolRegistry"
    trace: AnalyticalTrace
    references: dict[str, AnalyticalReference] = field(default_factory=dict)
    handles: dict[str, str] = field(default_factory=dict)
    view: "ResolvedView | None" = None
    member: Identity | None = None
    retrieved: RecordIds = field(default_factory=RecordIds)
    numerals: set[str] = field(default_factory=set)


@dataclass(slots=True)
class ToolExecution:
    call: AnalyticalToolCall
    output: AnalyticalToolResult | None = None
    encoded: str = ""


@dataclass(frozen=True, slots=True)
class ToolObservation:
    call: AnalyticalToolCall
    output: AnalyticalToolResult
    encoded: str
    plugin: str


@dataclass(slots=True)
class TurnInputs:
    session: AsyncSession
    scope: IngestionSession
    workspace: Workspace
    job: JobRow
    run: Run
    trace: AnalyticalTrace
    measures: dict[str, None] = field(default_factory=dict)
    view: "ResolvedView | None" = None
    view_text: str = ""


ContextProvider = Callable[[TurnInputs], Awaitable[JsonValue]]


class AnswerValidator(Protocol):
    def __call__(
        self,
        answer: ModelAnswer,
        retrieved: dict[str, AnalyticalReference],
        context: AnalyticalContext,
        *,
        numerals: frozenset[str] = frozenset(),
    ) -> AnalyticalResult: ...


class NextStepFilter(Protocol):
    def __call__(self, answer: ModelAnswer, turn: TurnState) -> tuple[ModelAnswer, int]: ...


class ReferenceCodec(Protocol):
    def encode(self, output: AnalyticalToolResult, turn: TurnState) -> str: ...

    def decode(self, answer: ModelAnswer, turn: TurnState) -> ModelAnswer: ...


ConnectionFactory = Callable[[Settings], ModelConnection]
InferenceFactory = Callable[[Settings, SessionFactory], Inference]


class ModeRegistry:
    __slots__ = ("_ctx", "_modes")

    def __init__(self, ctx: PluginContext) -> None:
        self._ctx, self._modes = ctx, dict[str, str]()

    def add(self, mode: Mode, description: str) -> None:
        if mode in self._modes:
            raise ValueError(f"Assistant mode '{mode}' is already provided")
        self._ctx.effect(lambda: self._modes.pop(mode, None))
        self._modes[mode] = description

    def has(self, mode: str) -> bool:
        return mode in self._modes

    def names(self) -> tuple[str, ...]:
        return tuple(self._modes)


class ToolRegistry:
    __slots__ = ("_ctx", "_tools")

    def __init__(self, ctx: PluginContext) -> None:
        self._ctx, self._tools = ctx, dict[str, ToolDefinition]()

    def add(self, definition: ToolDefinition) -> None:
        if definition.name in self._tools:
            raise ValueError(f"Analytical tool '{definition.name}' is already registered")
        self._ctx.effect(lambda: self._tools.pop(definition.name, None))
        self._tools[definition.name] = definition

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)


class PromptRegistry:
    __slots__ = ("_ctx", "_sections")

    def __init__(self, ctx: PluginContext) -> None:
        self._ctx, self._sections = ctx, dict[int, tuple[str, str]]()

    def add(self, order: int, text: str) -> None:
        if order in self._sections:
            raise ValueError(f"Prompt section {order} is already contributed")
        owner = self._ctx.current_owner()
        self._ctx.effect(lambda: self._sections.pop(order, None))
        self._sections[order] = (owner, text)

    def sections(self) -> tuple[tuple[int, str, str], ...]:
        return tuple((order, *self._sections[order]) for order in sorted(self._sections))

    def render(self) -> str:
        return "".join(text for _, _, text in self.sections())


class ContextRegistry:
    __slots__ = ("_ctx", "_providers")

    def __init__(self, ctx: PluginContext) -> None:
        self._ctx, self._providers = ctx, dict[int, tuple[str, ContextProvider]]()

    def add(self, order: int, key: str, provider: ContextProvider) -> None:
        if order in self._providers or any(k == key for k, _ in self._providers.values()):
            raise ValueError(f"Context field '{key}' or order {order} is already provided")
        self._ctx.effect(lambda: self._providers.pop(order, None))
        self._providers[order] = (key, provider)

    async def collect(self, inputs: TurnInputs) -> dict[str, JsonValue]:
        # A provider that returns None adds no key, so turns without its context send the same
        # user message as before.
        fields: dict[str, JsonValue] = {}
        for _, (key, provider) in sorted(self._providers.items()):
            value = await provider(inputs)
            if value is not None:
                fields[key] = value
        return fields

    def keys(self) -> tuple[str, ...]:
        return tuple(key for _, (key, _) in sorted(self._providers.items()))


MODES: Final = ServiceKey[ModeRegistry]("modes")
TOOLS: Final = ServiceKey[ToolRegistry]("tools")
PROMPT: Final = ServiceKey[PromptRegistry]("prompt")
CONTEXT: Final = ServiceKey[ContextRegistry]("context")
ANSWER_VALIDATOR: Final = ServiceKey[AnswerValidator]("answer_validator")
REFERENCE_CODEC: Final = ServiceKey[ReferenceCodec]("reference_codec")
PERSONAL_CONNECTION: Final = ServiceKey[ConnectionFactory]("personal_connection")
HOSTED_INFERENCE: Final = ServiceKey[InferenceFactory]("hosted_inference")
NEXT_STEPS: Final = ServiceKey[NextStepFilter]("next_steps")
LOOP: Final = ServiceKey[Callable[..., Any]]("analytical_loop")
RESERVED: Final = frozenset(
    {
        TOOL_ADMIT,
        TOOL_PREPARE,
        TOOL_BEFORE,
        TOOL_AFTER,
        ANSWER_VALIDATOR.name,
        REFERENCE_CODEC.name,
        NEXT_STEPS.name,
        LOOP.name,
    }
)
