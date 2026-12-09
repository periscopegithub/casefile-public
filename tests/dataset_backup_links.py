from base64 import b64encode
from hashlib import sha256
from uuid import uuid4

from dataset_backup_fixture import history_backup

from harbor.dataset_apply import apply_preview
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import (
    Dataset,
    DatasetRevision,
    DatasetUpload,
    EndpointMapping,
    MappingVersion,
)
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import Backup, BackupJob
from harbor.ontology_contracts import EndpointPair, LinkType, ObjectType


def append_dataset(
    snapshot: Backup, dataset: Dataset, mapping: MappingVersion, raw: bytes
) -> Backup:
    workspace = snapshot.workspaces[0]
    assert workspace.ontology is not None
    parsed = parse_upload(raw, "json")
    digest = sha256(raw).hexdigest()
    upload = DatasetUpload(
        id=f"{dataset.id}-upload",
        dataset_id=dataset.id,
        filename=f"{dataset.id}.json",
        format="json",
        source_sha256=digest,
        size_bytes=len(raw),
        row_count=len(parsed.rows),
        fields=parsed.fields,
        sample_rows=parsed.rows[:5],
        created_by=dataset.created_by,
        created_at=dataset.created_at,
    )
    context = PreviewContext(
        dataset, upload, mapping, workspace.ontology, snapshot.dataset_identities
    )
    preview = build_preview(context, parsed)
    assert not preview.errors
    revision = DatasetRevision(
        id=f"{dataset.id}-revision",
        dataset_id=dataset.id,
        upload_id=upload.id,
        mapping_version=mapping.version,
        expected_version=workspace.meta.version,
        request_id=uuid4(),
        job_id=f"{dataset.id}-revision",
        number=1,
        status="approved",
        source_sha256=digest,
        preview_digest=preview_digest(context, preview, workspace.meta.version),
        counts=preview.counts,
        changes=preview.changes,
        errors=preview.errors,
        created_by=dataset.created_by,
        created_at=dataset.created_at,
        reviewed_by=dataset.created_by,
        reviewed_at=dataset.created_at,
        decision_request_id=uuid4(),
        applied_version=workspace.meta.version + 1,
    )
    updated, identities = apply_preview(workspace, context, revision, parsed, preview)
    job = BackupJob(
        id=revision.job_id,
        user_id=dataset.created_by,
        kind="dataset_preview",
        status="completed",
        payload_json=revision.model_dump_json(),
        created_at=dataset.created_at,
        attempts=1,
        error=None,
        deduplication_key=f"dataset:{revision.id}",
    )
    return snapshot.model_copy(
        update={
            "workspaces": [updated],
            "datasets": [*snapshot.datasets, dataset],
            "dataset_uploads": [*snapshot.dataset_uploads, upload],
            "dataset_mappings": [*snapshot.dataset_mappings, mapping],
            "dataset_revisions": [
                *snapshot.dataset_revisions,
                BackupDatasetRevision(revision=revision, preview=preview),
            ],
            "dataset_identities": [*snapshot.dataset_identities, *identities],
            "files": {**snapshot.files, digest: b64encode(raw).decode()},
            "jobs": [*snapshot.jobs, job],
        }
    )


def relationship_backup() -> Backup:
    snapshot = history_backup()
    workspace = snapshot.workspaces[0]
    assert workspace.ontology is not None
    ontology = workspace.ontology.model_copy(
        update={
            "object_types": [
                *workspace.ontology.object_types,
                ObjectType(id="organization", label="Organization", properties=[]),
            ],
            "link_types": [
                LinkType(
                    id="member_of",
                    label="Member of",
                    directional=True,
                    allowed_pairs=[EndpointPair(source="person", target="organization")],
                )
            ],
        }
    )
    snapshot = snapshot.model_copy(
        update={"workspaces": [workspace.model_copy(update={"ontology": ontology})]}
    )
    organization = snapshot.datasets[0].model_copy(
        update={
            "id": "organizations",
            "name": "Organizations",
            "type_id": "organization",
            "request_id": uuid4(),
        }
    )
    organization_mapping = snapshot.dataset_mappings[0].model_copy(
        update={
            "dataset_id": organization.id,
            "properties": {},
            "request_id": uuid4(),
        }
    )
    snapshot = append_dataset(
        snapshot, organization, organization_mapping, b'[{"id":"org-01","name":"Example Group"}]'
    )
    relationship = organization.model_copy(
        update={
            "id": "memberships",
            "name": "Memberships",
            "kind": "relationship",
            "type_id": "member_of",
            "request_id": uuid4(),
        }
    )
    link_mapping = organization_mapping.model_copy(
        update={
            "dataset_id": relationship.id,
            "display_name_field": None,
            "request_id": uuid4(),
            "source": EndpointMapping(dataset_id="people", field="person"),
            "target": EndpointMapping(dataset_id="organizations", field="organization"),
        }
    )
    return append_dataset(
        snapshot,
        relationship,
        link_mapping,
        b'[{"id":"link-1","person":"001","organization":"org-01"}]',
    )
