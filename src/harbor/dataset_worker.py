from dataclasses import replace

from fastapi import HTTPException

from harbor.auth import Identity, require_member
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import build_preview, link_definition, object_definition, preview_digest
from harbor.dataset_records import (
    IngestionSession,
    preview_context,
    read_upload,
    record_ingestion_event,
)
from harbor.dataset_rows import DatasetRevisionRow
from harbor.quality_guard import quality_blocked
from harbor.source_policy import visibility_for
from harbor.store import load_workspace


async def process_preview(database: Database, settings: Settings, claimed: JobRow) -> None:
    async with database.sessions.begin() as session:
        workspace = await load_workspace(session, locked=True)
        job = await session.get(JobRow, claimed.id, with_for_update=True)
        if job is None or job.status != "running" or job.lease_token != claimed.lease_token:
            return
        user = await require_member(session, Identity(id=job.user_id), lock=True)
        row = await session.get(DatasetRevisionRow, job.id, with_for_update=True)
        if row is None:
            raise HTTPException(404, "Dataset preview not found")
        revision = DatasetRevision.model_validate_json(row.payload_json)
        scope = IngestionSession(
            session,
            settings,
            user,
            workspace,
            await visibility_for(session, user),
        )
        context = await preview_context(scope, revision)
        current = (
            object_definition(context)
            if context.dataset.kind == "object"
            else link_definition(context)
        )
        if current is not None:
            context = replace(context, type_version=current.version)
        parsed = parse_upload(read_upload(settings, context.upload), context.upload.format)
        preview = build_preview(context, parsed)
        row.preview_json = preview.model_dump_json()
        value = revision.model_copy(
            update={
                "status": "blocked"
                if preview.errors or quality_blocked(preview.quality_report)
                else "ready",
                "preview_digest": preview_digest(context, preview, revision.expected_version),
                "counts": preview.counts,
                "changes": preview.changes,
                "errors": preview.errors,
                "quality_report": preview.quality_report,
                "pipeline_run": preview.pipeline_run,
                "reference_manifest": context.reference.manifest if context.reference else None,
                "engine_version": context.pipeline.engine_version if context.pipeline else None,
                "output_sha256": preview.pipeline_run.output_sha256
                if preview.pipeline_run
                else None,
                "transformed_sample_rows": preview.transformed.rows[:5]
                if preview.transformed
                else [],
                "type_version": context.type_version,
            }
        )
        row.payload_json = value.model_dump_json()
        job.status = "completed"
        await record_ingestion_event(scope, "dataset.preview.completed", revision.id)
