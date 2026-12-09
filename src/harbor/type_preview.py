import json
from collections import Counter, defaultdict

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from harbor import action_store
from harbor.action_contracts import CreateLinkEdit, CreateObjectEdit
from harbor.auth import Identity
from harbor.dataset_contracts import Dataset
from harbor.dataset_rows import DatasetRow
from harbor.object_set_rows import SavedObjectSetRow
from harbor.ontology_contracts import (
    CARDINALITY_LIMITS,
    Classification,
    EndpointPair,
    LinkType,
    ObjectType,
    OntologyContract,
    TypeChange,
)
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.schemas import Proposal, Workspace
from harbor.source_policy import Visibility, read_objects, reader_name_sql
from harbor.type_violations import Violation, definitions, property_violations
from harbor.viewer_workspace import lineage, shown_proposal

SAMPLE = 20


class PreviewRecord(OntologyContract):
    id: str
    name: str


class RuleImpact(OntologyContract):
    rule: str
    count: int
    records: list[PreviewRecord] = Field(default_factory=list)


class References(OntologyContract):
    action_types: list[str] = Field(default_factory=list)
    datasets: list[str] = Field(default_factory=list)
    saved_sets: list[str] = Field(default_factory=list)


class TypePreview(OntologyContract):
    classification: Classification
    records_to_migrate: int
    records_flagged: int
    violations: list[RuleImpact]
    stale_proposals: list[str]
    references: References


def changed_properties(change: TypeChange) -> set[str]:
    after = change.after
    before = change.before
    if not isinstance(after, ObjectType | LinkType):
        return set()
    old = (
        {p.name: p for p in before.properties} if isinstance(before, ObjectType | LinkType) else {}
    )
    return {p.name for p in after.properties if old.get(p.name) != p}


async def object_impact(
    session: AsyncSession, definition: ObjectType, visibility: Visibility
) -> tuple[int, list[Violation], dict[str, str], set[str]]:
    _, _, value_types = await definitions(session)
    if visibility.readable is None:
        rows = await session.execute(
            visibility.objects(
                select(ObjectRow.id, ObjectRow.name, ObjectRow.payload["properties"]).where(
                    ObjectRow.type_id == definition.id
                )
            )
        )
        seen = list(rows.tuples())
    else:
        # Names and values as this reader sees them, so no count or sample reveals another's.
        records = await read_objects(
            session,
            visibility,
            visibility.objects(select(ObjectRow).where(ObjectRow.type_id == definition.id)),
        )
        seen = [(r.id, r.name, r.properties) for r in records]
    found: list[Violation] = []
    names: dict[str, str] = {}
    for record_id, name, values in seen:
        names[record_id] = name
        found += property_violations(
            "object", record_id, definition.properties, values, value_types
        )
    return len(names), found, names, set(names)


async def link_impact(
    session: AsyncSession, definition: LinkType, visibility: Visibility
) -> tuple[int, list[Violation], dict[str, str], set[str]]:
    _, _, value_types = await definitions(session)
    source, target = aliased(ObjectRow), aliased(ObjectRow)
    statement = (
        select(
            LinkRow.id,
            LinkRow.payload["properties"],
            LinkRow.source_id,
            LinkRow.target_id,
            source.type_id,
            target.type_id,
            reader_name_sql(source, visibility.readable),
            reader_name_sql(target, visibility.readable),
        )
        .join(source, source.id == LinkRow.source_id)
        .join(target, target.id == LinkRow.target_id)
        .where(LinkRow.type_id == definition.id)
    )
    rows = (await session.execute(visibility.links(statement))).tuples().all()
    sides: Counter[tuple[str, str]] = Counter()
    for _, _, source_id, target_id, *_rest in rows:
        sides[("target", target_id)] += 1
        sides[("source", source_id)] += 1
    limits = CARDINALITY_LIMITS[definition.cardinality]
    found: list[Violation] = []
    names: dict[str, str] = {}
    for link_id, values, source_id, target_id, source_type, target_type, from_name, to_name in rows:
        names[link_id] = f"{from_name} → {to_name}"
        found += property_violations("link", link_id, definition.properties, values, value_types)
        if EndpointPair(source=source_type, target=target_type) not in definition.allowed_pairs:
            found.append(("link", link_id, "_link", "pair", {}))
        if ("source" in limits and sides[("target", target_id)] > 1) or (
            "target" in limits and sides[("source", source_id)] > 1
        ):
            found.append(("link", link_id, "_link", "cardinality", {}))
    return len(names), found, names, set(names)


async def references(session: AsyncSession, user_id: str, change: TypeChange) -> References:
    type_id = change.type_id
    changed = changed_properties(change)
    actions: list[str] = []
    for entry in await action_store.list_types(session, drafts=False):
        definition = entry.definition
        named = any(
            type_id in p.object_types or type_id in p.link_types for p in definition.parameters
        ) or any(
            isinstance(edit, CreateObjectEdit | CreateLinkEdit) and edit.type == type_id
            for edit in definition.edits
        )
        if named and not entry.builtin:
            actions.append(definition.id)
    datasets = sorted(
        dataset.id
        for row in await session.scalars(select(DatasetRow))
        if (dataset := Dataset.model_validate_json(row.payload_json)).type_id == type_id
    )
    saved = sorted(
        row.name
        for row in await session.scalars(
            select(SavedObjectSetRow).where(SavedObjectSetRow.user_id == user_id)
        )
        if any(f'"{name}"' in json.dumps(row.payload) for name in changed)
    )
    return References(action_types=sorted(actions), datasets=datasets, saved_sets=saved)


def targets(proposal: Proposal) -> set[str]:
    retired = proposal.changes.retire if proposal.changes else []
    return {proposal.target_id, proposal.other_id, *(link.id for link in retired)}


async def preview(
    session: AsyncSession,
    workspace: Workspace,
    change: TypeChange,
    visibility: Visibility,
    user_id: str,
) -> TypePreview:
    count, found, names, ids = 0, [], {}, set()
    definition = change.after
    if change.subject == "status" or change.base_version == 0:
        definition = None
    if isinstance(definition, ObjectType):
        count, found, names, ids = await object_impact(session, definition, visibility)
    elif isinstance(definition, LinkType):
        count, found, names, ids = await link_impact(session, definition, visibility)
    by_rule: dict[str, set[str]] = defaultdict(set)
    for _, record_id, _, rule, _ in found:
        by_rule[rule].add(record_id)
    impacts = [
        RuleImpact(
            rule=rule,
            count=len(records),
            records=[PreviewRecord(id=i, name=names[i]) for i in sorted(records)[:SAMPLE]],
        )
        for rule, records in sorted(by_rule.items())
    ]
    seen = await lineage(session, visibility, Identity(id=user_id))
    shown = (shown_proposal(p, seen) for p in workspace.proposals if p.status == "pending")
    stale = sorted(
        p.id
        for p in shown
        if p is not None
        and ids
        & {p.target_id, p.other_id, *(link.id for link in (p.changes.retire if p.changes else []))}
    )
    return TypePreview(
        classification=change.classification,
        records_to_migrate=count,
        records_flagged=len({record_id for _, record_id, _, _, _ in found}),
        violations=impacts,
        stale_proposals=stale,
        references=await references(session, user_id, change),
    )
