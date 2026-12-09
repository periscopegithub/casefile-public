from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Protocol, assert_never

from harbor.dataset_backup import DatasetArchive
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_mapping import validate_mapping
from harbor.dataset_parser import DatasetError, parse_upload
from harbor.dataset_preview import PreviewContext, historical_version, preview_digest
from harbor.import_backup import MaintenanceError
from harbor.pipeline_backup_validation import (
    revision_pipeline,
    validate_pipeline_catalog,
    validate_pipeline_result,
)
from harbor.quality_backup_result import validate_quality_result
from harbor.quality_backup_validation import revision_quality, validate_quality_catalog
from harbor.schemas import Workspace
from harbor.stamping import ROOT_SOURCE


class ArchivedJob(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def kind(self) -> str: ...
    @property
    def payload_json(self) -> str: ...


def validate_dataset_jobs(archive: DatasetArchive, jobs: Sequence[ArchivedJob]) -> None:
    require_unique([(job.id,) for job in jobs])
    for job in jobs:
        if job.kind != "dataset_preview":
            continue
        initial = DatasetRevision.model_validate_json(job.payload_json)
        revision_pipeline(archive, initial)
    by_id = {job.id: job for job in jobs}
    for item in archive.dataset_revisions:
        revision = item.revision
        job = by_id.get(revision.job_id)
        if job is None or job.kind != "dataset_preview":
            raise MaintenanceError("Revision references a missing or out-of-scope preview job")
        initial = DatasetRevision.model_validate_json(job.payload_json)
        fields = {
            "id",
            "dataset_id",
            "upload_id",
            "mapping_version",
            "expected_version",
            "source_sha256",
            "request_id",
            "number",
            "job_id",
            "pipeline",
            "reference_manifest",
            "quality_policy_version",
        }
        if initial.model_dump(include=fields) != revision.model_dump(include=fields):
            raise MaintenanceError("Revision job inputs differ from saved revision")


def require_unique(keys: Sequence[tuple[str, ...]]) -> None:
    if len(keys) != len(set(keys)):
        raise MaintenanceError("Duplicate dataset archive identifier")


def validate_datasets(
    archive: DatasetArchive, workspaces: Sequence[Workspace], files: Mapping[str, bytes]
) -> None:
    from harbor.dataset_backup_provenance import identities_at_version, validate_dataset_provenance
    from harbor.join_backup import archived_reference, validate_reference_binding

    validate_pipeline_catalog(archive, workspaces)
    validate_quality_catalog(archive, workspaces)
    require_unique([(d.id,) for d in archive.datasets])
    require_unique([(str(d.request_id),) for d in archive.datasets])
    require_unique([(u.id,) for u in archive.dataset_uploads])
    require_unique(
        [
            (u.dataset_id, u.source_sha256, u.data_source_id or ROOT_SOURCE)
            for u in archive.dataset_uploads
        ]
    )
    require_unique([(m.dataset_id, str(m.version)) for m in archive.dataset_mappings])
    require_unique([(m.dataset_id, str(m.request_id)) for m in archive.dataset_mappings])
    require_unique([(r.revision.id,) for r in archive.dataset_revisions])
    require_unique(
        [(r.revision.dataset_id, str(r.revision.number)) for r in archive.dataset_revisions]
    )
    require_unique(
        [(r.revision.dataset_id, str(r.revision.request_id)) for r in archive.dataset_revisions]
    )
    require_unique([(i.dataset_id, i.source_id) for i in archive.dataset_identities])
    require_unique([(i.record_id,) for i in archive.dataset_identities])
    datasets = {d.id: d for d in archive.datasets}
    uploads = {u.id: u for u in archive.dataset_uploads}
    mappings = {(m.dataset_id, m.version): m for m in archive.dataset_mappings}
    for dataset in archive.datasets:
        workspace = workspaces[0] if workspaces else None
        if workspace is None or workspace.ontology is None:
            raise MaintenanceError("Dataset references a missing workspace or ontology")
        match dataset.kind:
            case "object":
                types = {(t.id, t.version) for t in workspace.ontology.object_types}
            case "relationship":
                types = {(t.id, t.version) for t in workspace.ontology.link_types}
            case unreachable:
                assert_never(unreachable)
        if (dataset.type_id, dataset.type_version) not in types:
            raise MaintenanceError("Dataset references a missing type version")
    for upload in archive.dataset_uploads:
        if upload.dataset_id not in datasets:
            raise MaintenanceError("Upload references a missing dataset")
        payload = files.get(upload.source_sha256)
        if payload is None or sha256(payload).hexdigest() != upload.source_sha256:
            raise MaintenanceError("Dataset upload missing or checksum mismatch")
        try:
            parsed = parse_upload(payload, upload.format)
        except DatasetError as exc:
            raise MaintenanceError("Invalid archived dataset upload") from exc
        if (
            len(payload) != upload.size_bytes
            or len(parsed.rows) != upload.row_count
            or parsed.fields != upload.fields
            or parsed.rows[:5] != upload.sample_rows
        ):
            raise MaintenanceError("Dataset upload metadata does not match original bytes")
    for mapping in archive.dataset_mappings:
        dataset = datasets.get(mapping.dataset_id)
        if dataset is None or mapping.version < 1:
            raise MaintenanceError("Mapping references a missing dataset or invalid version")
        ontology = workspaces[0].ontology
        if ontology is None:
            raise MaintenanceError("Mapping workspace has no ontology")
        try:
            validate_mapping(dataset, mapping, ontology)
        except DatasetError as exc:
            raise MaintenanceError("Invalid archived mapping recipe") from exc
        for endpoint in (mapping.source, mapping.target):
            if endpoint:
                target = datasets.get(endpoint.dataset_id)
                if target is None or target.kind != "object":
                    raise MaintenanceError("Mapping endpoint references a missing object dataset")
    for item in archive.dataset_revisions:
        revision = item.revision
        dataset = datasets.get(revision.dataset_id)
        upload = uploads.get(revision.upload_id)
        mapping = mappings.get((revision.dataset_id, revision.mapping_version))
        if dataset is None or upload is None or mapping is None:
            raise MaintenanceError("Revision references a missing dataset, upload or mapping")
        if upload.dataset_id != dataset.id or upload.source_sha256 != revision.source_sha256:
            raise MaintenanceError("Revision upload scope or source hash mismatch")
        workspace = workspaces[0]
        ontology = workspace.ontology
        if ontology is None or revision.number < 1:
            raise MaintenanceError("Revision ontology or number is invalid")
        pipeline = revision_pipeline(archive, revision)
        reference = archived_reference(archive, pipeline, workspace, files)
        validate_reference_binding(archive, revision, reference)
        context = PreviewContext(
            dataset,
            upload,
            mapping,
            ontology,
            identities_at_version(archive, revision.expected_version) if reference else [],
            pipeline=pipeline,
            reference=reference,
            quality_policy=revision_quality(archive, revision),
            type_version=historical_version(revision, dataset),
        )
        validate_pipeline_result(
            context, item, parse_upload(files[revision.source_sha256], upload.format)
        )
        validate_quality_result(
            context, item, parse_upload(files[revision.source_sha256], upload.format)
        )
        if revision.preview_digest:
            if (
                preview_digest(context, item.preview, revision.expected_version)
                != revision.preview_digest
            ):
                raise MaintenanceError("Revision preview digest mismatch")
            if (revision.counts, revision.changes, revision.errors) != (
                item.preview.counts,
                item.preview.changes,
                item.preview.errors,
            ):
                raise MaintenanceError("Revision summary differs from its saved preview")
        elif revision.status in {"ready", "blocked", "approved", "rejected"}:
            raise MaintenanceError("Reviewed or previewed revision has no digest")
        if revision.status in {"ready", "approved"} and item.preview.errors:
            raise MaintenanceError("Reviewable revision contains validation errors")
        if revision.status in {"approved", "rejected"} and not (
            revision.reviewed_by and revision.reviewed_at and revision.decision_request_id
        ):
            raise MaintenanceError("Reviewed revision lacks its decision metadata")
        if revision.status == "approved" and (
            revision.applied_version != revision.expected_version + 1
            or revision.expected_version >= workspace.meta.version
        ):
            raise MaintenanceError("Approved revision workspace version is invalid")
    for pipeline in archive.pipeline_versions:
        archived_reference(archive, pipeline, workspaces[0], files)
    validate_dataset_provenance(archive, workspaces, files)
