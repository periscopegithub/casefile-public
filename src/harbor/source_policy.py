# Every object, link, candidate, evidence and upload query passes through a Visibility before it
# counts, groups or pages. Callers look the policy up through this module
# (source_policy.visibility_for), so tests and later policies reach every path.
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Final, Protocol

from fastapi import HTTPException
from sqlalchemy import (
    ARRAY,
    BigInteger,
    BindParameter,
    ColumnElement,
    Exists,
    Select,
    String,
    and_,
    any_,
    bindparam,
    case,
    cast,
    column,
    exists,
    false,
    func,
    literal,
    literal_column,
    or_,
    select,
    true,
    values,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from harbor import org_store
from harbor.auth import Identity, Member
from harbor.dashboard_rows import DashboardRow
from harbor.database import EvidenceRow, WorkspaceMetaRow
from harbor.dataset_rows import DatasetUploadRow
from harbor.import_rows import ImportBatchRow
from harbor.ontograph_seed_source import ONTOGRAPH_SEED, SEED_SOURCE_IDS
from harbor.ontology_contracts import (
    NAME_KEY,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
)
from harbor.ontology_rows import (
    AssertionRow,
    LinkRow,
    LinkTypeRow,
    ObjectRow,
    ObjectTypeRow,
    RecordVersionRow,
)
from harbor.org_rows import DataSourceRow
from harbor.schemas import Evidence, Workspace

if TYPE_CHECKING:
    from harbor.dataset_records import IngestionSession

OUTSIDE: Final = "Evidence reference not found"
ROOT_SOURCE: Final = org_store.ROOT.id
WORKSPACE_SOURCES: Final = (
    ("notes", "data_source_id"),
    ("hypotheses", "data_source_id"),
    ("tasks", "data_source_id"),
    ("proposals", "proposer_team_id"),
)


class UnknownProperty(ValueError):
    pass


class Visibility(Protocol):
    @property
    def readable(self) -> frozenset[str] | None: ...

    def reads(self, source_id: str | None) -> bool: ...

    def allows(self, sources: Iterable[str]) -> bool: ...

    def objects(self, statement: Select[Any], table: Any = None) -> Select[Any]: ...

    def links(self, statement: Select[Any], table: Any = None) -> Select[Any]: ...

    def assertions(self, statement: Select[Any], table: Any = None) -> Select[Any]: ...

    def evidence(self, statement: Select[Any], table: Any = None) -> Select[Any]: ...

    def uploads(self, statement: Select[Any], table: Any = None) -> Select[Any]: ...


class AllowAll:
    @property
    def readable(self) -> frozenset[str] | None:
        return None

    def reads(self, source_id: str | None) -> bool:
        return True

    def allows(self, sources: Iterable[str]) -> bool:
        return True

    def objects(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement

    def links(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement

    def assertions(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement

    def evidence(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement

    def uploads(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement


ALLOW_ALL: Final = AllowAll()


def readable_values(readable: frozenset[str]) -> BindParameter[Sequence[str]]:
    return bindparam(None, sorted(readable), type_=ARRAY(String))


def among(column: Any, readable: frozenset[str]) -> ColumnElement[bool]:
    return column == any_(readable_values(readable))


def candidate_order(table: Any) -> tuple[ColumnElement[Any], ...]:
    return (
        table.pinned.desc(),
        table.source_date.desc().nulls_last(),
        table.recorded_at.desc(),
        table.id.collate("C").desc(),
    )


def readable_candidates(owner: Any, key: str, readable: frozenset[str]) -> tuple[Any, Any]:
    candidate = aliased(AssertionRow)
    where = and_(
        candidate.object_id == owner.id,
        candidate.property_name == bindparam(None, key, type_=String),
        among(candidate.data_source_id, readable),
    )
    return candidate, where


def visible_name_sql(table: Any, readable: frozenset[str] | None) -> ColumnElement[bool]:
    if readable is None:
        return true()
    candidate, where = readable_candidates(table, NAME_KEY, readable)
    return or_(
        among(table.name_source_id, readable),
        exists(select(literal(1)).select_from(candidate).where(where)),
    )


def reader_name_sql(table: Any, readable: frozenset[str] | None) -> ColumnElement[str]:
    if readable is None:
        return table.name
    candidate, where = readable_candidates(table, NAME_KEY, readable)
    latest = (
        select(candidate.payload.op("->>")(bindparam(None, "value", type_=String)))
        .where(where)
        .order_by(*candidate_order(candidate))
        .limit(1)
        .scalar_subquery()
    )
    return func.coalesce(
        case((among(table.name_source_id, readable), table.name)), latest, type_=String
    )


def reader_match_sql(
    table: Any, keys: Collection[str], text: str, readable: frozenset[str] | None
) -> ColumnElement[bool]:
    """Whether a candidate of one of these keys that the reader reads contains the text,
    ignoring case; % and _ match themselves (D-6)."""
    if not keys or not text.strip():
        return false()
    candidate = aliased(AssertionRow)
    value = candidate.payload.op("->")(bindparam(None, "value", type_=String)).op(
        "#>>", return_type=String
    )(literal_column("'{}'"))
    conditions = [
        candidate.object_id == table.id,
        candidate.property_name == any_(bindparam(None, sorted(set(keys)), type_=ARRAY(String))),
        value.icontains(text, autoescape=True),
    ]
    if readable is not None:
        conditions.append(among(candidate.data_source_id, readable))
    return exists(select(literal(1)).select_from(candidate).where(*conditions))


def properties_of(table: Any) -> ColumnElement[Any]:
    # A literal key keeps the expression identical to the ontology_objects_properties index.
    return table.payload.op("->")(literal_column("'properties'"))


def reader_value_sql(
    table: Any, property: str, readable: frozenset[str] | None, *, declared: Collection[str]
) -> ColumnElement[Any]:
    if property == NAME_KEY or property not in declared:
        raise UnknownProperty(f"{property} is not a property of these types")
    primary_value = properties_of(table).op("->")(bindparam(None, property, type_=String))
    if readable is None:
        return primary_value
    candidate, where = readable_candidates(table, property, readable)
    latest = (
        select(candidate.payload.op("->")(bindparam(None, "value", type_=String)))
        .where(where)
        .order_by(*candidate_order(candidate))
        .limit(1)
        .scalar_subquery()
    )
    source = table.property_sources.op("->>")(bindparam(None, property, type_=String))
    return func.coalesce(case((among(source, readable), primary_value)), latest, type_=JSONB)


def reader_sort_sql(
    table: Any, property: str, readable: frozenset[str] | None, *, declared: Collection[str]
) -> ColumnElement[Any]:
    """The sort key: an explicit null is missing too, so NULLS LAST puts it with the rest."""
    value = reader_value_sql(table, property, readable, declared=declared)
    return func.nullif(value, bindparam(None, None, type_=JSONB), type_=JSONB)


def object_visible(column: Any, readable: frozenset[str]) -> ColumnElement[bool]:
    owner = aliased(ObjectRow)
    return exists(
        select(literal(1))
        .select_from(owner)
        .where(owner.id == column, visible_name_sql(owner, readable))
    )


def link_visible_sql(table: Any, readable: frozenset[str] | None) -> ColumnElement[bool]:
    if readable is None:
        return true()
    return and_(
        among(table.data_source_id, readable),
        object_visible(table.source_id, readable),
        object_visible(table.target_id, readable),
    )


def candidate_visible_sql(table: Any, readable: frozenset[str] | None) -> ColumnElement[bool]:
    if readable is None:
        return true()
    return and_(among(table.data_source_id, readable), object_visible(table.object_id, readable))


def evidence_visible_sql(table: Any, readable: frozenset[str] | None) -> ColumnElement[bool]:
    return true() if readable is None else among(table.data_source_id, readable)


def upload_visible_sql(table: Any, readable: frozenset[str] | None) -> ColumnElement[bool]:
    return true() if readable is None else among(table.data_source_id, readable)


@dataclass(frozen=True)
class SourcePolicy:
    readable: frozenset[str]

    def reads(self, source_id: str | None) -> bool:
        return source_id is not None and source_id in self.readable

    def allows(self, sources: Iterable[str]) -> bool:
        return set(sources) <= self.readable

    def objects(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(
            visible_name_sql(ObjectRow if table is None else table, self.readable)
        )

    def links(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(link_visible_sql(LinkRow if table is None else table, self.readable))

    def assertions(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(
            candidate_visible_sql(AssertionRow if table is None else table, self.readable)
        )

    def evidence(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(
            evidence_visible_sql(EvidenceRow if table is None else table, self.readable)
        )

    def uploads(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where(
            upload_visible_sql(DatasetUploadRow if table is None else table, self.readable)
        )


def effective_readable(readable: frozenset[str]) -> frozenset[str]:
    """The "Ontograph seed" source holds the whole export: readable only with all 15 (D-8)."""
    if ONTOGRAPH_SEED in readable and not SEED_SOURCE_IDS <= readable:
        return readable - {ONTOGRAPH_SEED}
    return readable


async def readable_for(session: AsyncSession, user: Identity) -> frozenset[str]:
    if isinstance(user, Member):
        return effective_readable(user.readable)
    if user.by_email:
        record = await org_store.user_by_email(session, user.email)
    else:
        record = await org_store.user_record(session, user.id)
    return effective_readable(frozenset() if record is None else record.readable)


def payload_text(payload: Any, key: str) -> ColumnElement[str]:
    return payload.op("->>")(bindparam(None, key, type_=String))


def recorded_sources(version: Any) -> tuple[Any, tuple[ColumnElement[str], ...]]:
    properties = version.payload.op("->")(bindparam(None, "property_sources", type_=String))
    entry = func.jsonb_each_text(properties).table_valued("key", "value")
    sources = (
        payload_text(version.payload, "name_source_id"),
        payload_text(version.payload, "data_source_id"),
        payload_text(version.payload, "description_source_id"),
        entry.c.value,
    )
    return entry, sources


def in_use(sources: frozenset[str]) -> Select[tuple[bool]]:
    entry = func.jsonb_each_text(ObjectRow.property_sources).table_valued("key", "value")
    found = [
        exists(select(literal(1)).select_from(table).where(among(table.data_source_id, sources)))
        for table in (AssertionRow, LinkRow, EvidenceRow, DatasetUploadRow)
    ]
    found.extend(
        exists(select(literal(1)).select_from(ObjectRow).where(among(value, sources)))
        for value in (ObjectRow.name_source_id, ObjectRow.description_source_id)
    )
    found.append(
        exists(
            select(literal(1))
            .select_from(ObjectRow)
            .join(entry, true())
            .where(among(entry.c.value, sources))
        )
    )
    # History copies its records' sources (D7), and outlives the records: a deleted value's
    # source stays in use. Last but the authored records, so the OR reaches it only when no
    # stored value names one.
    version = aliased(RecordVersionRow)
    entry, recorded = recorded_sources(version)
    found.append(
        exists(
            select(literal(1))
            .select_from(version)
            .outerjoin(entry, true())
            .where(or_(*(among(value, sources) for value in recorded)))
        )
    )
    found.extend(authored_in_use(sources))
    # An import batch holds every seed source's rows (Task 17 D-11), staged or not.
    if sources & SEED_SOURCE_IDS:
        found.append(exists(select(literal(1)).select_from(ImportBatchRow)))
    return select(or_(*found))


def or_root(value: ColumnElement[Any]) -> ColumnElement[str]:
    root = bindparam(None, ROOT_SOURCE, type_=String)
    return func.coalesce(func.nullif(value, bindparam(None, "", type_=String)), root, type_=String)


def authored_in_use(sources: frozenset[str]) -> list[Exists]:
    """Notes, hypotheses, tasks, proposals and dashboards carry their author's Team (D7)."""
    document = cast(WorkspaceMetaRow.workspace_json, JSONB)
    found: list[Exists] = []
    for part, key in WORKSPACE_SOURCES:
        value = document.op("->")(bindparam(None, part, type_=String))
        array = case(
            (func.jsonb_typeof(value) == bindparam(None, "array", type_=String), value),
            else_=cast(bindparam(None, "[]", type_=String), JSONB),
        )
        item = func.jsonb_array_elements(array).table_valued("value")
        source = or_root(item.c.value.op("->>")(bindparam(None, key, type_=String)))
        found.append(
            exists(
                select(literal(1))
                .select_from(WorkspaceMetaRow)
                .join(item, true())
                .where(among(source, sources))
            )
        )
    dashboard = cast(DashboardRow.payload_json, JSONB)
    found.append(
        exists(
            select(literal(1))
            .select_from(DashboardRow)
            .where(among(or_root(payload_text(dashboard, "data_source_id")), sources))
        )
    )
    return found


def latest_deleted(ids: Collection[str] | None) -> Any:
    """Per object or link no longer stored: the source of its latest version with a payload, the
    name's for an object, blank counting as the root's."""
    version = aliased(RecordVersionRow)
    stored = or_(
        and_(version.kind == "object", exists().where(ObjectRow.id == version.record_id)),
        and_(version.kind == "link", exists().where(LinkRow.id == version.record_id)),
    )
    source = case(
        (version.kind == "object", payload_text(version.payload, "name_source_id")),
        else_=payload_text(version.payload, "data_source_id"),
    )
    statement = select(version.kind, version.record_id, or_root(source).label("source")).where(
        version.kind.in_(("object", "link")), version.payload.is_not(None), ~stored
    )
    if ids is not None:
        statement = statement.where(version.record_id.in_(set(ids)))
    return (
        statement.distinct(version.kind, version.record_id)
        .order_by(version.kind, version.record_id, version.id.desc())
        .subquery()
    )


async def hidden_history(
    session: AsyncSession, readable: frozenset[str], ids: Collection[str] | None = None
) -> frozenset[str]:
    """Ids of objects and links no longer stored whose latest version the reader can't see."""
    if ids is not None and not ids:
        return frozenset()
    latest = latest_deleted(ids)
    statement = select(latest.c.record_id).where(~among(latest.c.source, readable)).distinct()
    return frozenset(await session.scalars(statement))


async def visibility_for(session: AsyncSession, user: Identity) -> Visibility:
    readable = await readable_for(session, user)
    registered = set(await session.scalars(select(DataSourceRow.id)))
    if registered <= readable:
        return ALLOW_ALL
    if not await session.scalar(in_use(frozenset(registered - readable))):
        return ALLOW_ALL
    return SourcePolicy(readable)


def order_key(pinned: Mapping[str, str]) -> Callable[[PropertyAssertion], tuple[Any, ...]]:
    # max() of this key is the first candidate in candidate_order (SQL and Python agree).
    def key(candidate: PropertyAssertion) -> tuple[Any, ...]:
        recorded = datetime.min.replace(tzinfo=UTC)
        if candidate.recorded_at:
            recorded = datetime.fromisoformat(candidate.recorded_at)
            if recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=UTC)
        return (
            pinned.get(candidate.property_name) == candidate.id,
            candidate.source_date is not None,
            candidate.source_date or date.min,
            recorded,
            candidate.id,
        )

    return key


def primary(
    candidates: Sequence[PropertyAssertion], pinned: Mapping[str, str]
) -> PropertyAssertion:
    return max(candidates, key=order_key(pinned))


def displayed(
    candidates: Sequence[PropertyAssertion], pinned: Mapping[str, str], policy: "Visibility"
) -> PropertyAssertion | None:
    readable = [c for c in candidates if policy.reads(c.data_source_id)]
    return max(readable, key=order_key(pinned)) if readable else None


def cited_evidence(payload: Mapping[str, Any]) -> set[str]:
    found = {i for i in payload.get("evidence_ids") or () if isinstance(i, str)}
    paths = (
        ("source", "evidence_id"),
        ("metadata", "transformation", "raw_source", "evidence_id"),
        ("metadata", "transformation", "join", "raw_source", "evidence_id"),
    )
    for path in paths:
        value: Any = payload
        for step in path:
            value = value.get(step) if isinstance(value, Mapping) else None
        if isinstance(value, str):
            found.add(value)
    return found


def payload_sources(payload: Mapping[str, Any]) -> set[str]:
    sources = {
        payload.get("name_source_id"),
        payload.get("data_source_id"),
        payload.get("description_source_id"),
    }
    property_sources = payload.get("property_sources")
    if isinstance(property_sources, Mapping):
        sources |= set(property_sources.values())
    return {s for s in sources if isinstance(s, str) and s}


def project_object(
    record: ObjectRecord,
    candidates: Sequence[PropertyAssertion],
    policy: Visibility,
    *,
    evidence: Collection[str] | None,
) -> ObjectRecord | None:
    if policy.readable is None:
        return record
    if evidence is None:
        raise ValueError("Projecting for a source policy needs the readable evidence ids")
    keyed: dict[str, list[PropertyAssertion]] = {}
    for candidate in candidates:
        if candidate.object_id == record.id:
            keyed.setdefault(candidate.property_name, []).append(candidate)

    def shown(key: str, value: Any, source: str) -> tuple[Any, str] | None:
        if policy.reads(source):
            return value, source
        found = displayed(keyed.get(key, []), record.pinned, policy)
        return None if found is None else (found.value, found.data_source_id)

    name = shown(NAME_KEY, record.name, record.name_source_id)
    if name is None or not isinstance(name[0], str):
        return None
    properties: dict[str, Any] = {}
    property_sources: dict[str, str] = {}
    keys = [
        *record.properties,
        *sorted(k for k in keyed if k != NAME_KEY and k not in record.properties),
    ]
    for key in keys:
        if key in record.properties:
            value = shown(key, record.properties[key], record.property_sources.get(key, ""))
        else:
            found = displayed(keyed[key], record.pinned, policy)
            value = None if found is None else (found.value, found.data_source_id)
        if value is not None:
            properties[key], property_sources[key] = value
    readable_ids = {c.id for c in candidates if policy.reads(c.data_source_id)}
    described = policy.reads(record.description_source_id)
    return record.model_copy(
        update={
            "name": name[0],
            "name_source_id": name[1],
            "description": record.description if described else "",
            "description_source_id": record.description_source_id if described else "",
            "properties": properties,
            "property_sources": property_sources,
            "pinned": {k: i for k, i in record.pinned.items() if i in readable_ids},
            "source": record.source
            if record.source is not None and record.source.evidence_id in evidence
            else None,
        }
    )


def without_unreadable_proof(
    record: PropertyAssertion | LinkRecord, payload: Mapping[str, Any], evidence: Collection[str]
) -> dict[str, Any]:
    update: dict[str, Any] = {}
    if record.source is not None and record.source.evidence_id not in evidence:
        update["source"] = None
    if "transformation" in record.metadata and not cited_evidence(payload) <= set(evidence):
        update["metadata"] = {k: v for k, v in record.metadata.items() if k != "transformation"}
    return update


def project_candidate(
    candidate: PropertyAssertion, policy: Visibility, *, evidence: Collection[str] | None
) -> PropertyAssertion | None:
    if policy.readable is None:
        return candidate
    if not policy.reads(candidate.data_source_id):
        return None
    if evidence is None:
        raise ValueError("Projecting for a source policy needs the readable evidence ids")
    payload = candidate.model_dump(mode="json")
    update = without_unreadable_proof(candidate, payload, evidence)
    return candidate.model_copy(update=update) if update else candidate


def project_link(
    record: LinkRecord, policy: Visibility, *, evidence: Collection[str] | None
) -> LinkRecord:
    if policy.readable is None:
        return record
    if evidence is None:
        raise ValueError("Projecting for a source policy needs the readable evidence ids")
    payload = record.model_dump(mode="json")
    update = without_unreadable_proof(record, payload, evidence)
    update["evidence_ids"] = [i for i in record.evidence_ids if i in evidence]
    return record.model_copy(update=update)


async def readable_evidence_ids(
    session: AsyncSession, visibility: Visibility, ids: Collection[str]
) -> frozenset[str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return frozenset()
    statement = select(EvidenceRow.id).where(EvidenceRow.id.in_(wanted))
    return frozenset(await session.scalars(visibility.evidence(statement, EvidenceRow)))


async def candidate_list(
    session: AsyncSession, visibility: Visibility, object_ids: Collection[str]
) -> list[PropertyAssertion]:
    wanted = set(object_ids)
    if not wanted:
        return []
    statement = visibility.assertions(
        select(AssertionRow.payload).where(AssertionRow.object_id.in_(wanted)), AssertionRow
    ).order_by(AssertionRow.id)
    found = [PropertyAssertion.model_validate(p) for p in await session.scalars(statement)]
    if visibility.readable is None:
        return found
    evidence = await readable_evidence_ids(
        session, visibility, {i for c in found for i in cited_evidence(c.model_dump(mode="json"))}
    )
    projected = (project_candidate(c, visibility, evidence=evidence) for c in found)
    return [c for c in projected if c is not None]


async def read_candidates(
    session: AsyncSession, visibility: Visibility, object_ids: Collection[str]
) -> dict[str, list[PropertyAssertion]]:
    grouped: dict[str, list[PropertyAssertion]] = {}
    for candidate in await candidate_list(session, visibility, object_ids):
        grouped.setdefault(candidate.object_id, []).append(candidate)
    return grouped


def needs_candidates(record: ObjectRecord, policy: Visibility) -> bool:
    # A record whose stored primaries the reader all reads projects to itself (bar its proof).
    return bool(
        record.pinned
        or not policy.reads(record.name_source_id)
        or set(record.properties) != set(record.property_sources)
        or not all(policy.reads(source) for source in record.property_sources.values())
    )


async def read_objects(
    session: AsyncSession, visibility: Visibility, statement: Select[tuple[ObjectRow]]
) -> list[ObjectRecord]:
    records = [ObjectRecord.model_validate(row.payload) for row in await session.scalars(statement)]
    if visibility.readable is None or not records:
        return records
    keyed: dict[str, list[PropertyAssertion]] = {}
    wanted = {r.id for r in records if needs_candidates(r, visibility)}
    if wanted:
        candidates = await session.scalars(
            visibility.assertions(
                select(AssertionRow.payload).where(AssertionRow.object_id.in_(wanted)),
                AssertionRow,
            )
        )
        for payload in candidates:
            candidate = PropertyAssertion.model_validate(payload)
            keyed.setdefault(candidate.object_id, []).append(candidate)
    evidence = await readable_evidence_ids(
        session, visibility, {r.source.evidence_id for r in records if r.source is not None}
    )
    projected = (
        project_object(r, keyed.get(r.id, []), visibility, evidence=evidence) for r in records
    )
    return [r for r in projected if r is not None]


async def read_links(
    session: AsyncSession, visibility: Visibility, statement: Select[tuple[LinkRow]]
) -> list[LinkRecord]:
    links = [LinkRecord.model_validate(row.payload) for row in await session.scalars(statement)]
    if visibility.readable is None or not links:
        return links
    evidence = await readable_evidence_ids(
        session,
        visibility,
        {i for link in links for i in cited_evidence(link.model_dump(mode="json"))},
    )
    return [project_link(link, visibility, evidence=evidence) for link in links]


async def project_evidence(
    session: AsyncSession, visibility: Visibility, items: Sequence[Evidence]
) -> list[Evidence]:
    if visibility.readable is None:
        return list(items)
    kept = [item for item in items if visibility.reads(item.data_source_id)]
    named = {i for item in kept for i in item.entity_ids}
    visible = (
        set(
            await session.scalars(
                visibility.objects(select(ObjectRow.id).where(ObjectRow.id.in_(named)), ObjectRow)
            )
        )
        if named
        else set()
    )
    return [
        item.model_copy(update={"entity_ids": [i for i in item.entity_ids if i in visible]})
        for item in kept
    ]


async def source_labels(session: AsyncSession, ids: Collection[str]) -> dict[str, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = await session.execute(
        select(DataSourceRow.id, DataSourceRow.label).where(DataSourceRow.id.in_(wanted))
    )
    return dict(sorted(rows.tuples().all()))


async def visible_evidence_ids(session: AsyncSession, visibility: Visibility) -> frozenset[str]:
    statement = select(EvidenceRow.id)
    return frozenset(await session.scalars(visibility.evidence(statement, EvidenceRow)))


async def require_visible_evidence(
    session: AsyncSession,
    visibility: Visibility,
    ids: Collection[str],
    message: str = OUTSIDE,
) -> None:
    """Refuse hidden evidence exactly as missing evidence is refused, before any content check."""
    if not ids:
        return
    statement = select(EvidenceRow.id).where(EvidenceRow.id.in_(set(ids)))
    found = set(await session.scalars(visibility.evidence(statement, EvidenceRow)))
    if found != set(ids):
        raise HTTPException(422, message)


async def viewer_snapshot(session: AsyncSession, visibility: Visibility) -> OntologySnapshot:
    object_types = [
        ObjectType.model_validate(row.payload)
        for row in await session.scalars(
            select(ObjectTypeRow).order_by(ObjectTypeRow.id, ObjectTypeRow.version)
        )
    ]
    link_types = [
        LinkType.model_validate(row.payload)
        for row in await session.scalars(
            select(LinkTypeRow).order_by(LinkTypeRow.id, LinkTypeRow.version)
        )
    ]
    objects = await read_objects(
        session, visibility, visibility.objects(select(ObjectRow)).order_by(ObjectRow.id)
    )
    return OntologySnapshot(
        object_types=object_types,
        link_types=link_types,
        objects=objects,
        assertions=await candidate_list(session, visibility, [o.id for o in objects]),
        links=await read_links(
            session, visibility, visibility.links(select(LinkRow)).order_by(LinkRow.id)
        ),
    )


def with_evidence(workspace: Workspace, visible: frozenset[str]) -> Workspace:
    return workspace.model_copy(
        update={"evidence": [item for item in workspace.evidence if item.id in visible]}
    )


def named_objects(kind: str, payload: Mapping[str, Any]) -> set[str]:
    keys = ("object_id",) if kind == "assertion" else ("source_id", "target_id")
    names = {payload.get(key) for key in keys} if kind != "object" else set()
    return {i for i in names if isinstance(i, str)}


def source_of(value: Any) -> str:
    return value if isinstance(value, str) and value else ROOT_SOURCE


def without_hidden_proof(
    kind: str, payload: Mapping[str, Any], evidence: Collection[str]
) -> dict[str, Any]:
    shown = dict(payload)
    source = payload.get("source")
    if isinstance(source, Mapping) and source.get("evidence_id") not in evidence:
        if kind == "assertion":
            shown.pop("source")
        else:
            shown["source"] = None
    metadata = payload.get("metadata")
    if isinstance(metadata, Mapping) and "transformation" in metadata:
        if not cited_evidence(payload) <= set(evidence):
            shown["metadata"] = {k: v for k, v in metadata.items() if k != "transformation"}
    return shown


def project_object_version(
    payload: Mapping[str, Any], policy: Visibility, evidence: Collection[str]
) -> dict[str, Any] | None:
    shown = without_hidden_proof("object", payload, evidence)
    named = policy.reads(source_of(payload.get("name_source_id")))
    if not named:
        shown.pop("name", None)
        shown.pop("name_source_id", None)
    if not policy.reads(source_of(payload.get("description_source_id"))):
        shown.pop("description", None)
        shown.pop("description_source_id", None)
    stored = payload.get("properties")
    sources = payload.get("property_sources")
    sources = sources if isinstance(sources, Mapping) else {}
    kept = {
        key: value
        for key, value in (stored.items() if isinstance(stored, Mapping) else ())
        if isinstance(sources.get(key), str) and policy.reads(sources[key])
    }
    if "properties" in payload:
        shown["properties"] = kept
    if "property_sources" in payload:
        shown["property_sources"] = {key: sources[key] for key in kept}
    pinned = payload.get("pinned")
    if isinstance(pinned, Mapping):
        shown["pinned"] = {
            key: pin for key, pin in pinned.items() if key in kept or (named and key == NAME_KEY)
        }
    if not named and not shown.get("description") and not kept:
        return None
    return shown


def project_version(
    kind: str,
    payload: Mapping[str, Any],
    policy: Visibility,
    *,
    evidence: Collection[str],
    visible: Collection[str],
) -> dict[str, Any] | None:
    """One stored version as the reader sees it now, or None when nothing of it is hers."""
    if policy.readable is None:
        return dict(payload)
    if kind == "object":
        if payload.get("id") not in visible:
            return None
        return project_object_version(payload, policy, evidence)
    if not policy.reads(source_of(payload.get("data_source_id"))):
        return None
    if not named_objects(kind, payload) <= set(visible):
        return None
    shown = without_hidden_proof(kind, payload, evidence)
    if kind == "link":
        shown["evidence_ids"] = [i for i in payload.get("evidence_ids") or () if i in evidence]
    return shown


@dataclass(frozen=True, slots=True)
class ShownVersion:
    row: RecordVersionRow
    payload: dict[str, Any] | None


def unversioned(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    # The record's own counter rises with every write, hidden ones included; an empty value
    # reads as an absent key (the contracts leave blank fields out of their dumps).
    if payload is None:
        return None
    return {k: v for k, v in payload.items() if k != "version" and v not in (None, "", {}, [])}


async def baselines(
    session: AsyncSession, first: Mapping[tuple[str, str], int]
) -> dict[tuple[str, str], Mapping[str, Any] | None]:
    """Each record's latest version before its first row here (None for a deletion)."""
    if not first:
        return {}
    firsts = values(
        column("kind", String),
        column("record_id", String),
        column("first_id", BigInteger),
        name="firsts",
    ).data([(kind, record_id, row_id) for (kind, record_id), row_id in first.items()])
    statement = (
        select(RecordVersionRow.kind, RecordVersionRow.record_id, RecordVersionRow.payload)
        .join(
            firsts,
            and_(
                RecordVersionRow.kind == firsts.c.kind,
                RecordVersionRow.record_id == firsts.c.record_id,
                RecordVersionRow.id < firsts.c.first_id,
            ),
        )
        .distinct(RecordVersionRow.kind, RecordVersionRow.record_id)
        .order_by(RecordVersionRow.kind, RecordVersionRow.record_id, RecordVersionRow.id.desc())
    )
    found = await session.execute(statement)
    return {(kind, record_id): payload for kind, record_id, payload in found.tuples()}


async def visible_object_ids(
    session: AsyncSession, readable: frozenset[str], ids: Collection[str]
) -> set[str]:
    """Stored objects the reader sees, and deleted ones whose last name she reads."""
    if not ids:
        return set()
    found = await session.execute(
        select(ObjectRow.id, visible_name_sql(ObjectRow, readable)).where(ObjectRow.id.in_(ids))
    )
    stored = dict(found.tuples().all())
    visible = {i for i, shown in stored.items() if shown}
    deleted = set(ids) - set(stored)
    if deleted:
        latest = latest_deleted(deleted)
        visible |= set(
            await session.scalars(
                select(latest.c.record_id).where(
                    latest.c.kind == "object", among(latest.c.source, readable)
                )
            )
        )
    return visible


async def shown_versions(
    session: AsyncSession, visibility: Visibility, rows: list[RecordVersionRow]
) -> list[ShownVersion]:
    """The versions a reader sees, each projected to her values (D7, D11). A version that
    changes nothing she reads is left out, so a hidden-only change leaves no entry; a deletion
    shows only after a version she was shown."""
    readable = visibility.readable
    if readable is None:
        return [ShownVersion(row, row.payload) for row in rows]
    ordered = sorted(rows, key=lambda r: r.id)
    first: dict[tuple[str, str], int] = {}
    for row in ordered:
        first.setdefault((row.kind, row.record_id), row.id)
    before = await baselines(session, first)
    payloads = [(row.kind, row.payload) for row in ordered if row.payload is not None]
    payloads += [(kind, p) for (kind, _), p in before.items() if p is not None]
    cited = {i for _, payload in payloads for i in cited_evidence(payload)}
    named = {i for kind, payload in payloads for i in named_objects(kind, payload)}
    named |= {record_id for kind, record_id in first if kind == "object"}
    evidence = await readable_evidence_ids(session, visibility, cited)
    visible = await visible_object_ids(session, readable, named)

    def project(kind: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        return project_version(kind, payload, visibility, evidence=evidence, visible=visible)

    previous: dict[tuple[str, str], dict[str, Any] | None] = {}
    shown_before: set[tuple[str, str]] = set()
    for key, payload in before.items():
        previous[key] = None if payload is None else project(key[0], payload)
        if previous[key] is not None:
            shown_before.add(key)
    shown: dict[int, ShownVersion] = {}
    for row in ordered:
        key = (row.kind, row.record_id)
        if row.payload is None:
            if key in shown_before:
                shown[row.id] = ShownVersion(row, None)
            previous[key] = None
            continue
        projected = project(row.kind, row.payload)
        if projected is None:
            continue
        if unversioned(projected) != unversioned(previous.get(key)):
            shown[row.id] = ShownVersion(row, projected)
            shown_before.add(key)
        previous[key] = projected
    return [shown[row.id] for row in rows if row.id in shown]


async def upload_visible(scope: "IngestionSession", upload_id: str) -> bool:
    """Whether the upload itself may be seen; its rows are filtered separately."""
    row = await scope.session.get(DatasetUploadRow, upload_id)
    return row is not None and scope.visibility.reads(row.data_source_id)


async def evidence_visible(scope: "IngestionSession", ids: Collection[str]) -> bool:
    if not ids:
        return True
    found = await scope.session.scalars(
        scope.visibility.evidence(select(EvidenceRow.id).where(EvidenceRow.id.in_(set(ids))))
    )
    return set(found) == set(ids)


async def import_sources(session: AsyncSession, batch: ImportBatchRow) -> set[str]:
    """An import batch holds rows of every seed source (D-38): its readers read all 15."""
    return set(SEED_SOURCE_IDS)
