from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import Select, String, and_, bindparam, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import review_queue, type_store
from harbor.auth import Member
from harbor.entity_contracts import (
    DashboardKpis,
    EntityCell,
    EntityHit,
    EntityPage,
    EntityQuery,
    EntityRow,
    EntitySearch,
    TypeCount,
)
from harbor.ontology_contracts import ObjectRecord, ObjectType, PropertyAssertion
from harbor.ontology_rows import AssertionRow, LinkRow, ObjectRow
from harbor.presentation import presentation_for, presentation_of, usable_keys
from harbor.source_policy import (
    Visibility,
    needs_candidates,
    project_object,
    reader_match_sql,
    reader_name_sql,
    reader_sort_sql,
    source_labels,
)

UNKNOWN_TYPE: Final = "Unknown entity type."
UNSORTABLE: Final = "You can't sort by that column."
PER_TYPE: Final = 5
SEARCH_TOTAL: Final = 40


class UnknownEntityType(LookupError):
    def __init__(self) -> None:
        super().__init__(UNKNOWN_TYPE)


class UnsortableColumn(ValueError):
    def __init__(self) -> None:
        super().__init__(UNSORTABLE)


@dataclass(frozen=True, slots=True)
class RankedHit:
    id: str
    type_id: str
    name: str
    rank: int


def take_hits(hits: Sequence[RankedHit], type_order: Sequence[str]) -> list[EntityHit]:
    position = {type_id: index for index, type_id in enumerate(type_order)}
    kept = [h for h in hits if h.rank <= PER_TYPE and h.type_id in position]
    kept.sort(key=lambda h: (position[h.type_id], h.rank))
    return [EntityHit(id=h.id, type_id=h.type_id, name=h.name) for h in kept[:SEARCH_TOTAL]]


async def projected_records(
    session: AsyncSession, visibility: Visibility, records: list[ObjectRecord]
) -> list[ObjectRecord]:
    if visibility.readable is None:
        return records
    keyed: dict[str, list[PropertyAssertion]] = {}
    wanted = {r.id for r in records if needs_candidates(r, visibility)}
    if wanted:
        payloads = await session.scalars(
            visibility.assertions(
                select(AssertionRow.payload).where(AssertionRow.object_id.in_(wanted)),
                AssertionRow,
            )
        )
        for payload in payloads:
            candidate = PropertyAssertion.model_validate(payload)
            keyed.setdefault(candidate.object_id, []).append(candidate)
    shown = (
        project_object(r, keyed.get(r.id, []), visibility, evidence=frozenset()) for r in records
    )
    return [r for r in shown if r is not None]


def shown_cells(record: ObjectRecord, columns: Sequence[str]) -> dict[str, tuple[Any, str]]:
    cells: dict[str, tuple[Any, str]] = {}
    for key in columns:
        if key == "name":
            cells[key] = (record.name, record.name_source_id)
        elif record.properties.get(key) is not None:
            cells[key] = (record.properties[key], record.property_sources.get(key, ""))
    return cells


async def query_entities(
    session: AsyncSession, visibility: Visibility, request: EntityQuery
) -> EntityPage:
    definition = await type_store.latest(session, "object", request.type_id)
    if not isinstance(definition, ObjectType):
        raise UnknownEntityType
    shown = presentation_of(definition)
    columns = usable_keys([c.property for c in shown.columns], definition)
    sortable = {c.property for c in shown.columns if c.sortable} & set(columns)
    fields = usable_keys(shown.search_fields, definition)
    declared = {p.name for p in definition.properties}
    if request.sort is not None and request.sort not in sortable:
        raise UnsortableColumn
    readable = visibility.readable

    def filtered(statement: Select[Any]) -> Select[Any]:
        statement = statement.where(ObjectRow.type_id == request.type_id)
        if q := request.q.strip():
            statement = statement.where(reader_match_sql(ObjectRow, fields, q, readable))
        return visibility.objects(statement, ObjectRow)

    name = reader_name_sql(ObjectRow, readable)
    if request.sort is None:
        order = (name.asc(), ObjectRow.id.asc())
    elif request.sort == "name":
        named = name.asc() if request.order == "asc" else name.desc()
        order = (named, ObjectRow.id.asc())
    else:
        key = reader_sort_sql(ObjectRow, request.sort, readable, declared=declared)
        keyed = key.asc() if request.order == "asc" else key.desc()
        order = (keyed.nulls_last(), name.asc(), ObjectRow.id.asc())
    page = (
        filtered(select(ObjectRow, func.count().over().label("total")))
        .order_by(*order)
        .offset((request.page - 1) * request.per_page)
        .limit(request.per_page)
    )
    rows = (await session.execute(page)).all()
    if rows:
        total = int(rows[0].total)
    elif request.page > 1:
        counted = filtered(select(ObjectRow.id)).subquery()
        total = await session.scalar(select(func.count()).select_from(counted)) or 0
    else:
        total = 0
    records = [ObjectRecord.model_validate(row[0].payload) for row in rows]
    records = await projected_records(session, visibility, records)
    cells = {r.id: shown_cells(r, columns) for r in records}
    labels = await source_labels(
        session, {source for found in cells.values() for _, source in found.values()}
    )
    items = [
        EntityRow(
            id=r.id,
            type_id=r.type_id,
            name=r.name,
            cells={
                key: EntityCell(value=value, source_label=labels.get(source, source))
                for key, (value, source) in cells[r.id].items()
            },
        )
        for r in records
    ]
    return EntityPage(items=items, total=total, page=request.page, per_page=request.per_page)


async def search_entities(session: AsyncSession, visibility: Visibility, q: str) -> EntitySearch:
    q = q.strip()
    if not q:
        return EntitySearch(items=[])
    registry = await type_store.load_registry(session)
    order = list(presentation_for(registry).object_types)
    usable: list[tuple[str, list[str]]] = []
    for entry in registry.object_types:
        if isinstance(entry.definition, ObjectType):
            keys = usable_keys(presentation_of(entry.definition).search_fields, entry.definition)
            if keys:
                usable.append((entry.id, keys))
    if not usable:
        return EntitySearch(items=[])
    readable = visibility.readable
    name = reader_name_sql(ObjectRow, readable)
    ranked = select(
        ObjectRow.id,
        ObjectRow.type_id,
        name.label("name"),
        func.row_number()
        .over(partition_by=ObjectRow.type_id, order_by=(name, ObjectRow.id))
        .label("rank"),
    ).where(
        or_(
            *[
                and_(
                    ObjectRow.type_id == bindparam(None, type_id, type_=String),
                    reader_match_sql(ObjectRow, keys, q, readable),
                )
                for type_id, keys in usable
            ]
        )
    )
    inner = visibility.objects(ranked, ObjectRow).subquery()
    rows = await session.execute(
        select(inner.c.id, inner.c.type_id, inner.c.name, inner.c.rank).where(
            inner.c.rank <= PER_TYPE
        )
    )
    hits = [RankedHit(id=i, type_id=t, name=n, rank=r) for i, t, n, r in rows.tuples()]
    return EntitySearch(items=take_hits(hits, order))


async def dashboard_kpis(
    session: AsyncSession, visibility: Visibility, user: Member
) -> DashboardKpis:
    registry = await type_store.load_registry(session)
    shown = presentation_for(registry)
    grouped = await session.execute(
        visibility.objects(
            select(ObjectRow.type_id, func.count()).group_by(ObjectRow.type_id), ObjectRow
        )
    )
    counts: dict[str, int] = dict(grouped.tuples().all())
    links = await session.scalar(
        visibility.links(select(func.count()).select_from(LinkRow), LinkRow)
    )
    awaiting = await review_queue.queue_items(session, user, "awaiting")
    return DashboardKpis(
        types=[
            TypeCount(type_id=t, label=p.label, count=counts.get(t, 0))
            for t, p in shown.object_types.items()
        ],
        links=links or 0,
        awaiting_my_approval=len(awaiting),
    )
