from dataclasses import dataclass
from hashlib import sha256
from typing import Final

from harbor.ontograph_seed_records import (
    attribute_candidate,
    base_candidates,
    link_record,
    name_copies,
    object_record,
    row_evidence,
    snapshot_evidence,
    text_evidence,
)
from harbor.ontograph_seed_schema import (
    TABLE_MAP,
    AttributeFields,
    EdgeFields,
    SeedMappingError,
    field_text,
    link_type,
    mapped_type,
    object_types,
)
from harbor.ontograph_seed_source import SEED_SOURCE_IDS, SEED_SOURCES, SourceSnapshot
from harbor.ontology import validate_snapshot
from harbor.ontology_contracts import LinkRecord, ObjectRecord, OntologySnapshot, PropertyAssertion
from harbor.schemas import Workspace, WorkspaceMeta

__all__ = ["DATASET", "MAPPING_VERSION", "Seed", "SeedCounts", "build_seed"]

MAPPING_VERSION: Final = "ontograph-seed-v1"
DATASET: Final = "ontograph-seed"
SEED_TITLE: Final = "Operation Jade Dragon (synthetic)"
SEED_DESCRIPTION: Final = (
    "Synthetic seed export of old Ontograph. Every value keeps its data source."
)
_REGISTRY_TABLES: Final = frozenset({"attribute_values", "Edge", "edge_type_definitions"})


@dataclass(frozen=True, slots=True)
class SeedCounts:
    objects: int
    links: int
    values: int
    candidates: int
    evidence: int
    sources: int

    def line(self) -> str:
        return (
            f"objects {self.objects}, links {self.links}, values {self.values} sourced, "
            f"evidence {self.evidence}, sources {self.sources}"
        )


@dataclass(frozen=True, slots=True)
class Seed:
    workspace: Workspace
    counts: SeedCounts


def build_seed(snapshot: SourceSnapshot) -> Seed:
    """Map the seed export to a validated workspace without I/O or reviewed facts."""
    identifiers = [field_text(row, "id") for row in snapshot.rows]
    if len(set(identifiers)) != len(identifiers):
        raise SeedMappingError("Duplicate source identifier", "snapshot")
    if sha256(snapshot.raw_sql.encode()).hexdigest() != snapshot.sha256:
        raise SeedMappingError("Snapshot hash mismatch", "snapshot")
    for row in snapshot.rows:
        if row.table not in TABLE_MAP and row.table not in _REGISTRY_TABLES:
            raise SeedMappingError("Unknown source table", row.table)
    evidence = {field_text(row, "id"): row_evidence(row) for row in snapshot.rows}
    owners = {field_text(row, "id"): row for row in snapshot.rows if row.table in TABLE_MAP}
    types = [link_type(row) for row in snapshot.rows if row.table == "edge_type_definitions"]
    by_label = {definition.label: definition for definition in types}
    if len(by_label) != len(types):
        raise SeedMappingError("Duplicate link registry label", "snapshot")
    attributes: dict[str, list[PropertyAssertion]] = {identifier: [] for identifier in owners}
    for row in snapshot.rows:
        if row.table != "attribute_values":
            continue
        fields = AttributeFields.model_validate(row.values)
        owner = owners.get(fields.entityId)
        type_id = mapped_type(fields.entityType)
        if owner is None or TABLE_MAP[owner.table] != type_id:
            raise SeedMappingError("Assertion owner or claimed type mismatch", fields.id)
        attributes[fields.entityId].append(attribute_candidate(row, evidence[fields.id], type_id))
    objects: dict[str, ObjectRecord] = {}
    candidates: list[PropertyAssertion] = []
    for identifier, row in owners.items():
        given = attributes[identifier]
        values = [*given, *base_candidates(row, evidence[identifier], given)]
        values += name_copies(TABLE_MAP[row.table], identifier, values, row, evidence[identifier])
        objects[identifier] = object_record(row, evidence[identifier], values)
        candidates += values
    links: list[LinkRecord] = []
    neighbors = {identifier: {identifier} for identifier in objects}
    for row in snapshot.rows:
        if row.table != "Edge":
            continue
        edge = EdgeFields.model_validate(row.values)
        definition = by_label.get(edge.label)
        if definition is None:
            raise SeedMappingError("Unknown link registry label", edge.id)
        for endpoint_id, claimed in (
            (edge.sourceId, edge.sourceType),
            (edge.targetId, edge.targetType),
        ):
            endpoint = objects.get(endpoint_id)
            if endpoint is None or endpoint.type_id != mapped_type(claimed):
                raise SeedMappingError("Link endpoint or claimed type mismatch", edge.id)
        links.append(link_record(row, evidence[edge.id], definition))
        neighbors[edge.sourceId].add(edge.targetId)
        neighbors[edge.targetId].add(edge.sourceId)
    for identifier in objects:
        evidence[identifier] = evidence[identifier].model_copy(update={"entity_ids": [identifier]})
    for candidate in (c for values in attributes.values() for c in values):
        evidence[candidate.id] = evidence[candidate.id].model_copy(
            update={"entity_ids": [candidate.object_id]}
        )
    for link in links:
        evidence[link.id] = evidence[link.id].model_copy(
            update={"entity_ids": list(dict.fromkeys([link.source_id, link.target_id]))}
        )
    ontology = OntologySnapshot(
        object_types=object_types(),
        link_types=types,
        objects=list(objects.values()),
        assertions=sorted(candidates, key=lambda c: c.id),
        links=links,
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title=SEED_TITLE, description=SEED_DESCRIPTION),
        evidence=[
            snapshot_evidence(snapshot),
            *evidence.values(),
            *(
                text_evidence(row, sorted(neighbors[field_text(row, "id")]))
                for row in snapshot.rows
                if row.table == "texts"
            ),
        ],
        hypotheses=[],
        ontology=ontology,
    )
    validate_snapshot(ontology, workspace)
    for sourced in (*ontology.assertions, *ontology.links, *workspace.evidence):
        if sourced.data_source_id not in SEED_SOURCE_IDS:
            raise SeedMappingError("Unknown data source", sourced.data_source_id)
    counts = SeedCounts(
        objects=len(ontology.objects),
        links=len(links),
        values=sum(len(values) for values in attributes.values()),
        candidates=len(ontology.assertions),
        evidence=len(workspace.evidence),
        sources=len(SEED_SOURCES),
    )
    return Seed(workspace=workspace, counts=counts)
