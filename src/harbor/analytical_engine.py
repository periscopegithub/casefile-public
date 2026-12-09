import json
from hashlib import sha256
from typing import TYPE_CHECKING, Final

from pydantic import JsonValue

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalResult,
    AnalyticalToolCall,
    AnalyticalToolTrace,
    AnalyticalTrace,
    AnalyticalUsage,
    EvidenceReference,
    ModelAnswer,
)
from harbor.analytical_state import authorized_workspace, record_retrieval, save_progress
from harbor.analytical_tools import execute_tool
from harbor.analytical_validation import numeral_tokens, tool_parameters
from harbor.assistant.composition import effective_assistant
from harbor.assistant.policies import MAX_TOOL_CALLS, REFERENCE_ID
from harbor.assistant.seams import (
    ANSWER_VALIDATOR,
    CONTEXT,
    NEXT_STEPS,
    PERSONAL_CONNECTION,
    REFERENCE_CODEC,
    TOOL_ADMIT,
    TOOL_AFTER,
    TOOL_BEFORE,
    TOOL_OBSERVED,
    TOOL_PREPARE,
    TOOLS,
    ToolExecution,
    ToolObservation,
    TurnInputs,
    TurnState,
)
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.dataset_records import IngestionSession
from harbor.inference import InferenceUnavailable
from harbor.model_allowance import reserve_model_call
from harbor.model_connection import ModelConnection
from harbor.personal_auth_response import PersonalTool, ResponseOutput
from harbor.personal_reasoning import REGISTRY_VERSION, supported_efforts
from harbor.schemas import Run
from harbor.source_policy import visibility_for
from harbor.view_context import member_for

if TYPE_CHECKING:
    from harbor.assistant.runtime import Assistant

MAX_CONTEXT_BYTES: Final = 64_000
MAX_DISPATCHES: Final = 4
MODEL_FUNCTION: Final = "read_graph"


def read_graph_tool(
    context: AnalyticalContext, measures: tuple[str, ...], names: tuple[str, ...]
) -> PersonalTool:
    return PersonalTool(
        name=MODEL_FUNCTION,
        description="Read authorized Ontograph data.",
        parameters=tool_parameters(context, measures, names),
        strict=False,
    )


class AnalyticalEngine:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        job: JobRow,
        trace: AnalyticalTrace,
        connection: ModelConnection,
        assistant: "Assistant | None" = None,
    ):
        from harbor.assistant.runtime import assistant_for

        self.database, self.settings, self.job = database, settings, job
        self.connection = connection
        self.assistant = assistant or assistant_for(settings)
        self.ctx = self.assistant.ctx
        provider = self.assistant.plugin_for(PERSONAL_CONNECTION.name)
        self.turn = TurnState(
            context=trace.context,
            tools=self.ctx.get(TOOLS),
            trace=trace.model_copy(update={"provider": provider}),
        )
        self.call_ids: set[str] = set()

    @property
    def trace(self) -> AnalyticalTrace:
        return self.turn.trace

    @trace.setter
    def trace(self, value: AnalyticalTrace) -> None:
        self.turn.trace = value

    async def check_connection(self) -> None:
        async with self.database.sessions() as session:
            await authorized_workspace(session, self.settings, self.job)
            current = await effective_assistant(session, self.settings)
        if current.fingerprint != self.assistant.fingerprint:
            raise InferenceUnavailable(
                "The assistant profile changed after this question was queued; ask it again"
            )
        status = await self.connection.status()
        if (
            not status.ready
            or status.generation != self.trace.connection_generation
            or status.model != self.trace.model
            or self.trace.reasoning is None
            or status.effort != self.trace.reasoning.effort
            or self.trace.reasoning.capability_registry_version != REGISTRY_VERSION
            or self.trace.reasoning.effort not in supported_efforts(self.trace.model)
        ):
            raise InferenceUnavailable(
                "Organisation AI connection or model changed; no automatic retry"
            )

    async def tool(self, item: ResponseOutput) -> str:
        if item.name != MODEL_FUNCTION or not item.call_id or item.call_id in self.call_ids:
            raise InferenceUnavailable("Unknown or duplicate analytical tool call")
        await self.ctx.serial(TOOL_ADMIT, self.turn)
        execution = ToolExecution(AnalyticalToolCall.model_validate_json(item.arguments or ""))
        await self.ctx.serial(TOOL_PREPARE, execution, self.turn)
        call = execution.call
        self.call_ids.add(item.call_id)
        await self.check_connection()
        definition = self.ctx.get(TOOLS).get(call.tool)
        step = AnalyticalToolTrace(
            sequence=len(self.trace.tools) + 1,
            call=call,
            output_sha256="",
            reference_ids=(),
            outcome="started",
            tool_version=definition.version if definition else "not-registered",
            plugin=definition.plugin if definition else None,
        )
        self.trace = self.trace.model_copy(update={"tools": (*self.trace.tools, step)})
        await save_progress(self.database, self.job, self.trace)
        try:
            if definition is None:
                raise InferenceUnavailable(f"Unknown or disabled analytical tool: {call.tool}")
            await self.ctx.serial(TOOL_BEFORE, execution, self.turn)
        except InferenceUnavailable as exc:
            failed = step.model_copy(update={"outcome": "failed", "refusal": str(exc)[:200]})
            self.trace = self.trace.model_copy(update={"tools": (*self.trace.tools[:-1], failed)})
            await save_progress(self.database, self.job, self.trace)
            raise
        async with self.database.sessions() as session:
            workspace = await authorized_workspace(session, self.settings, self.job)
            user = Identity(id=self.job.user_id)
            scope = IngestionSession(
                session,
                self.settings,
                user,
                workspace,
                await visibility_for(session, user),
            )
            output = await execute_tool(scope, call, definition.handler)
        cited = [r.evidence_id for r in output.references if isinstance(r, EvidenceReference)]
        await record_retrieval(
            self.database, self.job, list(dict.fromkeys([*cited, *output.lineage]))
        )
        execution.output = output
        execution.encoded = self.ctx.get(REFERENCE_CODEC).encode(output, self.turn)
        await self.ctx.serial(TOOL_AFTER, execution, self.turn)
        # A numeral the model chose as an argument and the output echoes back is not evidence.
        chosen = numeral_tokens(call.model_dump_json(exclude_defaults=True))
        self.turn.numerals |= (
            numeral_tokens(REFERENCE_ID.sub("", output.model_dump_json())) - chosen
        )
        encoded = execution.encoded
        completed = step.model_copy(
            update={
                "output_sha256": sha256(encoded.encode()).hexdigest(),
                "outcome": "completed",
                "reference_ids": tuple(ref.id for ref in output.references),
            }
        )
        self.trace = self.trace.model_copy(update={"tools": (*self.trace.tools[:-1], completed)})
        await save_progress(self.database, self.job, self.trace)
        await self.ctx.serial(
            TOOL_OBSERVED, ToolObservation(call, output, encoded, definition.plugin)
        )
        return encoded

    def with_full_reference_ids(self, answer: ModelAnswer) -> ModelAnswer:
        return self.ctx.get(REFERENCE_CODEC).decode(answer, self.turn)

    async def run(self) -> AnalyticalResult:
        run = Run.model_validate_json(self.job.payload_json)
        if run.prompt_version != self.assistant.prompt_version:
            raise InferenceUnavailable(
                "The assistant profile changed after this question was queued; ask it again"
            )
        async with self.database.sessions() as session:
            workspace = await authorized_workspace(session, self.settings, self.job)
            user = Identity(id=self.job.user_id)
            scope = IngestionSession(
                session,
                self.settings,
                user,
                workspace,
                await visibility_for(session, user),
            )
            turn = TurnInputs(session, scope, workspace, self.job, run, self.trace)
            fields = await self.ctx.get(CONTEXT).collect(turn)
            self.turn.view = turn.view
            if self.turn.view is None:
                # The current-view row is switched off: next steps still follow the asker's
                # capability (D-30).
                self.turn.member = await member_for(session, self.job.user_id)
        if turn.view_text:
            self.turn.numerals |= numeral_tokens(turn.view_text)
        inputs: list[JsonValue] = [
            {"role": "developer", "content": self.assistant.system_prompt()},
            {"role": "user", "content": json.dumps({"question": run.question, **fields})},
        ]
        tools = [
            read_graph_tool(self.trace.context, tuple(turn.measures), self.ctx.get(TOOLS).names())
        ]
        while self.trace.dispatches < MAX_DISPATCHES:
            await self.check_connection()
            if (
                len(json.dumps(inputs).encode()) + len(tools[0].model_dump_json().encode())
                > MAX_CONTEXT_BYTES
            ):
                raise InferenceUnavailable("Analytical context limit reached; narrow the question")
            token = await self.connection.access_token(self.trace.connection_generation)
            await reserve_model_call(self.settings, self.database.sessions)
            self.trace = self.trace.model_copy(
                update={
                    "dispatches": self.trace.dispatches + 1,
                    "outcome": "running",
                }
            )
            await save_progress(self.database, self.job, self.trace)
            await self.check_connection()
            response = await self.connection.transport.respond(
                bearer=token,
                model=self.trace.model,
                input=inputs,
                tools=tools,
                allowed_tools=frozenset({MODEL_FUNCTION}),
                require_tool=self.trace.dispatches == 1,
                # The last request of the turn must answer: a tool result would never be read.
                forbid_tools=self.trace.dispatches == MAX_DISPATCHES,
                json_output=self.trace.dispatches > 1,
                reasoning=self.trace.reasoning,
            )
            if response.usage is not None:
                usage = AnalyticalUsage(
                    request=self.trace.dispatches,
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                    total_tokens=response.usage.total_tokens,
                )
                self.trace = self.trace.model_copy(update={"usage": (*self.trace.usage, usage)})
                await save_progress(self.database, self.job, self.trace)
            calls = [item for item in response.output if item.type == "function_call"]
            if not response.output:
                raise InferenceUnavailable("Model returned no answer or tool call")
            if not calls:
                await self.check_connection()
                answer, dropped = self.ctx.get(NEXT_STEPS)(
                    self.with_full_reference_ids(
                        ModelAnswer.model_validate_json(response.output_text)
                    ),
                    self.turn,
                )
                if dropped:
                    self.trace = self.trace.model_copy(update={"dropped_next_steps": dropped})
                    await save_progress(self.database, self.job, self.trace)
                return self.ctx.get(ANSWER_VALIDATOR)(
                    answer,
                    self.turn.references,
                    self.trace.context,
                    numerals=frozenset(self.turn.numerals),
                )
            if self.trace.dispatches == MAX_DISPATCHES:
                break
            if len(calls) + len(self.trace.tools) > MAX_TOOL_CALLS:
                raise InferenceUnavailable("Analytical tool-call limit reached")
            for item in response.output:
                if item.type == "reasoning":
                    if not item.encrypted_content:
                        raise InferenceUnavailable(
                            "Model lacks portable reasoning state; select another model"
                        )
                    inputs.append(
                        item.model_dump(
                            mode="json",
                            include={
                                "type",
                                "id",
                                "encrypted_content",
                                "summary",
                            },
                            exclude_none=True,
                        )
                    )
            for item in calls:
                inputs.append(
                    item.model_dump(
                        mode="json",
                        include={
                            "type",
                            "name",
                            "call_id",
                            "arguments",
                            "namespace",
                        },
                        exclude_none=True,
                    )
                )
                output = await self.tool(item)
                inputs.append(
                    {"type": "function_call_output", "call_id": item.call_id, "output": output}
                )
        raise InferenceUnavailable("Analytical model-request limit reached; narrow the question")
