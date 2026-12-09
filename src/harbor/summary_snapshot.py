from fastapi import HTTPException

from harbor.dataset_contracts import DatasetRevision, PreviewResult
from harbor.dataset_parser import DatasetError
from harbor.dataset_records import (
    IngestionSession,
    get_dataset,
    get_mapping,
    get_revision,
    get_upload,
    preview_context,
    read_upload,
)
from harbor.pipeline_routes import get_pipeline_version
from harbor.summary_snapshot_build import SummaryInput as SummaryInput
from harbor.summary_snapshot_build import (
    SummaryReferenceInput,
    SummarySnapshotInput,
    build_summary_input,
)


async def resolve_summary_input(
    scope: IngestionSession, dataset_id: str, revision_id: str
) -> SummaryInput:
    dataset = await get_dataset(scope.session, dataset_id)
    row = await get_revision(scope.session, dataset, revision_id)
    revision = DatasetRevision.model_validate_json(row.payload_json)
    if dataset.kind != "object" or revision.status != "approved":
        raise HTTPException(422, "Summary input must be an approved object dataset revision")
    if (revision.dataset_id, revision.id) != (
        dataset.id,
        row.id,
    ):
        raise DatasetError("Summary input scope mismatch")
    context = await preview_context(scope, revision)
    reference = None
    if context.reference is not None:
        manifest = context.reference.manifest
        ref_dataset = await get_dataset(scope.session, manifest.dataset_id)
        ref_row = await get_revision(scope.session, ref_dataset, manifest.revision_id)
        ref_revision = DatasetRevision.model_validate_json(ref_row.payload_json)
        ref_upload = await get_upload(scope.session, ref_dataset, ref_revision.upload_id)
        reference = SummaryReferenceInput(
            snapshot=context.reference,
            upload=ref_upload,
            raw=read_upload(scope.settings, ref_upload),
            mapping=await get_mapping(scope.session, ref_dataset, manifest.mapping_version),
            pipeline=(
                await get_pipeline_version(scope.session, ref_revision.pipeline)
                if ref_revision.pipeline
                else None
            ),
        )
    return build_summary_input(
        SummarySnapshotInput(
            context=context,
            revision=revision,
            stored=PreviewResult.model_validate_json(row.preview_json),
            raw=read_upload(scope.settings, context.upload),
            reference=reference,
        )
    )
