from fastapi import HTTPException
from sqlalchemy import select

from harbor import approval, stamping
from harbor.database import JobRow, now
from harbor.dataset_apply import apply_preview, preview_changes
from harbor.dataset_contracts import (
    Dataset,
    DatasetRevision,
    PreviewRequest,
    PreviewResult,
    RevisionDecision,
)
from harbor.dataset_parser import DatasetError, parse_upload
from harbor.dataset_preview import build_preview, preview_digest
from harbor.dataset_records import (
    IngestionSession,
    get_mapping,
    get_upload,
    preview_context,
    read_upload,
    record_ingestion_event,
    revision_contract,
)
from harbor.dataset_rows import DatasetIdentityRow, DatasetRevisionRow
from harbor.evidence_files import write_payload
from harbor.jobs import refuse_active_job
from harbor.ontology import OntologyError
from harbor.ontology_writes import add_assertions, add_links, create_objects
from harbor.quality_guard import (
    check_quality_binding,
    quality_blocked,
    require_quality_publication,
)
from harbor.source_datasets import readable_revision
from harbor.store import append_audit, audit, save_workspace


async def queue_preview(
    scope: IngestionSession, dataset: Dataset, request: PreviewRequest
) -> DatasetRevision:
    from harbor.join_reference import resolve_pipeline_reference
    from harbor.pipeline_routes import get_pipeline_version
    from harbor.quality_store import get_active_policy

    rows = list(
        await scope.session.scalars(
            select(DatasetRevisionRow).where(DatasetRevisionRow.dataset_id == dataset.id)
        )
    )
    for row in rows:
        value = await revision_contract(scope.session, row)
        if value.request_id == request.request_id:
            if (
                PreviewRequest.model_validate(
                    value.model_dump(include=set(PreviewRequest.model_fields))
                )
                != request
            ):
                raise HTTPException(409, "Request ID already used for another preview")
            return value
    upload = await get_upload(scope.session, dataset, request.upload_id)
    await get_mapping(scope.session, dataset, request.mapping_version)
    pipeline = (
        await get_pipeline_version(scope.session, request.pipeline) if request.pipeline else None
    )
    reference = await resolve_pipeline_reference(scope, pipeline)
    policy = await get_active_policy(scope.session, dataset)
    if reference is not None and dataset.kind != "object":
        raise DatasetError("Join pipelines require an object dataset")
    approved = [
        DatasetRevision.model_validate_json(row.payload_json)
        for row in rows
        if DatasetRevision.model_validate_json(row.payload_json).status == "approved"
    ]
    latest = max(approved, key=lambda r: r.number, default=None)
    if (
        latest
        and latest.upload_id == upload.id
        and latest.mapping_version == request.mapping_version
        and latest.pipeline == request.pipeline
        and latest.reference_manifest == (reference.manifest if reference else None)
        and latest.quality_policy_version == (policy.version if policy else None)
    ):
        return latest
    if request.expected_version != scope.workspace.meta.version:
        raise HTTPException(409, "Workspace version changed; reload before preview")
    await refuse_active_job(scope.session, "dataset_preview", dataset.id)
    from uuid import uuid4

    revision_id = str(uuid4())
    value = DatasetRevision(
        **request.model_dump(),
        id=revision_id,
        job_id=revision_id,
        dataset_id=dataset.id,
        number=max((r.number for r in rows), default=0) + 1,
        status="queued",
        source_sha256=upload.source_sha256,
        created_by=scope.user.id,
        created_at=now().isoformat(),
        engine_version=pipeline.engine_version if pipeline else None,
        reference_manifest=reference.manifest if reference else None,
        quality_policy_version=policy.version if policy else None,
    )
    scope.session.add(
        DatasetRevisionRow(
            id=value.id,
            dataset_id=dataset.id,
            upload_id=upload.id,
            mapping_version=request.mapping_version,
            number=value.number,
            request_id=str(request.request_id),
            payload_json=value.model_dump_json(),
            preview_json="{}",
        )
    )
    scope.session.add(
        JobRow(
            id=value.job_id,
            user_id=scope.user.id,
            kind="dataset_preview",
            status="queued",
            payload_json=value.model_dump_json(),
            deduplication_key=f"dataset:{value.id}",
        )
    )
    await record_ingestion_event(scope, "dataset.preview.queued", value.id)
    return value


async def decide_revision(
    scope: IngestionSession, row: DatasetRevisionRow, request: RevisionDecision, *, approve: bool
) -> DatasetRevision:
    from harbor.join_reference import reference_source

    member = approval.require_proposer(scope.user)
    value = await revision_contract(scope.session, row)
    item = approval.creator_item("dataset_revision", value.id, value.created_by)
    await approval.require_capable(scope.session, member, item, shown=True)
    projected = await readable_revision(scope, value)
    whole = scope.visibility.readable is None or projected == value
    await approval.require_approver(scope.session, member, item, reads_all=whole)
    check_quality_binding(value, request)
    if (
        request.source_sha256 != value.source_sha256
        or request.mapping_version != value.mapping_version
        or request.preview_digest != value.preview_digest
        or request.expected_version != value.expected_version
        or request.pipeline != value.pipeline
        or request.engine_version != value.engine_version
        or request.output_sha256 != value.output_sha256
        or request.reference_manifest != value.reference_manifest
    ):
        raise HTTPException(
            409,
            "Review must bind to the exact source, pipeline, engine, output, mapping, "
            "preview and workspace version",
        )
    target = "approved" if approve else "rejected"
    if value.status == target and value.decision_request_id == request.request_id:
        if sorted(value.acknowledged_warning_ids) != sorted(request.acknowledged_warning_ids):
            raise HTTPException(409, "Decision request ID already used with other warnings")
        return value
    reviewable = value.status == "ready" or (not approve and value.status == "blocked")
    if not reviewable:
        raise HTTPException(
            409, "Only ready revisions may be approved; ready or blocked may be rejected"
        )
    stale = scope.workspace.meta.version != value.expected_version
    if approve and stale:
        raise HTTPException(
            409, "Preview is stale; create a new preview against the current workspace"
        )
    if approve:
        await require_quality_publication(scope, value, request)
    context = await preview_context(scope, value)
    parsed = parse_upload(read_upload(scope.settings, context.upload), context.upload.format)
    preview = build_preview(context, parsed)
    if (approve and (preview.errors or quality_blocked(preview.quality_report))) or (
        not stale
        and preview_digest(context, preview, value.expected_version) != value.preview_digest
    ):
        raise HTTPException(409, "Preview inputs changed; create a new preview")
    if (
        not stale
        and preview.model_dump_json()
        != PreviewResult.model_validate_json(row.preview_json).model_dump_json()
    ):
        raise DatasetError("Persisted preview integrity mismatch")
    if not stale and preview.quality_report != value.quality_report:
        raise HTTPException(409, "Quality report changed; create a new preview")
    if context.pipeline and (
        context.pipeline.engine_version != value.engine_version
        or (preview.pipeline_run.output_sha256 if preview.pipeline_run else None)
        != value.output_sha256
        or preview.pipeline_run != value.pipeline_run
    ):
        raise HTTPException(409, "Pipeline run binding changed; create a new preview")
    updated = scope.workspace
    if approve:
        cause = await stamping.revision_cause(scope.session, value, scope.user.id)
        await refuse_active_job(scope.session, "dataset_preview", value.dataset_id)
        updated, identities = apply_preview(
            scope.workspace,
            context,
            value,
            parsed,
            preview,
            reference_source=await reference_source(scope.session, context.reference),
        )
        prior_sources = {item.id for item in scope.workspace.evidence}
        for item in updated.evidence:
            if item.id not in prior_sources and item.file_sha256 == item.sha256:
                write_payload(scope.settings.data_dir, item.content.encode())
        updated = append_audit(updated, audit(scope.user.id, "dataset.approved", value.id))
        if request.acknowledged_warning_ids:
            updated = append_audit(
                updated, audit(scope.user.id, "dataset.quality.warnings_acknowledged", value.id)
            )
        await save_workspace(scope.session, updated)
        if updated.ontology is None:
            raise HTTPException(409, "Ontology is unavailable")
        changes = preview_changes(context.ontology, updated.ontology)
        created = {o.id for o in changes.objects}
        try:
            await create_objects(
                scope.session,
                changes.objects,
                cause,
                candidates=[a for a in changes.assertions if a.object_id in created],
            )
            await add_links(scope.session, changes.links, cause)
            await add_assertions(
                scope.session, [a for a in changes.assertions if a.object_id not in created], cause
            )
        except OntologyError as exc:
            raise HTTPException(422, str(exc)) from exc
        for identity in identities:
            await scope.session.merge(
                DatasetIdentityRow(
                    dataset_id=identity.dataset_id,
                    source_id=identity.source_id,
                    record_id=identity.record_id,
                    revision_id=identity.revision_id,
                    payload_json=identity.model_dump_json(),
                )
            )
    else:
        await save_workspace(
            scope.session, append_audit(updated, audit(scope.user.id, "dataset.rejected", value.id))
        )
    result = value.model_copy(
        update={
            "status": target,
            "reviewed_by": scope.user.id,
            "reviewed_at": now().isoformat(),
            "decision_request_id": request.request_id,
            "applied_version": updated.meta.version if approve else None,
            "acknowledged_warning_ids": sorted(request.acknowledged_warning_ids) if approve else [],
        }
    )
    row.payload_json = result.model_dump_json()
    return result
