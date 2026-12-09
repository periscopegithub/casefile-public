from collections.abc import Sequence

from pydantic import Field, JsonValue, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.analytical_contracts import AnalyticalTrace
from harbor.analytical_references import identify
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.analytical_validation import DEFAULT_TOOLS
from harbor.import_backup import MaintenanceError
from harbor.maintenance_contracts import BackupJob
from harbor.schemas import Contract, Run

FORMAT = 27


class AnalyticalArchive(Contract):
    analytical_traces: list[AnalyticalTrace] = Field(default_factory=list)


def needs_format(traces: Sequence[AnalyticalTrace]) -> bool:
    calls = [step.call for trace in traces for step in trace.tools]
    return any(c.other_object_id or c.max_hops or c.follow_direction or c.object_ids for c in calls)


def require_format(archive: AnalyticalArchive, version: int) -> None:
    if version < FORMAT and needs_format(archive.analytical_traces):
        raise MaintenanceError("Assistant graph tool calls need backup format 27")


async def export_analytical(session: AsyncSession) -> list[AnalyticalTrace]:
    return [
        AnalyticalTrace.model_validate_json(row.payload_json)
        for row in await session.scalars(select(AnalyticalTraceRow))
    ]


def validate_analytical(archive: AnalyticalArchive, version: int, jobs: list[BackupJob]) -> None:
    require_format(archive, version)
    traces = {trace.run_id: trace for trace in archive.analytical_traces}
    if len(traces) != len(archive.analytical_traces):
        raise MaintenanceError("Duplicate analytical trace")
    personal: dict[str, tuple[BackupJob, Run]] = {}
    for job in jobs:
        if job.kind == "chat":
            payload = TypeAdapter(JsonValue).validate_json(job.payload_json)
            if isinstance(payload, dict) and payload.get("mode") == "personal":
                personal[job.id] = (job, Run.model_validate(payload))
    if version < 14 and (traces or personal):
        raise MaintenanceError("Personal analytical history requires backup format 14")
    if set(traces) != set(personal):
        raise MaintenanceError("Analytical trace/job mismatch")
    for run_id, trace in traces.items():
        job, run = personal[run_id]
        if version < 15 and (trace.reasoning is not None or run.reasoning is not None):
            raise MaintenanceError("Thinking-effort history requires backup format 15")
        if version < 16 and (
            trace.provider is not None or any(step.plugin or step.refusal for step in trace.tools)
        ):
            raise MaintenanceError("Assistant plugin attribution requires backup format 16")
        if version < 16 and any(step.call.tool not in DEFAULT_TOOLS for step in trace.tools):
            raise MaintenanceError("Plugin-provided analytical tools require backup format 16")
        if (
            (trace.user_id, trace.model, trace.context)
            != (job.user_id, run.model, run.analytical_context)
            or trace.run_id != run.id
            or trace.reasoning != run.reasoning
            or len(trace.tools) > 8
            or len(trace.usage) > trace.dispatches
        ):
            raise MaintenanceError("Analytical trace scope mismatch")
        if job.status == "completed":
            if run.analytical_result is None or trace.outcome != "completed":
                raise MaintenanceError("Completed analytical run is missing its result")
            retrieved = {ref for tool in trace.tools for ref in tool.reference_ids}
            references = {ref.id for ref in run.analytical_result.references}
            used = {ref for claim in run.analytical_result.claims for ref in claim.reference_ids}
            if not used <= references <= retrieved:
                raise MaintenanceError("Analytical result references unavailable retrieval")
            if any(identify(ref).id != ref.id for ref in run.analytical_result.references):
                raise MaintenanceError("Analytical reference checksum mismatch")


async def restore_analytical(session: AsyncSession, archive: AnalyticalArchive) -> None:
    for trace in archive.analytical_traces:
        session.add(
            AnalyticalTraceRow(
                run_id=trace.run_id,
                user_id=trace.user_id,
                payload_json=trace.model_dump_json(),
            )
        )
