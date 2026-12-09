from fastapi import HTTPException

from harbor.auth import Identity, require_member
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.dataset_records import IngestionSession, record_ingestion_event
from harbor.source_policy import visibility_for
from harbor.store import load_workspace
from harbor.summary_review import calculate_run
from harbor.summary_rows import SummaryRunRow
from harbor.summary_store import run_contract


async def process_summary_preview(database: Database, settings: Settings, claimed: JobRow) -> None:
    async with database.sessions.begin() as session:
        workspace = await load_workspace(session, locked=True)
        job = await session.get(JobRow, claimed.id, with_for_update=True)
        if job is None or job.status != "running" or job.lease_token != claimed.lease_token:
            return
        user = await require_member(session, Identity(id=job.user_id), lock=True)
        row = await session.get(SummaryRunRow, job.id, with_for_update=True)
        if row is None:
            raise HTTPException(404, "Summary preview not found")
        scope = IngestionSession(
            session,
            settings,
            user,
            workspace,
            await visibility_for(session, user),
        )
        value = await run_contract(scope, row)
        if value.status not in {"queued", "running"} or value.created_by != job.user_id:
            raise HTTPException(409, "Summary preview is no longer active")
        result = await calculate_run(scope, value)
        row.payload_json = result.model_dump_json()
        job.status = "completed"
        await record_ingestion_event(scope, "summary.preview.completed", value.id)
