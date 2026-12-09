from base64 import b64encode
from collections.abc import Mapping
from hashlib import sha256
from typing import Any, Final, TypeVar
from uuid import uuid4

from harbor.dataset_apply import apply_preview
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import Dataset, DatasetRevision, DatasetUpload, MappingVersion
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import Backup, BackupJob
from harbor.maintenance_contracts import BackupDataSource, BackupTeam, BackupUser
from harbor.ontology_contracts import (
    LinkRecord,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
)
from harbor.ontology_writes import normalize
from harbor.org_rules import team_label
from harbor.org_store import ROOT
from harbor.schemas import Evidence, Workspace, WorkspaceMeta
from harbor.stamping import ROOT_SOURCE, restore_cause

ORG_CREATED_AT: Final = "2026-09-21T00:00:00+00:00"
# Later than any archived time, as a restore's own time is, so the order and the pins match it.
LATEST_AT: Final = "9999-12-31T23:59:59.999999+00:00"
Sourced = TypeVar("Sourced", Evidence, DatasetUpload, LinkRecord)


def rooted(record: Sourced) -> Sourced:
    if record.data_source_id:
        return record
    return record.model_copy(update={"data_source_id": ROOT_SOURCE})


def minimal_org(*staff_ids: str) -> dict[str, list[Any]]:
    """The org sections of a restorable archive: the root Team and its source, every given user
    in it, and the first an active system admin (R1)."""
    return {
        "teams": [
            BackupTeam(
                id=ROOT.id,
                parent_id=None,
                department=ROOT.department,
                market=ROOT.market,
                region=ROOT.region,
                function=ROOT.function,
                version=1,
                access_version=1,
                created_at=ORG_CREATED_AT,
            )
        ],
        "users": [
            BackupUser(
                staff_id=staff_id,
                display_name=staff_id,
                team_id=ROOT.id,
                is_admin=index == 0,
                active=True,
                version=1,
                created_at=ORG_CREATED_AT,
            )
            for index, staff_id in enumerate(staff_ids)
        ],
        "data_sources": [
            BackupDataSource(
                id=ROOT.id,
                kind="team",
                label=team_label(ROOT),
                team_id=ROOT.id,
                created_at=ORG_CREATED_AT,
            )
        ],
        "team_source_access": [],
        "admin_events": [],
    }


def stored_ontology(ontology: OntologySnapshot, recorded: Mapping[str, str]) -> OntologySnapshot:
    objects, candidates = normalize(
        ontology.objects, ontology.assertions, restore_cause("fixture"), at=LATEST_AT
    )
    timed = [
        c.model_copy(update={"recorded_at": recorded[c.id]})
        if c.recorded_at == LATEST_AT and c.id in recorded
        else c
        for c in candidates
    ]
    links = [rooted(link) for link in ontology.links]
    return ontology.model_copy(update={"objects": objects, "assertions": timed, "links": links})


def restored_form(original: Backup, restored: Backup) -> Backup:
    """The hand-built `original` as a restore stores it (R16), with `restored`'s recorded times."""
    recorded = {
        c.id: c.recorded_at
        for workspace in restored.workspaces
        if workspace.ontology is not None
        for c in workspace.ontology.assertions
    }
    workspaces = [
        workspace.model_copy(
            update={
                "evidence": [rooted(item) for item in workspace.evidence],
                "ontology": None
                if workspace.ontology is None
                else stored_ontology(workspace.ontology, recorded),
            }
        )
        for workspace in original.workspaces
    ]
    uploads = [rooted(upload) for upload in original.dataset_uploads]
    return original.model_copy(update={"workspaces": workspaces, "dataset_uploads": uploads})


def history_backup() -> Backup:
    created_at = "2026-09-22T00:00:00+00:00"
    dataset = Dataset(
        id="people",
        name="People",
        kind="object",
        type_id="person",
        request_id=uuid4(),
        created_by="reviewer",
        created_at=created_at,
    )
    mapping = MappingVersion(
        dataset_id="people",
        version=1,
        source_id_field="id",
        display_name_field="name",
        properties={"age": "age"},
        ignored_fields=[],
        request_id=uuid4(),
        created_by="reviewer",
        created_at=created_at,
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title="Lab", description="Synthetic"),
        evidence=[],
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=[
                ObjectType(
                    id="person",
                    label="Person",
                    properties=[PropertyDefinition(name="age", label="Age", kind="integer")],
                )
            ],
            link_types=[],
            objects=[],
            assertions=[],
            links=[],
        ),
    )
    uploads = []
    revisions = []
    identities = []
    files = {}
    jobs = []
    for number, raw in enumerate(
        (b"id,name,age\n001,Ada,30\n002,Bo,40\n", b"id,name,age\n001,Ada,31\n"), 1
    ):
        parsed = parse_upload(raw, "csv")
        digest = sha256(raw).hexdigest()
        upload = DatasetUpload(
            id=f"upload-{number}",
            dataset_id=dataset.id,
            filename="people.csv",
            format="csv",
            source_sha256=digest,
            size_bytes=len(raw),
            row_count=len(parsed.rows),
            fields=parsed.fields,
            sample_rows=parsed.rows[:5],
            created_by="reviewer",
            created_at=created_at,
        )
        assert workspace.ontology is not None
        context = PreviewContext(dataset, upload, mapping, workspace.ontology, identities)
        preview = build_preview(context, parsed)
        revision = DatasetRevision(
            id=f"revision-{number}",
            dataset_id=dataset.id,
            upload_id=upload.id,
            mapping_version=1,
            expected_version=workspace.meta.version,
            request_id=uuid4(),
            job_id=f"revision-{number}",
            number=number,
            status="approved",
            source_sha256=digest,
            preview_digest=preview_digest(context, preview, workspace.meta.version),
            counts=preview.counts,
            changes=preview.changes,
            errors=preview.errors,
            created_by="reviewer",
            created_at=created_at,
            reviewed_by="reviewer",
            reviewed_at=created_at,
            decision_request_id=uuid4(),
            applied_version=workspace.meta.version + 1,
        )
        workspace, changed = apply_preview(workspace, context, revision, parsed, preview)
        identities = [
            i for i in identities if i.source_id not in {c.source_id for c in changed}
        ] + changed
        uploads.append(upload)
        revisions.append(BackupDatasetRevision(revision=revision, preview=preview))
        files[digest] = b64encode(raw).decode()
        jobs.append(
            BackupJob(
                id=revision.job_id,
                user_id="reviewer",
                kind="dataset_preview",
                status="completed",
                payload_json=revision.model_dump_json(),
                created_at=created_at,
                attempts=1,
                error=None,
                deduplication_key=f"dataset:{revision.id}",
            )
        )
    return Backup(
        version=19,
        datasets=[dataset],
        dataset_uploads=uploads,
        dataset_mappings=[mapping],
        dataset_revisions=revisions,
        dataset_identities=identities,
        workspaces=[workspace],
        **minimal_org("reviewer"),
        jobs=jobs,
        files=files,
        model_usage={},
    )
