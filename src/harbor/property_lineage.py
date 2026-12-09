from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import Dataset, DatasetRevision, DatasetUpload, MappingVersion
from harbor.dataset_records import IngestionSession, get_dataset, get_mapping, get_upload
from harbor.dataset_routes import ingestion_scope
from harbor.dataset_rows import DatasetRevisionRow
from harbor.join_contracts import JoinReference
from harbor.join_reference import resolve_reference
from harbor.ontology_contracts import PropertyAssertion
from harbor.ontology_rows import AssertionRow, ObjectRow
from harbor.pipeline_contracts import PipelineVersion
from harbor.pipeline_lineage import TransformationLineage
from harbor.pipeline_routes import get_pipeline_version
from harbor.schemas import Contract
from harbor.source_datasets import hidden_rows, readable_revision, without_upload_rows
from harbor.source_policy import (
    cited_evidence,
    evidence_visible,
    project_candidate,
    readable_evidence_ids,
    upload_visible,
)


class ReferenceTransformation(Contract):
    mapping: MappingVersion
    pipeline: PipelineVersion | None = None


class AssertionLineage(Contract):
    assertion: PropertyAssertion
    dataset: Dataset | None = None
    upload: DatasetUpload | None = None
    mapping: MappingVersion | None = None
    revision: DatasetRevision | None = None
    pipeline: PipelineVersion | None = None
    transformation: TransformationLineage | None = None
    join_reference: ReferenceTransformation | None = None


def create_lineage_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/objects")
    provider = ingestion_scope(database, settings)

    @router.get("/{object_id}/assertions/{assertion_id}/lineage")
    async def lineage(
        object_id: str,
        assertion_id: str,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> AssertionLineage:
        visibility = scope.visibility
        row = await scope.session.scalar(
            visibility.assertions(
                select(AssertionRow).where(
                    AssertionRow.id == assertion_id,
                    AssertionRow.object_id == object_id,
                    AssertionRow.object_id.in_(visibility.objects(select(ObjectRow.id))),
                )
            )
        )
        if row is None:
            raise HTTPException(404, "Assertion not found")
        assertion = PropertyAssertion.model_validate(row.payload)
        shown = assertion
        if visibility.readable is not None:
            evidence = await readable_evidence_ids(
                scope.session, visibility, cited_evidence(row.payload)
            )
            shown = project_candidate(assertion, visibility, evidence=evidence)
            if shown is None:
                raise HTTPException(404, "Assertion not found")
        dataset_id = assertion.metadata.get("dataset_id")
        revision_id = assertion.metadata.get("revision_id")
        if not isinstance(dataset_id, str) or not isinstance(revision_id, str):
            return AssertionLineage(assertion=shown)
        dataset = await get_dataset(scope.session, dataset_id)
        row = await scope.session.get(DatasetRevisionRow, revision_id)
        if row is None or row.dataset_id != dataset.id:
            raise HTTPException(409, "Source revision is unavailable")
        revision = DatasetRevision.model_validate_json(row.payload_json)
        if revision.status != "approved":
            raise HTTPException(409, "Source revision is not approved")
        upload = await get_upload(scope.session, dataset, revision.upload_id)
        transformation = (
            TransformationLineage.model_validate(assertion.metadata["transformation"])
            if "transformation" in assertion.metadata
            else None
        )
        cited: list[str] = []
        if transformation:
            cited.append(transformation.raw_source.evidence_id)
            if transformation.join:
                cited.append(transformation.join.raw_source.evidence_id)
        readable = await readable_revision(scope, revision)
        if readable is None or not await evidence_visible(scope, cited):
            raise HTTPException(404, "Assertion not found")
        mapping = await get_mapping(scope.session, dataset, revision.mapping_version)
        if (
            upload.source_sha256 != revision.source_sha256
            or assertion.metadata.get("source_sha256") != revision.source_sha256
            or assertion.metadata.get("mapping_version") != mapping.version
        ):
            raise HTTPException(409, "Source lineage binding is inconsistent")
        joined = None
        if transformation and transformation.join:
            manifest = transformation.join.reference
            if revision.reference_manifest != manifest:
                raise HTTPException(409, "Reference lineage binding is inconsistent")
            reference = await resolve_reference(
                scope,
                JoinReference(dataset_id=manifest.dataset_id, revision_id=manifest.revision_id),
            )
            if reference.manifest != manifest:
                raise HTTPException(409, "Reference source differs from the approved lineage")
            ref_dataset = await get_dataset(scope.session, manifest.dataset_id)
            ref_row = await scope.session.get(DatasetRevisionRow, manifest.revision_id)
            if ref_row is None or ref_row.dataset_id != ref_dataset.id:
                raise HTTPException(409, "Reference lineage revision is unavailable")
            ref_revision = DatasetRevision.model_validate_json(ref_row.payload_json)
            if not await upload_visible(scope, ref_revision.upload_id):
                raise HTTPException(404, "Assertion not found")
            if (
                ref_revision.status != "approved"
                or ref_revision.source_sha256 != manifest.source_sha256
            ):
                raise HTTPException(409, "Reference lineage revision binding is inconsistent")
            joined = ReferenceTransformation(
                mapping=await get_mapping(scope.session, ref_dataset, manifest.mapping_version),
                pipeline=await get_pipeline_version(scope.session, ref_revision.pipeline)
                if ref_revision.pipeline
                else None,
            )
        return AssertionLineage(
            assertion=shown,
            dataset=dataset,
            upload=without_upload_rows(upload, await hidden_rows(scope, upload.id)),
            mapping=mapping,
            revision=readable,
            pipeline=await get_pipeline_version(scope.session, revision.pipeline)
            if revision.pipeline
            else None,
            transformation=transformation,
            join_reference=joined,
        )

    return router
