import json
from pathlib import Path

import httpx
from pydantic import SecretStr

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalToolCall,
    AnalyticalToolResult,
    ComparisonReference,
    SourceReference,
    SummaryReference,
)
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import ErrorCode, PersonalAuthError, PersonalModel, PersonalStatus
from harbor.personal_transport import PersonalTransport


class RehearsalConnection(PersonalConnection):
    def __init__(self, data_dir: Path, owner_id: str):
        self.generation = "isolated-scripted-provider"
        self.connected = True
        self.http_client = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.transport = PersonalTransport(http=self.http_client)

    async def status(self) -> PersonalStatus:
        return PersonalStatus(
            connected=self.connected,
            ready=self.connected,
            model="rehearsal-mock-not-live",
            generation=self.generation,
            host_id="urn:uuid:00000000-0000-4000-8000-000000000000",
        )

    async def access_token(self, expected_generation: str | None = None) -> SecretStr:
        assert self.connected and expected_generation == self.generation
        return SecretStr("isolated-noncredential")

    async def begin(self, redirect_uri: str) -> str:
        raise PersonalAuthError(ErrorCode.NOT_CONNECTED)

    async def complete(self, code: str, state: str, client_id: str | None = None) -> PersonalStatus:
        raise PersonalAuthError(ErrorCode.INVALID_CALLBACK)

    async def models(self) -> list[PersonalModel]:
        return [
            PersonalModel(
                slug="rehearsal-mock-not-live",
                display_name="Scripted verification, not live AI",
                visibility="list",
            )
        ]

    async def select_model(self, slug: str) -> PersonalStatus:
        assert slug == "rehearsal-mock-not-live"
        return await self.status()

    async def test(self) -> PersonalStatus:
        return await self.status()

    async def disconnect(self) -> PersonalStatus:
        self.connected = False
        self.generation = "disconnected"
        return await self.status()

    async def respond(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        context = AnalyticalContext.model_validate(
            json.loads(body["input"][1]["content"])["pinned_context"]
        )
        assert len(context.runs) == 2
        previous = [
            AnalyticalToolResult.model_validate_json(item["output"])
            for item in body["input"]
            if item.get("type") == "function_call_output"
        ]
        calls: list[AnalyticalToolCall] = []
        output: list[dict[str, object]] = []
        if not previous:
            calls = [
                AnalyticalToolCall(
                    tool="inspect_summary", summary_id=ref.summary_id, run_id=ref.run_id
                )
                for ref in context.runs
            ]
        elif len(previous) == 2:
            for selected, result in zip(context.runs, previous, strict=True):
                reference = next(
                    ref
                    for ref in result.references
                    if isinstance(ref, SummaryReference)
                    and "Harbor Bank" in ref.group_key
                    and '"USD"' in ref.group_key
                )
                calls.append(
                    AnalyticalToolCall(
                        tool="contributions",
                        summary_id=selected.summary_id,
                        run_id=selected.run_id,
                        group_index=reference.group_index,
                    )
                )
            calls.append(
                AnalyticalToolCall(
                    tool="compare_summaries",
                    summary_id=context.runs[0].summary_id,
                    run_id=context.runs[0].run_id,
                    other_run_id=context.runs[1].run_id,
                )
            )
        else:
            references = {ref.id: ref for result in previous for ref in result.references}
            comparisons = [
                ref
                for ref in references.values()
                if isinstance(ref, ComparisonReference)
                and "Harbor Bank" in ref.group_key
                and '"USD"' in ref.group_key
            ]
            sources = [ref for ref in references.values() if isinstance(ref, SourceReference)]
            claims = [
                {
                    "interpretation": "The published comparison is [[" + ref.id + "]].",
                    "reference_ids": [ref.id],
                }
                for ref in comparisons
            ]
            claims.append(
                {
                    "interpretation": "Inspect the retained account and institution rows.",
                    "reference_ids": [ref.id for ref in sources[:8]],
                }
            )
            answer = {
                "interpretation": "The selected revision has fewer accounts and a larger total.",
                "claims": claims,
                "limitations": [
                    "Scripted provider verification, not live AI reasoning.",
                    "A revision changes the calculation's input, not historical ontology records.",
                    "The sources do not establish why the underlying activity occurred.",
                ],
                "abstained": False,
            }
            output.append(
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(answer)}],
                }
            )
        output.extend(
            {
                "type": "function_call",
                "name": "read_graph",
                "call_id": f"call-{len(previous)}-{index}",
                "arguments": call.model_dump_json(),
            }
            for index, call in enumerate(calls)
        )
        event = {
            "type": "response.completed",
            "response": {
                "id": "scripted-response",
                "status": "completed",
                "output": output,
                "usage": {"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
            },
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="data: " + json.dumps(event) + "\n\n",
        )
