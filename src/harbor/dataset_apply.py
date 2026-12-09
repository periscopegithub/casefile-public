import json
from dataclasses import dataclass
from hashlib import sha256

from pydantic import JsonValue

from harbor.dataset_contracts import (
    DatasetIdentity,
    DatasetRevision,
    ParsedUpload,
    PreviewResult,
    SourceRow,
)
from harbor.dataset_preview import PreviewContext, link_definition, object_definition
from harbor.ids import stable_id
from harbor.join_lineage import join_sources
from harbor.ontology_contracts import (
    LinkRecord,
    ObjectRecord,
    OntologySnapshot,
    PropertyAssertion,
    SourceReference,
)
from harbor.pipeline_lineage import transformation_lineage, transformed_evidence
from harbor.schemas import Evidence, Workspace
from harbor.stamping import ROOT_SOURCE


@dataclass(frozen=True)
class ChangeSet:
    objects: list[ObjectRecord]
    assertions: list[PropertyAssertion]
    links: list[LinkRecord]


def preview_changes(before: OntologySnapshot, after: OntologySnapshot) -> ChangeSet:
    return ChangeSet(
        objects=after.objects[len(before.objects) :],
        assertions=after.assertions[len(before.assertions) :],
        links=after.links[len(before.links) :],
    )


def without_fields(row: SourceRow, fields: frozenset[str]) -> SourceRow:
    if not fields:
        return row
    return row.model_copy(
        update={"values": {k: v for k, v in row.values.items() if k not in fields}}
    )


def apply_preview(
    workspace: Workspace,
    context: PreviewContext,
    revision: DatasetRevision,
    parsed: ParsedUpload,
    preview: PreviewResult,
    *,
    reference_source: str = "",
) -> tuple[Workspace, list[DatasetIdentity]]:
    ontology = context.ontology
    dataset = context.dataset
    current = object_definition(context) if dataset.kind == "object" else link_definition(context)
    type_version = current.version if current else dataset.type_version
    objects, links = list(ontology.objects), list(ontology.links)
    assertions, evidence = list(ontology.assertions), list(workspace.evidence)
    data_source_id = context.upload.data_source_id or ROOT_SOURCE
    reference_sources = [
        item.model_copy(update={"data_source_id": reference_source or ROOT_SOURCE})
        for item in join_sources(context.reference, preview)
    ]
    joined = preview.pipeline_run.join if preview.pipeline_run else None
    # A join across two sources keeps the reference's values out of the joining rows' evidence.
    withheld: frozenset[str] = (
        frozenset(joined.derived_fields)
        if joined is not None and (reference_source or ROOT_SOURCE) != data_source_id
        else frozenset()
    )
    existing_sources = {item.id for item in evidence}
    evidence.extend(item for item in reference_sources if item.id not in existing_sources)
    identities: list[DatasetIdentity] = []
    changes = {c.source_id: c for c in preview.changes}
    rows = {r.number: r for r in parsed.rows}
    transformed_rows = (
        {r.number: r for r in preview.transformed.rows} if preview.transformed else {}
    )
    for record in preview.records:
        change = changes[record.source_id]
        record_id = change.record_id or stable_id(dataset.id, record.source_id)
        identities.append(
            DatasetIdentity(
                dataset_id=dataset.id,
                source_id=record.source_id,
                record_id=record_id,
                revision_id=revision.id,
                record=record,
            )
        )
        if change.status == "unchanged":
            continue
        row = rows[record.row_number]
        content = json.dumps(row.values, ensure_ascii=False, sort_keys=True, allow_nan=False)
        source = Evidence(
            id=stable_id(revision.id, record.source_id, "source"),
            title=f"{dataset.name} · revision {revision.number} · {record.source_id}",
            kind="csv" if context.upload.format == "csv" else "text",
            content=content,
            occurred_at=revision.created_at[:10],
            entity_ids=[record_id]
            if dataset.kind == "object"
            else [
                endpoint for endpoint in (record.source_id_ref, record.target_id_ref) if endpoint
            ],
            sha256=sha256(content.encode()).hexdigest(),
            file_sha256=context.upload.source_sha256,
            locator=record.locator,
            data_source_id=data_source_id,
        )
        evidence.append(source)
        reference = SourceReference(
            evidence_id=source.id,
            version=source.version,
            sha256=source.sha256,
            locator=source.locator,
            quote=content[:1500],
        )
        generated = (
            transformed_evidence(
                source, without_fields(transformed_rows[row.number], withheld), revision
            ).model_copy(update={"data_source_id": data_source_id})
            if transformed_rows
            else None
        )
        generated_reference = None
        if generated:
            evidence.append(generated)
            generated_reference = SourceReference(
                evidence_id=generated.id,
                version=generated.version,
                sha256=generated.sha256,
                locator=generated.locator,
                quote=generated.content[:1500],
            )
        metadata: dict[str, JsonValue] = {
            "dataset_id": dataset.id,
            "revision_id": revision.id,
            "revision_number": revision.number,
            "source_id": record.source_id,
            "source_sha256": revision.source_sha256,
            "mapping_version": revision.mapping_version,
            "history_kind": "dataset_revision",
        }
        if dataset.kind == "object":
            if change.status == "new":
                display = context.mapping.display_name_field
                derived_name = preview.pipeline_run is not None and any(
                    d.field == display for d in preview.pipeline_run.derivations
                )
                objects.append(
                    ObjectRecord(
                        id=record_id,
                        name=record.name,
                        type_id=dataset.type_id,
                        type_version=type_version,
                        properties=record.properties,
                        source=None
                        if display in withheld
                        else generated_reference
                        if derived_name
                        else reference,
                    )
                )
            changed = {c.field for c in change.fields if c.after_present}
            inverse = {
                property_name: field for field, property_name in context.mapping.properties.items()
            }
            for name, value in record.properties.items():
                if change.status != "new" and name not in changed:
                    continue
                field = inverse[name]
                derivation = transformation_lineage(
                    field,
                    reference,
                    row.number,
                    revision,
                    preview,
                    reference_sources=reference_sources,
                )
                source_reference = (
                    generated_reference if derivation and generated_reference else reference
                )
                values = transformed_rows[row.number].values if derivation else row.values
                quote = (
                    json.dumps(field, ensure_ascii=False)
                    + ": "
                    + json.dumps(values[field], ensure_ascii=False, sort_keys=True, allow_nan=False)
                )
                assertions.append(
                    PropertyAssertion(
                        id=stable_id(revision.id, record.source_id, name),
                        object_id=record_id,
                        property_name=name,
                        value=value,
                        source=None
                        if field in withheld
                        else source_reference.model_copy(update={"quote": quote[:1500]}),
                        metadata={
                            **metadata,
                            "transformation": derivation.model_dump(
                                mode="json", exclude={"join"} if derivation.join is None else set()
                            ),
                        }
                        if derivation
                        else metadata,
                    )
                )
        elif change.status == "new" and record.source_id_ref and record.target_id_ref:
            links.append(
                LinkRecord(
                    id=record_id,
                    type_id=dataset.type_id,
                    type_version=type_version,
                    source_id=record.source_id_ref,
                    target_id=record.target_id_ref,
                    evidence_ids=[source.id],
                    source=reference,
                    metadata=metadata,
                    properties=record.properties,
                )
            )
    updated = workspace.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": workspace.meta.version + 1}),
            "evidence": evidence,
            "ontology": ontology.model_copy(
                update={"objects": objects, "assertions": assertions, "links": links}
            ),
        }
    )
    return updated, identities
