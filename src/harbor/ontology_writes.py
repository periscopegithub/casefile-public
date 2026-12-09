import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from types import MappingProxyType
from typing import Any, Final, Literal

from pydantic import BaseModel, JsonValue
from sqlalchemy import any_, bindparam, delete, select, tuple_, update
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import String

from harbor import type_violations
from harbor.database import EvidenceRow, now
from harbor.ids import stable_id
from harbor.ontology import (
    OntologyError,
    TypeKey,
    check_name,
    validate_assertion,
    validate_link,
    validate_object,
    validate_snapshot,
)
from harbor.ontology_contracts import (
    CARDINALITY_LIMITS,
    NAME_KEY,
    Interface,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyValue,
    ValueType,
)
from harbor.ontology_rows import (
    AssertionRow,
    LinkRow,
    LinkTypeRow,
    ObjectRow,
    ObjectTypeRow,
    RecordVersionRow,
)
from harbor.schemas import Evidence, Workspace
from harbor.source_policy import primary
from harbor.type_rows import InterfaceRow, TypeStateRow, ValueTypeRow

RecordKind = Literal["object", "link", "assertion"]
CauseKind = Literal[
    "proposal",
    "dataset_revision",
    "import",
    "import_rollback",
    "seed",
    "setup",
    "reset",
    "restore",
    "migration",
    "test",
]
Operation = Literal["created", "updated", "deleted", "restored"]
VersionedRow = type[ObjectTypeRow] | type[LinkTypeRow] | type[ValueTypeRow] | type[InterfaceRow]
TypeDefinition = ObjectType | LinkType | ValueType | Interface
EMPTY = OntologySnapshot(object_types=[], link_types=[], objects=[], assertions=[], links=[])
ROOT_SOURCE: Final = "T0001"
STALE: Final = "Object or assertion changed; create a new proposal"
PIN_UNKNOWN: Final = "A pinned value must be one of the property's values"
NOTHING_STORED: Final[Mapping[str, PropertyAssertion]] = MappingProxyType({})


class StaleRecordError(OntologyError):
    pass


@dataclass(frozen=True)
class Cause:
    actor: str
    kind: CauseKind
    id: str
    source_id: str = ROOT_SOURCE
    source_date: date | None = None


def record_history(
    session: AsyncSession,
    kind: RecordKind,
    record_id: str,
    version: int,
    operation: Operation,
    payload: dict[str, JsonValue] | None,
    cause: Cause,
) -> None:
    session.add(
        RecordVersionRow(
            kind=kind,
            record_id=record_id,
            version=version,
            operation=operation,
            payload=payload,
            actor=cause.actor,
            cause_kind=cause.kind,
            cause_id=cause.id,
        )
    )


def canonical(value: PropertyValue) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def same(left: BaseModel, right: BaseModel, *, exclude: set[str] | None = None) -> bool:
    # Compares JSON, so True never equals 1 and key order never matters.
    return json.dumps(left.model_dump(mode="json", exclude=exclude), sort_keys=True) == json.dumps(
        right.model_dump(mode="json", exclude=exclude), sort_keys=True
    )


def stamp(
    candidate: PropertyAssertion,
    cause: Cause,
    at: str,
    stored: Mapping[str, PropertyAssertion],
) -> PropertyAssertion:
    known = stored.get(candidate.id)
    if known is not None:
        filled = candidate.model_copy(
            update={
                "data_source_id": candidate.data_source_id or known.data_source_id,
                "recorded_at": candidate.recorded_at or known.recorded_at,
                "source_date": known.source_date
                if candidate.source_date is None
                else candidate.source_date,
            }
        )
        if same(filled, known):
            return known
    if candidate.recorded_at:
        # Already stamped: an undated stamped value stays undated whatever the cause.
        if candidate.data_source_id:
            return candidate
        return candidate.model_copy(update={"data_source_id": cause.source_id})
    return candidate.model_copy(
        update={
            "data_source_id": candidate.data_source_id or cause.source_id,
            "source_date": cause.source_date
            if candidate.source_date is None
            else candidate.source_date,
            "recorded_at": at,
        }
    )


def given_values(record: ObjectRecord, cause: Cause) -> Iterator[tuple[str, PropertyValue, str]]:
    yield NAME_KEY, record.name, record.name_source_id or cause.source_id
    for key, value in record.properties.items():
        yield key, value, record.property_sources.get(key) or cause.source_id


def given_source(record: ObjectRecord, key: str) -> str:
    return record.name_source_id if key == NAME_KEY else record.property_sources.get(key, "")


def description_source(record: ObjectRecord, cause: Cause) -> str:
    # Written with its text and never re-derived: a given source, else the given name's source.
    if not record.description:
        return ""
    return record.description_source_id or record.name_source_id or cause.source_id


def normalize(
    records: Sequence[ObjectRecord],
    candidates: Sequence[PropertyAssertion],
    cause: Cause,
    *,
    at: str,
    stored: Mapping[str, PropertyAssertion] = NOTHING_STORED,
) -> tuple[list[ObjectRecord], list[PropertyAssertion]]:
    owners = {record.id for record in records}
    keyed: dict[str, dict[str, list[PropertyAssertion]]] = {record.id: {} for record in records}
    for candidate in candidates:
        if candidate.object_id in owners:
            stamped_candidate = stamp(candidate, cause, at, stored)
            keyed[candidate.object_id].setdefault(candidate.property_name, []).append(
                stamped_candidate
            )
    normalized: list[ObjectRecord] = []
    for record in records:
        mine = keyed[record.id]
        for key, value, source in given_values(record, cause):
            present = canonical(value)
            if not any(
                c.data_source_id == source and canonical(c.value) == present
                for c in mine.get(key, [])
            ):
                made = PropertyAssertion(
                    id=stable_id("value", record.id, key, present, source),
                    object_id=record.id,
                    property_name=key,
                    value=value,
                    source=record.source,
                    data_source_id=source,
                )
                mine.setdefault(key, []).append(stamp(made, cause, at, stored))
        for key, candidate_id in record.pinned.items():
            if not any(c.id == candidate_id for c in mine.get(key, [])):
                raise OntologyError(PIN_UNKNOWN)
        pinned = dict(record.pinned)
        for key, value, _ in given_values(record, cause):
            if given_source(record, key) or key in pinned:
                continue
            present = canonical(value)
            if canonical(primary(mine[key], pinned).value) != present:
                given = [
                    c
                    for c in mine[key]
                    if canonical(c.value) == present and c.data_source_id == cause.source_id
                ]
                pinned[key] = primary(given, pinned).id
        name = primary(mine[NAME_KEY], pinned)
        keys = [
            *record.properties,
            *sorted(k for k in mine if k != NAME_KEY and k not in record.properties),
        ]
        chosen = {key: primary(mine[key], pinned) for key in keys}
        normalized.append(
            record.model_copy(
                update={
                    "name": check_name(name.value),
                    "name_source_id": name.data_source_id,
                    "properties": {key: c.value for key, c in chosen.items()},
                    "property_sources": {key: c.data_source_id for key, c in chosen.items()},
                    "pinned": pinned,
                    "description_source_id": description_source(record, cause),
                }
            )
        )
    every = [c for record in records for values in keyed[record.id].values() for c in values]
    return normalized, sorted(every, key=lambda c: c.id)


def record_stamped(record: ObjectRecord | LinkRecord | PropertyAssertion) -> bool:
    if isinstance(record, ObjectRecord):
        return (
            bool(record.name_source_id)
            and set(record.property_sources) == set(record.properties)
            and all(record.property_sources.values())
            and bool(record.description) == bool(record.description_source_id)
        )
    if isinstance(record, PropertyAssertion):
        return bool(record.data_source_id) and bool(record.recorded_at)
    return bool(record.data_source_id)


def stamped(snapshot: OntologySnapshot) -> bool:
    records = (*snapshot.objects, *snapshot.assertions, *snapshot.links)
    if not all(record_stamped(record) for record in records):
        return False
    try:
        objects, candidates = normalize(
            snapshot.objects, snapshot.assertions, Cause("system", "restore", "check"), at=""
        )
    except ValueError:
        # A pin or name the rules refuse (OntologyError), or a recorded time that doesn't parse.
        return False
    given = sorted(snapshot.assertions, key=lambda c: c.id)
    return (
        len(objects) == len(snapshot.objects)
        and all(same(a, b) for a, b in zip(objects, snapshot.objects, strict=True))
        and [c.id for c in candidates] == [c.id for c in given]
        and all(same(a, b) for a, b in zip(candidates, given, strict=True))
    )


async def get_object(session: AsyncSession, object_id: str) -> ObjectRecord | None:
    row = await session.get(ObjectRow, object_id)
    return None if row is None else ObjectRecord.model_validate(row.payload)


async def object_types(session: AsyncSession, keys: Iterable[TypeKey]) -> dict[TypeKey, ObjectType]:
    wanted = set(keys)
    if not wanted:
        return {}
    rows = await session.scalars(
        select(ObjectTypeRow).where(tuple_(ObjectTypeRow.id, ObjectTypeRow.version).in_(wanted))
    )
    return {(r.id, r.version): ObjectType.model_validate(r.payload) for r in rows}


async def link_types(session: AsyncSession, keys: Iterable[TypeKey]) -> dict[TypeKey, LinkType]:
    wanted = set(keys)
    if not wanted:
        return {}
    rows = await session.scalars(
        select(LinkTypeRow).where(tuple_(LinkTypeRow.id, LinkTypeRow.version).in_(wanted))
    )
    return {(r.id, r.version): LinkType.model_validate(r.payload) for r in rows}


async def value_types(
    session: AsyncSession, definitions: Iterable[ObjectType | LinkType]
) -> dict[TypeKey, ValueType]:
    wanted = {
        (p.value_type.id, p.value_type.version)
        for definition in definitions
        for p in definition.properties
        if p.value_type is not None
    }
    if not wanted:
        return {}
    rows = await session.scalars(
        select(ValueTypeRow).where(tuple_(ValueTypeRow.id, ValueTypeRow.version).in_(wanted))
    )
    return {(r.id, r.version): ValueType.model_validate(r.payload) for r in rows}


async def check_cardinality(
    session: AsyncSession,
    records: Sequence[LinkRecord],
    types: dict[TypeKey, LinkType],
) -> None:
    for side, other, message in [
        ("target_id", "source", "This link type allows one source per target"),
        ("source_id", "target", "This link type allows one target per source"),
    ]:
        limited = [
            link
            for link in records
            if (definition := types.get((link.type_id, link.type_version))) is not None
            and other in CARDINALITY_LIMITS[definition.cardinality]
        ]
        if not limited:
            continue
        keys = [(link.type_id, getattr(link, side)) for link in limited]
        if len(set(keys)) != len(keys):
            raise OntologyError(message)
        column = LinkRow.target_id if side == "target_id" else LinkRow.source_id
        taken = await session.scalar(
            select(LinkRow.id)
            .where(
                tuple_(LinkRow.type_id, column).in_(keys),
                LinkRow.id.not_in([link.id for link in limited]),
            )
            .limit(1)
        )
        if taken is not None:
            raise OntologyError(message)


async def evidence(session: AsyncSession, ids: Iterable[str]) -> dict[str, Evidence]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.scalars(select(EvidenceRow).where(EvidenceRow.id.in_(wanted)))
    return {r.id: Evidence.model_validate_json(r.payload_json) for r in rows}


async def stored_objects(session: AsyncSession, ids: Iterable[str]) -> dict[str, ObjectRecord]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.scalars(
        select(ObjectRow).where(ObjectRow.id.in_(wanted)).execution_options(populate_existing=True)
    )
    return {r.id: ObjectRecord.model_validate(r.payload) for r in rows}


async def stored_candidates(
    session: AsyncSession, object_ids: Iterable[str]
) -> dict[str, PropertyAssertion]:
    wanted = set(object_ids)
    if not wanted:
        return {}
    payloads = await session.scalars(
        select(AssertionRow.payload).where(AssertionRow.object_id.in_(wanted))
    )
    found = (PropertyAssertion.model_validate(payload) for payload in payloads)
    return {candidate.id: candidate for candidate in found}


def unique(records: Sequence[ObjectRecord | PropertyAssertion | LinkRecord]) -> None:
    if len({r.id for r in records}) != len(records):
        raise OntologyError("Duplicate record identifier")


async def require_new(
    session: AsyncSession,
    model: type[ObjectRow] | type[AssertionRow] | type[LinkRow],
    ids: Iterable[str],
) -> None:
    wanted = set(ids)
    if wanted and await session.scalar(select(model.id).where(model.id.in_(wanted)).limit(1)):
        raise OntologyError("Record already exists")


def object_row(obj: ObjectRecord) -> ObjectRow:
    return ObjectRow(
        id=obj.id,
        name=obj.name,
        type_id=obj.type_id,
        type_version=obj.type_version,
        version=obj.version,
        payload=obj.model_dump(mode="json"),
        name_source_id=obj.name_source_id,
        property_sources=dict(obj.property_sources),
        description_source_id=obj.description_source_id or None,
    )


def assertion_row(assertion: PropertyAssertion, *, pinned: bool) -> AssertionRow:
    return AssertionRow(
        id=assertion.id,
        object_id=assertion.object_id,
        evidence_id=None if assertion.source is None else assertion.source.evidence_id,
        payload=assertion.model_dump(mode="json"),
        property_name=assertion.property_name,
        data_source_id=assertion.data_source_id,
        source_date=assertion.source_date,
        security_level=assertion.security_level,
        reference=assertion.reference,
        pinned=pinned,
        recorded_at=datetime.fromisoformat(assertion.recorded_at),
    )


def link_row(link: LinkRecord) -> LinkRow:
    return LinkRow(
        id=link.id,
        source_id=link.source_id,
        target_id=link.target_id,
        type_id=link.type_id,
        type_version=link.type_version,
        version=link.version,
        payload=link.model_dump(mode="json"),
        data_source_id=link.data_source_id,
    )


def text_array(values: Iterable[str]) -> Any:
    return bindparam(None, sorted(values), type_=ARRAY(String))


async def sync_pins(session: AsyncSession, records: Sequence[ObjectRecord]) -> None:
    # Unpin first: the unique index allows one pinned candidate per object and key.
    if not records:
        return
    owners = text_array(r.id for r in records)
    kept = {candidate for r in records for candidate in r.pinned.values()}
    await session.execute(
        update(AssertionRow)
        .where(
            AssertionRow.object_id == any_(owners),
            AssertionRow.pinned,
            ~(AssertionRow.id == any_(text_array(kept))),
        )
        .values(pinned=False)
        .execution_options(synchronize_session=False)
    )
    if kept:
        await session.execute(
            update(AssertionRow)
            .where(
                AssertionRow.object_id == any_(text_array(r.id for r in records)),
                AssertionRow.id == any_(text_array(kept)),
                ~AssertionRow.pinned,
            )
            .values(pinned=True)
            .execution_options(synchronize_session=False)
        )


async def write_object(
    session: AsyncSession,
    record: ObjectRecord,
    expected_version: int,
    cause: Cause,
    *,
    history: bool,
) -> None:
    payload = record.model_dump(mode="json")
    updated = await session.scalar(
        update(ObjectRow)
        .where(ObjectRow.id == record.id, ObjectRow.version == expected_version)
        .values(
            name=record.name,
            name_source_id=record.name_source_id,
            property_sources=dict(record.property_sources),
            description_source_id=record.description_source_id or None,
            type_id=record.type_id,
            type_version=record.type_version,
            version=record.version,
            payload=payload,
        )
        .returning(ObjectRow.id)
        .execution_options(synchronize_session="fetch")
    )
    if updated is None:
        raise StaleRecordError(STALE)
    if history:
        record_history(session, "object", record.id, record.version, "updated", payload, cause)


async def create_objects(
    session: AsyncSession,
    records: Sequence[ObjectRecord],
    cause: Cause,
    *,
    candidates: Sequence[PropertyAssertion] = (),
    history: bool = True,
    validated: bool = False,
) -> None:
    unique(records)
    unique(candidates)
    owners = {o.id: o for o in records}
    if any(c.object_id not in owners for c in candidates):
        raise OntologyError("Assertion object is not in the graph")
    if not validated:
        types = await object_types(session, {(o.type_id, o.type_version) for o in records})
        cited = {o.source.evidence_id for o in records if o.source} | {
            c.source.evidence_id for c in candidates if c.source
        }
        sources = await evidence(session, cited)
        limits = await value_types(session, types.values())
        for obj in records:
            validate_object(obj, types, sources, limits)
        for candidate in candidates:
            validate_assertion(candidate, owners[candidate.object_id], types, sources, limits)
    objects, made = normalize(records, candidates, cause, at=now().isoformat())
    unique(made)
    await require_new(session, ObjectRow, [o.id for o in objects])
    await require_new(session, AssertionRow, [c.id for c in made])
    for obj in objects:
        session.add(object_row(obj))
        if history:
            payload = obj.model_dump(mode="json")
            record_history(session, "object", obj.id, obj.version, "created", payload, cause)
    await session.flush()
    pins = {o.id: o.pinned for o in objects}
    for candidate in made:
        pinned = pins[candidate.object_id].get(candidate.property_name) == candidate.id
        session.add(assertion_row(candidate, pinned=pinned))
        if history:
            payload = candidate.model_dump(mode="json")
            record_history(session, "assertion", candidate.id, 1, "created", payload, cause)
    await session.flush()
    await type_violations.recompute_objects(session, ids=[o.id for o in objects])


async def add_assertions(
    session: AsyncSession,
    records: Sequence[PropertyAssertion],
    cause: Cause,
    *,
    history: bool = True,
    validated: bool = False,
) -> None:
    unique(records)
    if not records:
        return
    owners = await stored_objects(session, {a.object_id for a in records})
    if not validated:
        types = await object_types(session, {(o.type_id, o.type_version) for o in owners.values()})
        sources = await evidence(session, {a.source.evidence_id for a in records if a.source})
        limits = await value_types(session, types.values())
        for assertion in records:
            validate_assertion(assertion, owners.get(assertion.object_id), types, sources, limits)
    elif any(a.object_id not in owners for a in records):
        raise OntologyError("Assertion object is not in the graph")
    await require_new(session, AssertionRow, [a.id for a in records])
    stored = await stored_candidates(session, owners)
    current = [owners[i] for i in sorted(owners)]
    objects, made = normalize(
        current, [*stored.values(), *records], cause, at=now().isoformat(), stored=stored
    )
    for candidate in made:
        if candidate.id in stored:
            continue
        pinned = owners[candidate.object_id].pinned.get(candidate.property_name) == candidate.id
        session.add(assertion_row(candidate, pinned=pinned))
        if history:
            payload = candidate.model_dump(mode="json")
            record_history(session, "assertion", candidate.id, 1, "created", payload, cause)
    await session.flush()
    changed = [o for o in objects if not same(o, owners[o.id])]
    for obj in changed:
        previous = owners[obj.id].version
        following = obj.model_copy(update={"version": previous + 1})
        await write_object(session, following, previous, cause, history=history)
    await sync_pins(session, [o for o in changed if o.pinned != owners[o.id].pinned])
    if changed:
        await type_violations.recompute_objects(session, ids=[o.id for o in changed])
    await session.flush()


async def add_links(
    session: AsyncSession,
    records: Sequence[LinkRecord],
    cause: Cause,
    *,
    history: bool = True,
    validated: bool = False,
) -> None:
    unique(records)
    records = [
        link if link.data_source_id else link.model_copy(update={"data_source_id": cause.source_id})
        for link in records
    ]
    if not validated:
        ends = await stored_objects(
            session, {i for link in records for i in (link.source_id, link.target_id)}
        )
        types = await link_types(session, {(link.type_id, link.type_version) for link in records})
        cited = {i for link in records for i in link.evidence_ids} | {
            link.source.evidence_id for link in records if link.source
        }
        sources = await evidence(session, cited)
        limits = await value_types(session, types.values())
        for link in records:
            validate_link(
                link, ends.get(link.source_id), ends.get(link.target_id), types, sources, limits
            )
        await check_cardinality(session, records, types)
    await require_new(session, LinkRow, [link.id for link in records])
    for link in records:
        session.add(link_row(link))
        if history:
            payload = link.model_dump(mode="json")
            record_history(session, "link", link.id, link.version, "created", payload, cause)
    await session.flush()
    await type_violations.recompute_links(session, type_ids={r.type_id for r in records})


async def pin_value(
    session: AsyncSession,
    object_id: str,
    assertion_id: str,
    expected_version: int,
    cause: Cause,
) -> ObjectRecord:
    row = await session.get(ObjectRow, object_id, populate_existing=True)
    if row is None or row.version != expected_version:
        raise StaleRecordError(STALE)
    record = ObjectRecord.model_validate(row.payload)
    payloads = await session.scalars(
        select(AssertionRow.payload).where(AssertionRow.object_id == object_id)
    )
    found = (PropertyAssertion.model_validate(payload) for payload in payloads)
    chosen = next((c for c in found if c.id == assertion_id), None)
    if chosen is None:
        raise StaleRecordError(STALE)
    key = chosen.property_name
    changes: dict[str, Any] = {
        "pinned": {**record.pinned, key: chosen.id},
        "version": record.version + 1,
    }
    if key == NAME_KEY:
        changes |= {"name": check_name(chosen.value), "name_source_id": chosen.data_source_id}
    else:
        changes |= {
            "properties": {**record.properties, key: chosen.value},
            "property_sources": {**record.property_sources, key: chosen.data_source_id},
        }
    pinned = record.model_copy(update=changes)
    types = await object_types(session, [(pinned.type_id, pinned.type_version)])
    sources = await evidence(session, [pinned.source.evidence_id] if pinned.source else [])
    validate_object(pinned, types, sources, await value_types(session, types.values()))
    await write_object(session, pinned, expected_version, cause, history=True)
    await sync_pins(session, [pinned])
    await type_violations.recompute_objects(session, ids=[object_id])
    await session.flush()
    return pinned


async def overwrite_object(
    session: AsyncSession,
    record: ObjectRecord,
    expected_version: int,
    cause: Cause,
    *,
    history: bool = True,
) -> None:
    await write_object(session, record, expected_version, cause, history=history)
    await sync_pins(session, [record])
    await type_violations.recompute_objects(session, ids=[record.id])


async def overwrite_link(
    session: AsyncSession,
    record: LinkRecord,
    expected_version: int,
    cause: Cause,
    *,
    history: bool = True,
) -> None:
    payload = record.model_dump(mode="json")
    updated = await session.scalar(
        update(LinkRow)
        .where(LinkRow.id == record.id, LinkRow.version == expected_version)
        .values(
            source_id=record.source_id,
            target_id=record.target_id,
            type_id=record.type_id,
            type_version=record.type_version,
            version=record.version,
            payload=payload,
            data_source_id=record.data_source_id,
        )
        .returning(LinkRow.id)
        .execution_options(synchronize_session="fetch")
    )
    if updated is None:
        raise StaleRecordError("Link changed; reload before saving")
    await type_violations.recompute_links(session, type_ids=[record.type_id])
    if history:
        record_history(session, "link", record.id, record.version, "updated", payload, cause)


async def delete_records(
    session: AsyncSession,
    kind: RecordKind,
    ids: Iterable[str],
    cause: Cause,
    *,
    history: bool = True,
) -> None:
    wanted = set(ids)
    if not wanted:
        return
    if kind == "object":
        dependent_assertions = await session.scalars(
            select(AssertionRow.id).where(AssertionRow.object_id.in_(wanted))
        )
        await delete_records(
            session, "assertion", list(dependent_assertions), cause, history=history
        )
        dependent_links = await session.scalars(
            select(LinkRow.id).where(LinkRow.source_id.in_(wanted) | LinkRow.target_id.in_(wanted))
        )
        await delete_records(session, "link", list(dependent_links), cause, history=history)
    model = {"object": ObjectRow, "link": LinkRow, "assertion": AssertionRow}[kind]
    versions: dict[str, int] = {}
    touched: set[str] = set()
    if kind == "assertion":
        versions = dict.fromkeys(
            await session.scalars(select(AssertionRow.id).where(AssertionRow.id.in_(wanted))),
            1,
        )
    else:
        versioned = ObjectRow if kind == "object" else LinkRow
        rows = await session.execute(
            select(versioned.id, versioned.version, versioned.type_id).where(
                versioned.id.in_(wanted)
            )
        )
        found = rows.tuples().all()
        versions = {record_id: version for record_id, version, _ in found}
        touched = {type_id for _, _, type_id in found}
    await session.execute(
        delete(model).where(model.id.in_(versions)).execution_options(synchronize_session="fetch")
    )
    if kind != "assertion":
        await type_violations.forget(session, kind, versions)
    if kind == "link":
        await type_violations.recompute_links(session, type_ids=touched)
    if history:
        for record_id in sorted(versions):
            record_history(session, kind, record_id, versions[record_id], "deleted", None, cause)
    await session.flush()


async def replace_types(session: AsyncSession, snapshot: OntologySnapshot) -> None:
    pairs: list[tuple[VersionedRow, Sequence[TypeDefinition]]] = [
        (ObjectTypeRow, snapshot.object_types),
        (LinkTypeRow, snapshot.link_types),
        (ValueTypeRow, snapshot.value_types),
        (InterfaceRow, snapshot.interfaces),
    ]
    for model, definitions in pairs:
        for definition in definitions:
            existing = await session.get(model, (definition.id, definition.version))
            payload = definition.model_dump(mode="json")
            if existing and type(definition).model_validate(existing.payload) != definition:
                raise OntologyError("Type versions are immutable; create a new version")
            if existing is None:
                session.add(
                    model(
                        id=definition.id,
                        version=definition.version,
                        payload=payload,
                    )
                )
    await session.flush()
    for kind, definitions in [
        ("object", snapshot.object_types),
        ("link", snapshot.link_types),
        ("value", snapshot.value_types),
        ("interface", snapshot.interfaces),
    ]:
        ids = sorted({d.id for d in definitions})
        if ids:
            await session.execute(
                insert(TypeStateRow)
                .values(
                    [
                        {
                            "type_kind": kind,
                            "type_id": type_id,
                            "status": "active",
                            "revision": 0,
                            "updated_by": "system",
                        }
                        for type_id in ids
                    ]
                )
                .on_conflict_do_nothing()
            )


async def replace_ontology(
    session: AsyncSession,
    workspace: Workspace,
    cause: Cause,
    *,
    history: bool = True,
) -> None:
    """Make the stored graph equal to the workspace's, writing only the differences.

    For whole-graph operations (setup, seed, import, rollback, reset, restore); reviewed
    changes to individual records use the functions above.
    """
    snapshot = workspace.ontology or EMPTY
    validate_snapshot(snapshot, workspace)
    await replace_types(session, snapshot)
    stored: dict[RecordKind, dict[str, dict[str, JsonValue]]] = {}
    for kind, model in [("object", ObjectRow), ("link", LinkRow), ("assertion", AssertionRow)]:
        rows = await session.execute(select(model.id, model.payload))
        stored[kind] = dict(rows.tuples().all())
    kept = {i: PropertyAssertion.model_validate(p) for i, p in stored["assertion"].items()}

    def described(obj: ObjectRecord) -> ObjectRecord:
        previous = stored["object"].get(obj.id)
        if obj.description_source_id or not obj.description or previous is None:
            return obj
        source = previous.get("description_source_id")
        if previous.get("description") != obj.description or not isinstance(source, str):
            return obj
        return obj.model_copy(update={"description_source_id": source})

    objects, candidates = normalize(
        [described(o) for o in snapshot.objects],
        snapshot.assertions,
        cause,
        at=now().isoformat(),
        stored=kept,
    )

    def link_source(link: LinkRecord) -> str:
        previous = stored["link"].get(link.id)
        source = previous.get("data_source_id") if previous is not None else None
        return source if isinstance(source, str) and source else cause.source_id

    links = [
        link
        if link.data_source_id
        else link.model_copy(update={"data_source_id": link_source(link)})
        for link in snapshot.links
    ]
    target_objects = {o.id: o for o in objects}
    target_links = {link.id: link for link in links}
    target_candidates = {c.id: c for c in candidates}

    def changed(kind: RecordKind, record: ObjectRecord | LinkRecord | PropertyAssertion) -> bool:
        current = type(record).model_validate(stored[kind][record.id])
        return not same(current, record, exclude={"version"})

    stale = {
        i
        for i in stored["assertion"]
        if i not in target_candidates or changed("assertion", target_candidates[i])
    }
    await delete_records(session, "assertion", stale, cause, history=history)
    await delete_records(
        session,
        "link",
        [i for i in stored["link"] if i not in target_links],
        cause,
        history=history,
    )
    await delete_records(
        session,
        "object",
        [i for i in stored["object"] if i not in target_objects],
        cause,
        history=history,
    )
    rewritten: list[ObjectRecord] = []
    for obj in objects:
        if obj.id in stored["object"] and changed("object", obj):
            current = int(str(stored["object"][obj.id].get("version", 1)))
            following = obj.model_copy(update={"version": current + 1})
            await write_object(session, following, current, cause, history=history)
            rewritten.append(following)
    await sync_pins(session, rewritten)
    new = {o.id for o in objects if o.id not in stored["object"]}
    await create_objects(
        session,
        [o for o in objects if o.id in new],
        cause,
        candidates=[c for c in candidates if c.object_id in new],
        history=history,
        validated=True,
    )
    for link in links:
        if link.id in stored["link"] and changed("link", link):
            current = int(str(stored["link"][link.id].get("version", 1)))
            following = link.model_copy(update={"version": current + 1})
            await overwrite_link(session, following, current, cause, history=history)
    await add_links(
        session,
        [link for link in links if link.id not in stored["link"]],
        cause,
        history=history,
        validated=True,
    )
    await add_assertions(
        session,
        [
            c
            for c in candidates
            if c.object_id not in new and (c.id not in stored["assertion"] or c.id in stale)
        ],
        cause,
        history=history,
        validated=True,
    )
    await type_violations.recompute_everything(session)
