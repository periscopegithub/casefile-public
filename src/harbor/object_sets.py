import base64
import binascii
import hashlib
import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
    ColumnElement,
    Numeric,
    Select,
    String,
    and_,
    bindparam,
    case,
    cast,
    except_,
    exists,
    func,
    intersect,
    literal,
    literal_column,
    not_,
    or_,
    select,
    text,
    tuple_,
    union,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from harbor.action_contracts import DefinitionError
from harbor.object_set_contracts import (
    AroundSet,
    BaseSet,
    CombinedSet,
    LinkedTo,
    ObjectQuery,
    ObjectQueryPage,
    PropertyFilter,
    property_kind,
    validate_object_set,
)
from harbor.ontology_contracts import (
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    PropertyAssertion,
    PropertyKind,
)
from harbor.ontology_rows import LinkRow, LinkTypeRow, ObjectRow, ObjectTypeRow
from harbor.source_policy import (
    Visibility,
    read_candidates,
    read_links,
    read_objects,
    reader_name_sql,
    reader_value_sql,
)
from harbor.type_rows import ViolationRow
from harbor.type_violations import readable_primary

__all__ = [
    "DefinitionError",
    "InvalidCursor",
    "ObjectQueryDataError",
    "ObjectQueryTimeout",
    "query",
    "type_maps",
]

STATEMENT_TIMEOUT: Final = "5s"
TIMESTAMP_FORM: Final = (
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?"
    r"(Z|[+-](0\d|1[0-5])(:?[0-5]\d)?)$"
)
Node = BaseSet | AroundSet | CombinedSet


class InvalidCursor(ValueError):
    pass


class ObjectQueryTimeout(RuntimeError):
    pass


class ObjectQueryDataError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class TypeMaps:
    # Each type's latest version plus any older version objects still use; a property that
    # only retired versions declared no longer validates.
    object_types: dict[tuple[str, int], ObjectType]
    link_versions: tuple[LinkType, ...]

    @property
    def link_types(self) -> dict[str, LinkType]:
        return {t.id: t for t in self.link_versions}

    @property
    def latest_object_types(self) -> dict[str, ObjectType]:
        return {type_id: t for (type_id, _), t in sorted(self.object_types.items())}


async def type_maps(session: AsyncSession) -> TypeMaps:
    latest = select(ObjectTypeRow.id, func.max(ObjectTypeRow.version)).group_by(ObjectTypeRow.id)
    in_use = select(ObjectRow.type_id, ObjectRow.type_version).distinct()
    live = union(latest, in_use).subquery()
    object_types = await session.scalars(
        select(ObjectTypeRow)
        .where(
            tuple_(ObjectTypeRow.id, ObjectTypeRow.version).in_(select(live.c[0], live.c[1])),
        )
        .order_by(ObjectTypeRow.id, ObjectTypeRow.version)
    )
    link_types = await session.scalars(
        select(LinkTypeRow).order_by(LinkTypeRow.id, LinkTypeRow.version)
    )
    return TypeMaps(
        object_types={
            (row.id, row.version): ObjectType.model_validate(row.payload) for row in object_types
        },
        link_versions=tuple(LinkType.model_validate(row.payload) for row in link_types),
    )


def properties(table: Any) -> ColumnElement[Any]:
    # A literal key keeps the expression identical to the ontology_objects_properties index.
    return table.payload.op("->")(literal_column("'properties'"))


def json_value(value: object) -> ColumnElement[Any]:
    return bindparam(None, value, type_=JSONB)


def ranged(
    item: PropertyFilter, kind: PropertyKind, typeof: ColumnElement[Any], raw: ColumnElement[Any]
) -> ColumnElement[bool]:
    if kind in ("integer", "number"):
        compared: ColumnElement[Any] = case((typeof == "number", cast(raw, Numeric)))

        def bound(value: object) -> ColumnElement[Any]:
            return bindparam(None, Decimal(str(value)), type_=Numeric)
    elif kind == "timestamp":
        # Python accepts ISO forms PostgreSQL cannot cast (week dates, basic format); those
        # values never match rather than failing the whole query.
        castable = raw.regexp_match(TIMESTAMP_FORM)
        compared = case((and_(typeof == "string", castable), cast(raw, TIMESTAMP(timezone=True))))

        def bound(value: object) -> ColumnElement[Any]:
            return bindparam(
                None, datetime.fromisoformat(str(value)), type_=TIMESTAMP(timezone=True)
            )
    else:
        compared = case((typeof == "string", raw)).collate("C")

        def bound(value: object) -> ColumnElement[Any]:
            return bindparam(None, str(value), type_=String).collate("C")

    conditions = []
    if item.gte is not None:
        conditions.append(compared >= bound(item.gte))
    if item.lte is not None:
        conditions.append(compared <= bound(item.lte))
    return and_(*conditions)


def predicate(
    table: Any,
    item: PropertyFilter,
    kind: PropertyKind,
    readable: frozenset[str] | None,
    declared: Collection[str],
) -> ColumnElement[bool]:
    value = reader_value_sql(table, item.property, readable, declared=declared)
    if readable is None:
        # Every value is readable: compare the stored primaries, which the properties index serves.
        props = properties(table)
        name = bindparam(None, item.property, type_=String)
        member = props.op("->")(name)
        if item.op == "equals":
            return props.op("@>")(json_value({item.property: item.value}))
        if item.op == "in":
            return or_(*(props.op("@>")(json_value({item.property: v})) for v in item.values))
        if item.op == "missing":
            return or_(not_(props.op("?")(name)), member == json_value(None))
        return ranged(item, kind, func.jsonb_typeof(member), props.op("->>")(name))
    if item.op == "equals":
        return value == json_value(item.value)
    if item.op == "in":
        return or_(*(value == json_value(v) for v in item.values))
    if item.op == "missing":
        return or_(value.is_(None), value == json_value(None))
    return ranged(item, kind, func.jsonb_typeof(value), value.op("#>>")(literal_column("'{}'")))


def flagged(table: Any, readable: frozenset[str] | None) -> ColumnElement[bool]:
    conditions = [ViolationRow.record_kind == "object", ViolationRow.record_id == table.id]
    if readable is not None:
        conditions.append(readable_primary(table, readable))
    return exists(select(literal(1)).where(*conditions))


def linked(table: Any, item: LinkedTo, visibility: Visibility) -> ColumnElement[bool]:
    link = aliased(LinkRow)
    outgoing = and_(link.source_id == table.id, link.target_id == item.object_id)
    incoming = and_(link.target_id == table.id, link.source_id == item.object_id)
    endpoint = {"out": outgoing, "in": incoming, "either": or_(outgoing, incoming)}[item.direction]
    statement = select(literal(1)).select_from(link).where(link.type_id == item.link_type, endpoint)
    return exists(visibility.links(statement, link))


def compile_set(
    node: Node,
    types: dict[tuple[str, int], ObjectType],
    visibility: Visibility,
    *,
    picker: bool = True,
) -> Select[tuple[str]]:
    """With picker=False a base set ignores its type list, keeping only the types its
    filters fit; per-type counts use this so every count matches a valid choice."""
    match node:
        case BaseSet():
            table = aliased(ObjectRow)
            readable = visibility.readable
            statement = select(table.id.label("id"))
            chosen = [
                t for (type_id, _), t in types.items() if not node.types or type_id in node.types
            ]
            kinds: dict[str, PropertyKind] = {
                item.property: property_kind(item.property, chosen, "set") for item in node.filters
            }
            declared = {p.name for t in chosen for p in t.properties}
            if picker and node.types:
                statement = statement.where(table.type_id.in_(node.types))
            elif not picker and kinds:
                fitting = {
                    type_id
                    for (type_id, _), t in types.items()
                    if all(
                        any(p.name == name and p.kind == kind for p in t.properties)
                        for name, kind in kinds.items()
                    )
                }
                statement = statement.where(table.type_id.in_(sorted(fitting)))
            if node.q.strip():
                statement = statement.where(
                    reader_name_sql(table, readable).icontains(node.q.strip(), autoescape=True)
                )
            for item in node.filters:
                statement = statement.where(
                    predicate(table, item, kinds[item.property], readable, declared)
                )
            for item in node.linked_to:
                statement = statement.where(linked(table, item, visibility))
            if node.violations:
                statement = statement.where(flagged(table, readable))
            return visibility.objects(statement, table)
        case AroundSet():
            near = compile_set(node.of, types, visibility).subquery()
            hops = []
            for direction, from_column, to_column in (
                ("out", "source_id", "target_id"),
                ("in", "target_id", "source_id"),
            ):
                if node.direction not in (direction, "either"):
                    continue
                link = aliased(LinkRow)
                hop = select(getattr(link, to_column).label("id")).where(
                    getattr(link, from_column).in_(select(near.c.id))
                )
                if node.link_type is not None:
                    hop = hop.where(link.type_id == node.link_type)
                hops.append(visibility.links(hop, link))
            far = (hops[0] if len(hops) == 1 else union(*hops)).subquery()
            table = aliased(ObjectRow)
            statement = select(table.id.label("id")).where(table.id.in_(select(far.c.id)))
            if node.types:
                statement = statement.where(table.type_id.in_(node.types))
            return visibility.objects(statement, table)
        case CombinedSet():
            parts = [compile_set(child, types, visibility) for child in node.sets]
            combine = {"union": union, "intersect": intersect, "subtract": except_}[node.kind]
            combined = combine(*parts).subquery()
            return select(combined.c.id.label("id"))


def set_hash(node: Node) -> str:
    return hashlib.sha256(node.model_dump_json().encode()).hexdigest()[:16]


def encode_cursor(node: Node, name: str, object_id: str) -> str:
    payload = json.dumps(
        {"n": name, "i": object_id, "h": set_hash(node)}, separators=(",", ":"), ensure_ascii=False
    )
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(node: Node, cursor: str) -> tuple[str, str]:
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        name, object_id, digest = raw["n"], raw["i"], raw["h"]
    except (binascii.Error, ValueError, TypeError, KeyError):
        raise InvalidCursor("Invalid cursor") from None
    if not (isinstance(name, str) and isinstance(object_id, str)) or digest != set_hash(node):
        raise InvalidCursor("Invalid cursor")
    return name, object_id


async def query(
    session: AsyncSession,
    visibility: Visibility,
    request: ObjectQuery,
    *,
    offset: int | None = None,
    maps: TypeMaps | None = None,
    validate: bool = True,
    counted: bool = True,
) -> ObjectQueryPage:
    maps = maps or await type_maps(session)
    node = request.set
    if validate:
        validate_object_set(node, maps.object_types, maps.link_types)
    after = decode_cursor(node, request.cursor) if request.cursor else None
    await session.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    ids = compile_set(node, maps.object_types, visibility).subquery()
    counts = compile_set(node, maps.object_types, visibility, picker=False).subquery()
    # Pages follow the name each reader sees, so the cursor holds that name.
    name = reader_name_sql(ObjectRow, visibility.readable)
    items = select(ObjectRow).where(ObjectRow.id.in_(select(ids.c.id)))
    if after is not None:
        items = items.where(tuple_(name, ObjectRow.id) > tuple_(*(literal(v) for v in after)))
    items = items.order_by(name, ObjectRow.id).limit(request.limit + 1)
    if offset is not None:
        items = items.offset(offset)
    try:
        total = await session.scalar(select(func.count()).select_from(ids)) or 0
        grouped = (
            await session.execute(
                select(ObjectRow.type_id, func.count())
                .where(ObjectRow.id.in_(select(counts.c.id)))
                .group_by(ObjectRow.type_id)
                .order_by(ObjectRow.type_id)
            )
            if counted
            else None
        )
        records = await read_objects(session, visibility, items)
    except DBAPIError as error:
        state = str(getattr(error.orig, "sqlstate", ""))
        if state == "57014":
            raise ObjectQueryTimeout("Query took too long; narrow the filters") from None
        if state.startswith("22"):
            raise ObjectQueryDataError(
                "A stored value could not be compared with this filter"
            ) from None
        raise
    page = records[: request.limit]
    more = len(records) > request.limit
    return ObjectQueryPage(
        items=page,
        total=total,
        counts={type_id: count for type_id, count in grouped.tuples()} if grouped else {},
        next_cursor=encode_cursor(node, page[-1].name, page[-1].id) if more and page else None,
    )


async def get_objects(
    session: AsyncSession, visibility: Visibility, object_ids: list[str]
) -> list[ObjectRecord]:
    statement = visibility.objects(select(ObjectRow).where(ObjectRow.id.in_(object_ids)), ObjectRow)
    found = {record.id: record for record in await read_objects(session, visibility, statement)}
    return [found[i] for i in object_ids if i in found]


async def get_object(
    session: AsyncSession, visibility: Visibility, object_id: str
) -> ObjectRecord | None:
    statement = visibility.objects(select(ObjectRow).where(ObjectRow.id == object_id), ObjectRow)
    found = await read_objects(session, visibility, statement)
    return found[0] if found else None


@dataclass(frozen=True, slots=True)
class Neighbourhood:
    object: ObjectRecord
    definition: ObjectType
    assertions: list[PropertyAssertion]
    links: list[LinkRecord]
    link_types: list[LinkType]


async def visible_assertions(
    session: AsyncSession, visibility: Visibility, object_id: str
) -> list[PropertyAssertion]:
    """An object's candidates the reader may read, as the reader sees them, by id."""
    return (await read_candidates(session, visibility, [object_id])).get(object_id, [])


async def object_neighbourhood(
    session: AsyncSession,
    visibility: Visibility,
    object_id: str,
    maps: TypeMaps | None = None,
) -> Neighbourhood | None:
    record = await get_object(session, visibility, object_id)
    if record is None:
        return None
    maps = maps or await type_maps(session)
    links = select(LinkRow).where(
        or_(LinkRow.source_id == object_id, LinkRow.target_id == object_id),
    )
    return Neighbourhood(
        object=record,
        definition=maps.object_types[(record.type_id, record.type_version)],
        assertions=await visible_assertions(session, visibility, object_id),
        links=await read_links(
            session, visibility, visibility.links(links, LinkRow).order_by(LinkRow.id)
        ),
        link_types=list(maps.link_versions),
    )
