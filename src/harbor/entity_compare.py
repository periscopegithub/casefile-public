"""Compare 2-10 entities and an object's timeline, as the reader sees them (Task 18)."""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Final, Literal

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import graph_queries, object_comparison, object_sets, source_policy, type_store
from harbor.entity_detail_contracts import (
    CompareEntity,
    CompareMany,
    CompareManyRequest,
    ComparePair,
    ComparePath,
    CompareRow,
    CompareValue,
    Timeline,
    TimelineEntry,
)
from harbor.graph_contracts import AnalysisRequest
from harbor.object_comparison_contracts import ComparisonRequest
from harbor.ontology_contracts import (
    NAME_KEY,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    PropertyAssertion,
)
from harbor.ontology_rows import LinkRow, LinkTypeRow, ObjectRow, RecordVersionRow
from harbor.presentation import load_presentation, presentation_of, usable_keys
from harbor.source_policy import Visibility, displayed, reader_name_sql, source_labels

COMPARE_LIMIT: Final = "Compare 2 to 10 entities."
MIN_COMPARED: Final = 2
MAX_COMPARED: Final = 10
MAX_TIMELINE: Final = 500
PATH_HOPS: Final = 6
SOURCE_DATE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CompareCount(ValueError):
    pass


def check_count(ids: Sequence[str]) -> None:
    if not MIN_COMPARED <= len(ids) <= MAX_COMPARED or len(set(ids)) != len(ids):
        raise CompareCount(COMPARE_LIMIT)


def compared_keys(
    types: Sequence[str], definitions: Mapping[str, ObjectType | None]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """D-12: every type's column keys first, then every type's other properties, each listed
    once with the label of the first type that has it."""
    listed: set[str] = set()
    columns: list[tuple[str, str]] = []
    for type_id in types:
        definition = definitions.get(type_id)
        if definition is None:
            continue
        shown = presentation_of(definition)
        labels = {c.property: c.label for c in shown.columns}
        for key in usable_keys([c.property for c in shown.columns], definition):
            if key not in listed:
                listed.add(key)
                columns.append((key, labels[key]))
    extras: list[tuple[str, str]] = []
    for type_id in types:
        definition = definitions.get(type_id)
        if definition is None:
            continue
        for prop in definition.properties:
            if prop.name != NAME_KEY and prop.name not in listed:
                listed.add(prop.name)
                extras.append((prop.name, prop.label))
    return columns, extras


def own_keys(definition: ObjectType | None) -> frozenset[str]:
    """The keys an object of this type shows: its column keys ("name" only as a column) and
    every property its definition declares."""
    if definition is None:
        return frozenset()
    columns = usable_keys([c.property for c in presentation_of(definition).columns], definition)
    return frozenset(columns) | {p.name for p in definition.properties if p.name != NAME_KEY}


def shown_candidate(
    record: ObjectRecord,
    key: str,
    keys: frozenset[str],
    candidates: Sequence[PropertyAssertion],
    visibility: Visibility,
) -> PropertyAssertion | None:
    if key not in keys:
        return None
    found = displayed([c for c in candidates if c.property_name == key], record.pinned, visibility)
    return None if found is None or found.value is None else found


async def pair_of(
    session: AsyncSession, visibility: Visibility, left: str, right: str
) -> ComparePair:
    common = await object_comparison.compare_objects(
        session, visibility, ComparisonRequest(left_id=left, right_id=right)
    )
    analysis = await graph_queries.graph_analysis(
        session,
        AnalysisRequest(
            source_id=left, target_id=right, max_hops=PATH_HOPS, follow_direction=False
        ),
        visibility,
    )
    paths: list[ComparePath] = []
    if analysis.status == "found":
        named = await object_sets.get_objects(session, visibility, analysis.path_ids)
        paths.append(
            ComparePath(
                objects=[CompareEntity(id=r.id, type_id=r.type_id, name=r.name) for r in named],
                link_ids=analysis.edge_ids,
            )
        )
    return ComparePair(
        status=analysis.status,
        paths=paths,
        common_neighbours=[
            CompareEntity(id=n.id, type_id=n.type_id, name=n.name) for n in common.linked_to_both
        ],
        common_truncated=common.linked_truncated,
    )


async def comparison(session: AsyncSession, visibility: Visibility, ids: list[str]) -> CompareMany:
    records = await object_sets.get_objects(session, visibility, ids)
    if len(records) != len(ids):
        raise object_comparison.ObjectNotFound("Object not found")
    types = list(dict.fromkeys(r.type_id for r in records))
    definitions: dict[str, ObjectType | None] = {}
    for type_id in types:
        definition = await type_store.latest(session, "object", type_id)
        definitions[type_id] = definition if isinstance(definition, ObjectType) else None
    candidates = await source_policy.read_candidates(session, visibility, ids)
    columns, extras = compared_keys(types, definitions)
    keys = {type_id: own_keys(definition) for type_id, definition in definitions.items()}

    def shown_row(key: str) -> list[PropertyAssertion | None]:
        return [
            shown_candidate(r, key, keys[r.type_id], candidates.get(r.id, []), visibility)
            for r in records
        ]

    listed = [(key, label, shown_row(key)) for key, label in columns]
    for key, label in extras:
        shown = shown_row(key)
        if any(c is not None for c in shown):
            listed.append((key, label, shown))
    labels = await source_labels(
        session, {c.data_source_id for _, _, row in listed for c in row if c is not None}
    )
    rows = [
        CompareRow(
            property=key,
            label=label,
            values=[
                None
                if c is None
                else CompareValue(
                    object_id=r.id,
                    value=c.value,
                    source_label=labels.get(c.data_source_id, c.data_source_id),
                    source_date=None if c.source_date is None else c.source_date.isoformat(),
                )
                for r, c in zip(records, row, strict=True)
            ],
        )
        for key, label, row in listed
    ]
    return CompareMany(
        objects=[CompareEntity(id=r.id, type_id=r.type_id, name=r.name) for r in records],
        rows=rows,
        pair=await pair_of(session, visibility, ids[0], ids[1]) if len(ids) == 2 else None,
    )


async def compare_many(
    session: AsyncSession, visibility: Visibility, request: CompareManyRequest
) -> CompareMany:
    ids = list(request.object_ids)
    check_count(ids)
    await session.execute(text(f"SET LOCAL statement_timeout = '{object_sets.STATEMENT_TIMEOUT}'"))
    try:
        return await comparison(session, visibility, ids)
    except DBAPIError as error:
        if str(getattr(error.orig, "sqlstate", "")) == "57014":
            raise object_sets.ObjectQueryTimeout("Comparison took too long") from None
        raise


def link_date(link: LinkRecord, first_seen: datetime | None) -> str | None:
    stated = link.metadata.get("sourceDate")
    if isinstance(stated, str) and SOURCE_DATE.match(stated):
        try:
            return date.fromisoformat(stated).isoformat()
        except ValueError:
            pass
    if first_seen is None:
        return None
    return first_seen.astimezone(UTC).date().isoformat()


def link_direction(
    link: LinkRecord, object_id: str, directional: bool
) -> Literal["outgoing", "incoming", "undirected"]:
    if not directional:
        return "undirected"
    return "outgoing" if link.source_id == object_id else "incoming"


async def timeline(
    session: AsyncSession, visibility: Visibility, object_id: str
) -> Timeline | None:
    if "\x00" in object_id:
        return None
    seen = visibility.objects(select(ObjectRow.id).where(ObjectRow.id == object_id), ObjectRow)
    if await session.scalar(seen) is None:
        return None
    touching = select(LinkRow).where(
        or_(LinkRow.source_id == object_id, LinkRow.target_id == object_id)
    )
    links = [
        LinkRecord.model_validate(row.payload)
        for row in await session.scalars(visibility.links(touching, LinkRow))
    ]
    if not links:
        return Timeline(items=[], truncated=False)
    link_ids = [link.id for link in links]
    first_seen: dict[str, datetime] = {
        record_id: recorded
        for record_id, recorded in await session.execute(
            select(RecordVersionRow.record_id, func.min(RecordVersionRow.recorded_at))
            .where(RecordVersionRow.kind == "link", RecordVersionRow.record_id.in_(link_ids))
            .group_by(RecordVersionRow.record_id)
        )
    }
    versions: dict[tuple[str, int], LinkType] = {}
    for payload in await session.scalars(
        select(LinkTypeRow.payload).where(LinkTypeRow.id.in_({link.type_id for link in links}))
    ):
        kind = LinkType.model_validate(payload)
        versions[(kind.id, kind.version)] = kind
    latest: dict[str, LinkType] = {}
    for kind in sorted(versions.values(), key=lambda k: k.version):
        latest[kind.id] = kind
    ends = {link.target_id if link.source_id == object_id else link.source_id for link in links}
    far: dict[str, CompareEntity] = {
        end_id: CompareEntity(id=end_id, type_id=type_id, name=name)
        for end_id, type_id, name in await session.execute(
            select(
                ObjectRow.id, ObjectRow.type_id, reader_name_sql(ObjectRow, visibility.readable)
            ).where(ObjectRow.id.in_(ends))
        )
    }
    labels = await source_labels(session, {link.data_source_id for link in links})
    shown = load_presentation().link_types
    entries: list[TimelineEntry] = []
    for link in links:
        version = versions.get((link.type_id, link.type_version))
        configured = shown.get(link.type_id)
        fallback = latest.get(link.type_id)
        end = link.target_id if link.source_id == object_id else link.source_id
        if end not in far:
            continue
        entries.append(
            TimelineEntry(
                link_id=link.id,
                type_id=link.type_id,
                label=configured.label
                if configured is not None
                else (fallback.label if fallback is not None else link.type_id),
                direction=link_direction(
                    link, object_id, version is not None and version.directional
                ),
                other=far[end],
                date=link_date(link, first_seen.get(link.id)),
                source_label=labels.get(link.data_source_id, link.data_source_id),
            )
        )
    entries.sort(key=lambda e: e.link_id)
    entries.sort(key=lambda e: e.date or "", reverse=True)
    return Timeline(items=entries[:MAX_TIMELINE], truncated=len(entries) > MAX_TIMELINE)
