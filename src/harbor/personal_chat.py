from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.analytical_contracts import AnalyticalContext, AnalyticalTrace
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.auth import Identity
from harbor.config import Settings
from harbor.dashboard_contracts import SummaryTablePanel
from harbor.dashboard_resolution import published_reference
from harbor.dataset_records import IngestionSession
from harbor.schemas import Run, Workspace
from harbor.source_policy import visibility_for
from harbor.view_contracts import ViewContext


async def validate_context(
    session: AsyncSession,
    settings: Settings,
    user: Identity,
    workspace: Workspace,
    context: AnalyticalContext,
) -> None:
    scope = IngestionSession(
        session,
        settings,
        user,
        workspace,
        await visibility_for(session, user),
    )
    definitions = []
    for reference in context.runs:
        resolved = await published_reference(
            scope,
            SummaryTablePanel(
                id="00000000-0000-0000-0000-000000000000",
                title="Published context",
                summary_id=reference.summary_id,
                run_id=reference.run_id,
                kind="summary_table",
            ),
        )
        if resolved is None:
            raise HTTPException(404, "Published summary reference not found")
        definitions.append(resolved[1])
    if len(definitions) == 2 and (
        definitions[0].group_by != definitions[1].group_by
        or definitions[0].measures != definitions[1].measures
        or definitions[0].dataset_id != definitions[1].dataset_id
    ):
        raise HTTPException(422, "Select published runs with the same summary definition")


async def queue_trace(
    session: AsyncSession,
    run: Run,
    user_id: str,
    generation: str,
    *,
    view: ViewContext | None = None,
) -> None:
    await session.flush()
    trace = AnalyticalTrace(
        view=view,
        run_id=run.id,
        user_id=user_id,
        model=run.model,
        reasoning=run.reasoning,
        context=run.analytical_context or AnalyticalContext(),
        outcome="queued",
        connection_generation=generation,
        prompt_version=run.prompt_version,
    )
    session.add(
        AnalyticalTraceRow(
            run_id=run.id,
            user_id=user_id,
            payload_json=trace.model_dump_json(),
        )
    )
