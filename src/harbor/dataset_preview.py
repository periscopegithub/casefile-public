import json
from dataclasses import dataclass
from hashlib import sha256
from typing import assert_never

from harbor.dataset_contracts import (
    Dataset,
    DatasetIdentity,
    DatasetRevision,
    DatasetUpload,
    FieldChange,
    MappedRecord,
    MappingVersion,
    ParsedUpload,
    PreviewResult,
    RecordChange,
    SourceRow,
    ValidationIssue,
)
from harbor.dataset_mapping import checked_value, validate_fields, validate_mapping
from harbor.dataset_parser import DatasetError
from harbor.join_contracts import JoinStep, ReferenceSnapshot
from harbor.ontology import effective
from harbor.ontology_contracts import (
    CARDINALITY_LIMITS,
    EndpointPair,
    LinkType,
    ObjectType,
    OntologySnapshot,
    PropertyValue,
)
from harbor.pipeline_contracts import PipelineVersion
from harbor.quality_contracts import QualityPolicyVersion


@dataclass(frozen=True, slots=True)
class PreviewContext:
    dataset: Dataset
    upload: DatasetUpload
    mapping: MappingVersion
    ontology: OntologySnapshot
    identities: list[DatasetIdentity]
    pipeline: PipelineVersion | None = None
    reference: ReferenceSnapshot | None = None
    quality_policy: QualityPolicyVersion | None = None
    type_version: int | None = None


def historical_version(revision: DatasetRevision, dataset: Dataset) -> int:
    """The type version a revision's preview used; revisions made before schema 20 used the pin."""
    return revision.type_version or dataset.type_version


def object_definition(context: PreviewContext) -> ObjectType | None:
    types = context.ontology.object_types
    if context.type_version is None:
        return effective(types, context.dataset.type_id)
    wanted = (context.dataset.type_id, context.type_version)
    return next((t for t in types if (t.id, t.version) == wanted), None)


def link_definition(context: PreviewContext) -> LinkType | None:
    types = context.ontology.link_types
    if context.type_version is None:
        return effective(types, context.dataset.type_id)
    wanted = (context.dataset.type_id, context.type_version)
    return next((t for t in types if (t.id, t.version) == wanted), None)


def identifier(row: SourceRow, field: str) -> str:
    value = row.values.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise DatasetError(
            f"{field} requires a nonblank string identifier (maximum 500 characters)"
        )
    return value


def map_record(
    context: PreviewContext, row: SourceRow, *, typed_fields: frozenset[str] = frozenset()
) -> MappedRecord:
    recipe, dataset = context.mapping, context.dataset
    source_id = identifier(row, recipe.source_id_field)
    properties: dict[str, PropertyValue] = {}
    name = source_id
    source_ref = target_ref = None
    match dataset.kind:
        case "object":
            name = identifier(row, recipe.display_name_field or "")
            definition = object_definition(context)
            if definition is None:
                raise DatasetError("Unknown object type version")
            definitions = {p.name: p for p in definition.properties}
            for field, property_name in recipe.properties.items():
                if field in row.values:
                    properties[property_name] = checked_value(
                        row.values[field],
                        definitions[property_name],
                        "json" if field in typed_fields else context.upload.format,
                        context.ontology,
                    )
        case "relationship":
            endpoints: list[str] = []
            for endpoint in (recipe.source, recipe.target):
                if endpoint is None:
                    raise DatasetError("Endpoint mapping is required")
                reference = identifier(row, endpoint.field)
                identity = next(
                    (
                        i
                        for i in context.identities
                        if i.dataset_id == endpoint.dataset_id and i.source_id == reference
                    ),
                    None,
                )
                if identity is None:
                    raise DatasetError(
                        f"Unresolved approved endpoint: {endpoint.field}={reference}"
                    )
                endpoints.append(identity.record_id)
            source_ref, target_ref = endpoints
            objects = {o.id: o for o in context.ontology.objects}
            if source_ref not in objects or target_ref not in objects:
                raise DatasetError("Endpoints must reference approved object datasets")
            link_type = link_definition(context)
            if link_type is None:
                raise DatasetError("Unknown relationship type version")
            pair = EndpointPair(
                source=objects[source_ref].type_id, target=objects[target_ref].type_id
            )
            if pair not in link_type.allowed_pairs:
                raise DatasetError("Endpoint direction/types are not permitted by the link type")
            definitions = {p.name: p for p in link_type.properties}
            for field, property_name in recipe.properties.items():
                if field in row.values:
                    properties[property_name] = checked_value(
                        row.values[field],
                        definitions[property_name],
                        "json" if field in typed_fields else context.upload.format,
                        context.ontology,
                    )
        case unreachable:
            assert_never(unreachable)
    return MappedRecord(
        source_id=source_id,
        name=name,
        properties=properties,
        source_id_ref=source_ref,
        target_id_ref=target_ref,
        locator=row.locator,
        row_number=row.number,
    )


def changed_fields(previous: MappedRecord, current: MappedRecord) -> list[FieldChange]:
    before: dict[str, PropertyValue] = {"$display_name": previous.name, **previous.properties}
    after: dict[str, PropertyValue] = {"$display_name": current.name, **current.properties}
    return [
        FieldChange(
            field=key,
            before_present=key in before,
            before=before.get(key),
            after_present=key in after,
            after=after.get(key),
        )
        for key in sorted(before.keys() | after.keys())
        if key not in before
        or key not in after
        or json.dumps(before[key], sort_keys=True) != json.dumps(after[key], sort_keys=True)
    ]


@dataclass
class Claims:
    """Endpoints already taken under a limited cardinality, keyed by side and object id."""

    limits: frozenset[str]
    held: dict[tuple[str, str], str]


def claimed_ends(context: PreviewContext) -> Claims | None:
    if context.dataset.kind != "relationship":
        return None
    link_type = link_definition(context)
    if link_type is None or not CARDINALITY_LIMITS[link_type.cardinality]:
        return None
    held: dict[tuple[str, str], str] = {}
    for link in context.ontology.links:
        if link.type_id == link_type.id:
            held[("target", link.target_id)] = link.id
            held[("source", link.source_id)] = link.id
    return Claims(CARDINALITY_LIMITS[link_type.cardinality], held)


def claim(context: PreviewContext, claims: Claims | None, record: MappedRecord) -> None:
    from harbor.dataset_apply import stable_id

    if claims is None or record.source_id_ref is None or record.target_id_ref is None:
        return
    owner = stable_id(context.dataset.id, record.source_id)
    for side, other, end, message in [
        ("target", "source", record.target_id_ref, "This link type allows one source per target"),
        ("source", "target", record.source_id_ref, "This link type allows one target per source"),
    ]:
        if other not in claims.limits:
            continue
        holder = claims.held.get((side, end))
        if holder is not None and holder != owner:
            raise DatasetError(message)
        claims.held[(side, end)] = owner


def build_preview(context: PreviewContext, parsed: ParsedUpload) -> PreviewResult:
    from harbor.pipeline_engine import transform_upload

    errors: list[ValidationIssue] = []
    original = parsed
    transformation = None
    try:
        validate_mapping(context.dataset, context.mapping, context.ontology)
        if context.pipeline is not None:
            if context.dataset.kind != "object" and any(
                isinstance(step, JoinStep) for step in context.pipeline.steps
            ):
                raise DatasetError("Join pipelines require an object target dataset")
            transformation = transform_upload(
                parsed, context.mapping, context.pipeline, reference=context.reference
            )
            parsed = transformation.parsed
        validate_fields(
            context.mapping,
            parsed.fields,
            transformation.consumed_fields if transformation else frozenset(),
        )
    except DatasetError as exc:
        result = PreviewResult(errors=[ValidationIssue(message=str(exc))], counts={"errors": 1})
        return attach_quality(context, result, original)
    prior = {i.source_id: i for i in context.identities if i.dataset_id == context.dataset.id}
    claimed = claimed_ends(context)
    seen: set[str] = set()
    records: list[MappedRecord] = []
    changes: list[RecordChange] = []
    for row in parsed.rows:
        try:
            joined = transformation.run.join if transformation else None
            current = map_record(
                context,
                row,
                typed_fields=frozenset(joined.derived_fields) if joined else frozenset(),
            )
            if current.source_id in seen:
                raise DatasetError("Duplicate source identifier")
            seen.add(current.source_id)
            previous = prior.get(current.source_id)
            if previous and (
                previous.record.source_id_ref != current.source_id_ref
                or previous.record.target_id_ref != current.target_id_ref
            ):
                raise DatasetError(
                    "Existing relationship endpoints cannot change; use a new source ID"
                )
            claim(context, claimed, current)
            fields = changed_fields(previous.record, current) if previous else []
            changes.append(
                RecordChange(
                    source_id=current.source_id,
                    record_id=previous.record_id if previous else None,
                    status=("changed" if fields else "unchanged") if previous else "new",
                    fields=fields,
                )
            )
            records.append(current)
        except DatasetError as exc:
            errors.append(ValidationIssue(row=row.number, message=str(exc)))
    changes.extend(
        RecordChange(source_id=source_id, record_id=item.record_id, status="missing")
        for source_id, item in sorted(prior.items())
        if source_id not in seen
    )
    counts = {
        name: sum(c.status == name for c in changes)
        for name in ("new", "unchanged", "changed", "missing")
    }
    counts["errors"] = len(errors)
    result = PreviewResult(
        counts=counts,
        changes=changes,
        errors=errors,
        records=records,
        pipeline_run=transformation.run if transformation else None,
        transformed=parsed if transformation else None,
    )
    return attach_quality(context, result, original)


def attach_quality(
    context: PreviewContext, result: PreviewResult, original: ParsedUpload
) -> PreviewResult:
    from harbor.quality_engine import evaluate_quality

    if context.quality_policy is None:
        return result
    return result.model_copy(
        update={"quality_report": evaluate_quality(context.quality_policy, result, original)}
    )


def preview_digest(context: PreviewContext, result: PreviewResult, expected_version: int) -> str:
    preview = result.model_dump(mode="json")
    if result.quality_report is None:
        preview.pop("quality_report", None)
    if result.pipeline_run is not None and result.pipeline_run.join is None:
        preview["pipeline_run"] = result.pipeline_run.model_dump(mode="json", exclude={"join"})
    if context.pipeline is None:
        preview.pop("pipeline_run", None)
        preview.pop("transformed", None)
    inputs = {
        "source_sha256": context.upload.source_sha256,
        "mapping": context.mapping.model_dump(mode="json"),
        "dataset": context.dataset.model_dump(mode="json"),
        "expected_version": expected_version,
        "preview": preview,
    }
    if context.pipeline:
        inputs["pipeline"] = context.pipeline.model_dump(mode="json")
    if context.reference:
        inputs["reference_manifest"] = context.reference.manifest.model_dump(mode="json")
    if context.quality_policy:
        inputs["quality_policy"] = context.quality_policy.model_dump(mode="json")
    payload = json.dumps(
        inputs,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(payload.encode()).hexdigest()
