from collections.abc import Mapping, Sequence

from harbor.dataset_apply import apply_preview, stable_id
from harbor.dataset_backup import DatasetArchive
from harbor.dataset_contracts import DatasetIdentity
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, historical_version
from harbor.import_backup import MaintenanceError
from harbor.join_backup import archived_reference
from harbor.ontology_contracts import LinkRecord, ObjectRecord, PropertyAssertion
from harbor.ontology_writes import stamped
from harbor.pipeline_backup_validation import revision_pipeline
from harbor.property_backup import decision_time, rewind_property_selections, snapshot_json
from harbor.quality_backup_validation import revision_quality
from harbor.schemas import Workspace


def identities_at_version(archive: DatasetArchive, version: int) -> list[DatasetIdentity]:
    identities: dict[tuple[str, str], DatasetIdentity] = {}
    for item in sorted(archive.dataset_revisions, key=lambda r: r.revision.applied_version or 0):
        revision = item.revision
        if (
            revision.status != "approved"
            or revision.applied_version is None
            or revision.applied_version > version
        ):
            continue
        for record in item.preview.records:
            identities[(revision.dataset_id, record.source_id)] = DatasetIdentity(
                dataset_id=revision.dataset_id,
                source_id=record.source_id,
                record_id=stable_id(revision.dataset_id, record.source_id),
                revision_id=revision.id,
                record=record,
            )
    return list(identities.values())


def unmigrated(current: LinkRecord | None, expected: LinkRecord) -> str:
    """Type changes move records to a later type version and bump their record version, with
    history; the content a revision wrote is otherwise unchanged."""
    if current is None or current.type_version < expected.type_version:
        return snapshot_json(current)
    return snapshot_json(
        unstamped_link(current).model_copy(
            update={"type_version": expected.type_version, "version": expected.version}
        )
    )


def object_kept(current: ObjectRecord | None, expected: ObjectRecord, *, given: bool) -> bool:
    # A stamped object's name and properties derive from its candidates, which are compared
    # instead; an object from before data sources shows the values its revision wrote.
    if (
        current is None
        or current.type_id != expected.type_id
        or current.type_version < expected.type_version
    ):
        return False
    return not given or snapshot_json(
        current.model_copy(
            update={"type_version": expected.type_version, "version": expected.version}
        )
    ) == snapshot_json(expected)


def unstamped(candidate: PropertyAssertion | None) -> PropertyAssertion | None:
    if candidate is None:
        return None
    return candidate.model_copy(
        update={
            "data_source_id": "",
            "source_date": None,
            "recorded_at": "",
            "security_level": None,
            "reference": None,
        }
    )


def unstamped_link(link: LinkRecord) -> LinkRecord:
    return link.model_copy(update={"data_source_id": ""})


def validate_dataset_provenance(
    archive: DatasetArchive, workspaces: Sequence[Workspace], files: Mapping[str, bytes]
) -> None:
    rewound = [rewind_property_selections(w) for w in workspaces]
    given = any(w.ontology is not None and not stamped(w.ontology) for w in workspaces)
    datasets = {d.id: d for d in archive.datasets}
    uploads = {u.id: u for u in archive.dataset_uploads}
    mappings = {(m.dataset_id, m.version): m for m in archive.dataset_mappings}
    revisions = {r.revision.id: r for r in archive.dataset_revisions}
    expected_assertions: dict[str, PropertyAssertion] = {}
    assertion_revisions: dict[str, str] = {}
    expected_links: dict[str, LinkRecord] = {}
    for identity in archive.dataset_identities:
        item = revisions.get(identity.revision_id)
        if (
            item is None
            or item.revision.status != "approved"
            or item.revision.dataset_id != identity.dataset_id
            or identity.source_id != identity.record.source_id
            or not any(
                snapshot_json(identity.record) == snapshot_json(record)
                for record in item.preview.records
            )
        ):
            raise MaintenanceError(
                "Dataset identity references an invalid approved revision record"
            )
        ontology = rewound[0].ontology
        if ontology is None:
            raise MaintenanceError("Identity workspace has no ontology")
        dataset = datasets[identity.dataset_id]
        records = ontology.objects if dataset.kind == "object" else ontology.links
        target = next((r for r in records if r.id == identity.record_id), None)
        if (
            target is None
            or target.type_id != dataset.type_id
            or target.type_version < dataset.type_version
        ):
            raise MaintenanceError(
                "Dataset identity references a missing or incorrectly typed record"
            )
        change = next((c for c in item.preview.changes if c.source_id == identity.source_id), None)
        if change is None or (change.record_id and change.record_id != identity.record_id):
            raise MaintenanceError("Dataset identity differs from its preview record")
    for item in archive.dataset_revisions:
        revision = item.revision
        if revision.status != "approved":
            continue
        workspace = rewound[0]
        ontology = workspace.ontology
        if ontology is None:
            raise MaintenanceError("Approved revision workspace has no ontology")
        context = PreviewContext(
            datasets[revision.dataset_id],
            uploads[revision.upload_id],
            mappings[(revision.dataset_id, revision.mapping_version)],
            ontology,
            identities_at_version(archive, revision.expected_version),
            pipeline=revision_pipeline(archive, revision),
            reference=archived_reference(
                archive, revision_pipeline(archive, revision), workspace, files
            ),
            quality_policy=revision_quality(archive, revision),
            type_version=historical_version(revision, datasets[revision.dataset_id]),
        )
        parsed = parse_upload(files[revision.source_sha256], context.upload.format)
        if snapshot_json(build_preview(context, parsed)) != snapshot_json(item.preview):
            raise MaintenanceError("Approved preview differs from its historical mapped sources")
        current_evidence = {e.id: e for e in workspace.evidence}
        current_objects = {o.id: o for o in ontology.objects}
        current_links = {link.id: link for link in ontology.links}
        current_assertions = {a.id: a for a in ontology.assertions}
        baseline = workspace.model_copy(
            update={
                "evidence": [],
                "ontology": ontology.model_copy(
                    update={"objects": [], "links": [], "assertions": []}
                ),
            }
        )
        reference_upload = (
            uploads[revisions[context.reference.manifest.revision_id].revision.upload_id]
            if context.reference
            else None
        )
        expected, expected_identities = apply_preview(
            baseline,
            PreviewContext(
                context.dataset,
                context.upload,
                context.mapping,
                baseline.ontology or ontology,
                context.identities,
                pipeline=context.pipeline,
                reference=context.reference,
                quality_policy=context.quality_policy,
                type_version=context.type_version,
            ),
            revision,
            parsed,
            item.preview,
            reference_source=reference_upload.data_source_id if reference_upload else "",
        )
        if any(
            snapshot_json(current_evidence.get(e.id)) != snapshot_json(e) for e in expected.evidence
        ):
            raise MaintenanceError("Approved dataset source evidence is missing or altered")
        if expected.ontology is None:
            raise MaintenanceError("Reconstructed dataset ontology is missing")
        if not all(
            object_kept(current_objects.get(o.id), o, given=given)
            for o in expected.ontology.objects
        ):
            raise MaintenanceError("Approved dataset object is missing or altered")
        if any(
            unmigrated(current_links.get(link.id), link) != snapshot_json(link)
            for link in expected.ontology.links
        ):
            raise MaintenanceError("Approved dataset relationship is missing or altered")
        if any(
            snapshot_json(unstamped(current_assertions.get(a.id))) != snapshot_json(a)
            for a in expected.ontology.assertions
        ):
            raise MaintenanceError("Approved dataset assertion is missing or altered")
        expected_assertions.update({a.id: a for a in expected.ontology.assertions})
        assertion_revisions.update({a.id: revision.id for a in expected.ontology.assertions})
        expected_links.update({link.id: link for link in expected.ontology.links})
        for identity in expected_identities:
            if not any(
                (i.dataset_id, i.source_id, i.record_id)
                == (identity.dataset_id, identity.source_id, identity.record_id)
                for i in archive.dataset_identities
            ):
                raise MaintenanceError("Approved dataset record has no retained external identity")
    for workspace in workspaces:
        approved_versions = [
            item.revision.expected_version
            for item in archive.dataset_revisions
            if item.revision.status == "approved"
        ]
        if len(approved_versions) != len(set(approved_versions)):
            raise MaintenanceError("Approved dataset revisions reuse a workspace version")
        for proposal in workspace.proposals:
            if proposal.property_change is None:
                continue
            revision_id = assertion_revisions.get(proposal.property_change.assertion.id)
            if revision_id is not None:
                revision = revisions[revision_id].revision
                if proposal.expected_version <= revision.expected_version or decision_time(
                    proposal.proposed_at
                ) < decision_time(revision.reviewed_at):
                    raise MaintenanceError(
                        "Property decision predates its retained source assertion"
                    )
        expected_identities = identities_at_version(archive, workspace.meta.version)
        actual_identities = archive.dataset_identities
        if {(i.dataset_id, i.source_id): snapshot_json(i) for i in expected_identities} != {
            (i.dataset_id, i.source_id): snapshot_json(i) for i in actual_identities
        }:
            raise MaintenanceError("Dataset identities do not reflect the latest approved history")
        if workspace.ontology is None:
            continue
        for assertion in workspace.ontology.assertions:
            if assertion.metadata.get("history_kind") == "dataset_revision" and (
                snapshot_json(expected_assertions.get(assertion.id))
                != snapshot_json(unstamped(assertion))
            ):
                raise MaintenanceError("Dataset assertion has no matching approved revision")
        for link in workspace.ontology.links:
            if link.metadata.get("history_kind") == "dataset_revision" and (
                snapshot_json(expected_links.get(link.id)) != snapshot_json(unstamped_link(link))
            ):
                raise MaintenanceError("Dataset relationship has no matching approved revision")
