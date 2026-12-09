import json
from collections import Counter
from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING, Any

from pydantic import JsonValue
from sqlalchemy import ARRAY, ColumnElement, String, any_, bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.ontology_contracts import (
    CARDINALITY_LIMITS,
    LinkType,
    ObjectType,
    PropertyDefinition,
    PropertyValue,
    ValueType,
)
from harbor.ontology_contracts import Violation as ContractViolation
from harbor.ontology_rows import LinkRow, LinkTypeRow, ObjectRow, ObjectTypeRow
from harbor.type_changes import check_value, describe_violation
from harbor.type_rows import ValueTypeRow, ViolationRow

if TYPE_CHECKING:
    from harbor.source_policy import Visibility

TypeKey = tuple[str, int]
Violation = tuple[str, str, str, str, dict[str, JsonValue]]
LINK = "_link"

# Every statement is scoped either to one type or to listed records; violations are derived
# from the stored records and their own type versions, never written by anything else.
DELETE_OBJECTS = text(
    """
    DELETE FROM ontology_violations v
    WHERE v.record_kind = 'object'
        AND (CAST(:type AS text) IS NULL OR v.record_id IN (
            SELECT r.id FROM ontology_objects r WHERE r.type_id = :type))
    """
)
DELETE_RECORDS = text(
    """
    DELETE FROM ontology_violations v
    WHERE v.record_kind = :kind
        AND v.record_id = ANY(CAST(:ids AS text[]))
    """
)
OBJECTS = text(
    """
    SELECT o.id, o.type_id, o.type_version, o.payload -> 'properties'
    FROM ontology_objects o
    WHERE (CAST(:type AS text) IS NULL OR o.type_id = :type)
        AND (CAST(:ids AS text[]) IS NULL OR o.id = ANY(CAST(:ids AS text[])))
    """
)
DELETE_LINKS = text(
    """
    DELETE FROM ontology_violations v
    WHERE v.record_kind = 'link'
        AND (CAST(:types AS text[]) IS NULL OR v.record_id IN (
            SELECT l.id FROM ontology_links l
            WHERE l.type_id = ANY(CAST(:types AS text[]))))
    """
)
# Pair and cardinality rules for every link of the scoped types in one statement: each link is
# judged by its own type version; cardinality counts links of the type sharing an endpoint.
LINK_RULES = text(
    """
    WITH defs AS (
        SELECT * FROM unnest(
            CAST(:types AS text[]), CAST(:versions AS integer[]), CAST(:one_source AS boolean[]),
            CAST(:one_target AS boolean[]), CAST(:cardinalities AS text[])
        ) AS d(type_id, version, one_source, one_target, cardinality)
    ),
    pairs AS (
        SELECT * FROM unnest(
            CAST(:pair_types AS text[]), CAST(:pair_versions AS integer[]),
            CAST(:pair_sources AS text[]), CAST(:pair_targets AS text[])
        ) AS p(type_id, version, source, target)
    ),
    scoped AS (
        SELECT l.id, l.type_id, l.type_version, l.source_id, l.target_id,
            count(*) OVER (PARTITION BY l.type_id, l.target_id) AS sources,
            count(*) OVER (PARTITION BY l.type_id, l.source_id) AS targets
        FROM ontology_links l
        WHERE (CAST(:scope AS text[]) IS NULL OR l.type_id = ANY(CAST(:scope AS text[])))
    )
    INSERT INTO ontology_violations (record_kind, record_id, property, rule, detail)
    SELECT 'link', s.id, '_link', 'pair', jsonb_build_object(
        'message', so.type_id || ' → ' || t.type_id || ' is no longer an allowed pair')
    FROM scoped s
    JOIN defs d ON d.type_id = s.type_id AND d.version = s.type_version
    JOIN ontology_objects so ON so.id = s.source_id
    JOIN ontology_objects t ON t.id = s.target_id
    WHERE NOT EXISTS (
        SELECT 1 FROM pairs p
        WHERE p.type_id = s.type_id AND p.version = s.type_version
            AND p.source = so.type_id AND p.target = t.type_id
    )
    UNION ALL
    SELECT 'link', s.id, '_link', 'cardinality', jsonb_build_object(
        'message', 'More links than ' || d.cardinality || ' allows')
    FROM scoped s
    JOIN defs d ON d.type_id = s.type_id AND d.version = s.type_version
    WHERE (d.one_source AND s.sources > 1) OR (d.one_target AND s.targets > 1)
    ON CONFLICT DO NOTHING
    """
)
LINK_PROPERTIES = text(
    """
    SELECT l.id, l.type_id, l.type_version, l.payload -> 'properties'
    FROM ontology_links l
    WHERE l.type_id = ANY(CAST(:types AS text[]))
    """
)
INSERT = text(
    """
    INSERT INTO ontology_violations (record_kind, record_id, property, rule, detail)
    SELECT kind, record_id, property, rule, CAST(detail AS jsonb)
    FROM unnest(
        CAST(:kinds AS text[]), CAST(:ids AS text[]), CAST(:properties AS text[]),
        CAST(:rules AS text[]), CAST(:details AS text[])
    ) AS v(kind, record_id, property, rule, detail)
    ON CONFLICT DO NOTHING
    """
)


async def definitions(
    session: AsyncSession,
) -> tuple[dict[TypeKey, ObjectType], dict[TypeKey, LinkType], dict[TypeKey, ValueType]]:
    objects = {
        (r.id, r.version): ObjectType.model_validate(r.payload)
        for r in await session.scalars(select(ObjectTypeRow))
    }
    links = {
        (r.id, r.version): LinkType.model_validate(r.payload)
        for r in await session.scalars(select(LinkTypeRow))
    }
    values = {
        (r.id, r.version): ValueType.model_validate(r.payload)
        for r in await session.scalars(select(ValueTypeRow))
    }
    return objects, links, values


def property_violations(
    kind: str,
    record_id: str,
    properties: list[PropertyDefinition],
    values: Mapping[str, PropertyValue] | None,
    value_types: Mapping[TypeKey, ValueType],
) -> list[Violation]:
    found: list[Violation] = []
    stored = values or {}
    for prop in properties:
        if prop.name not in stored:
            continue
        value = stored[prop.name]
        reference = prop.value_type
        value_type = value_types.get((reference.id, reference.version)) if reference else None
        if reference is not None and value_type is None:
            continue
        for rule in check_value(prop, value, value_types):
            found.append(
                (
                    kind,
                    record_id,
                    prop.name,
                    rule,
                    {
                        "value": value,
                        "message": describe_violation(rule, value, value_type),
                        "value_type": None
                        if value_type is None
                        else {
                            "id": value_type.id,
                            "version": value_type.version,
                            "label": value_type.label,
                        },
                    },
                )
            )
    return found


def label(value_type: ValueType) -> dict[str, JsonValue]:
    return {"id": value_type.id, "version": value_type.version, "label": value_type.label}


async def insert(session: AsyncSession, found: list[Violation]) -> None:
    if not found:
        return
    await session.execute(
        INSERT,
        {
            "kinds": [v[0] for v in found],
            "ids": [v[1] for v in found],
            "properties": [v[2] for v in found],
            "rules": [v[3] for v in found],
            "details": [json.dumps(v[4]) for v in found],
        },
    )


async def recompute_objects(
    session: AsyncSession,
    *,
    type_id: str | None = None,
    ids: Collection[str] | None = None,
) -> None:
    scoped = None if ids is None else sorted(ids)
    if scoped is None:
        await session.execute(DELETE_OBJECTS, {"type": type_id})
    else:
        await session.execute(DELETE_RECORDS, {"kind": "object", "ids": scoped})
    object_types, _, value_types = await definitions(session)
    found: list[Violation] = []
    rows = await session.execute(OBJECTS, {"type": type_id, "ids": scoped})
    for record_id, record_type, version, values in rows.tuples():
        definition = object_types.get((record_type, version))
        if definition is not None:
            found += property_violations(
                "object", record_id, definition.properties, values, value_types
            )
    await insert(session, found)


async def recompute_links(
    session: AsyncSession, *, type_ids: Collection[str] | None = None
) -> None:
    scoped = None if type_ids is None else sorted(type_ids)
    if scoped is not None and not scoped:
        return
    await session.execute(DELETE_LINKS, {"types": scoped})
    _, link_types, value_types = await definitions(session)
    rules = [d for d in link_types.values() if scoped is None or d.id in scoped]
    if not rules:
        return
    limits = [CARDINALITY_LIMITS[d.cardinality] for d in rules]
    pairs = [(d, pair) for d in rules for pair in d.allowed_pairs]
    await session.execute(
        LINK_RULES,
        {
            "scope": scoped,
            "types": [d.id for d in rules],
            "versions": [d.version for d in rules],
            "one_source": ["source" in found for found in limits],
            "one_target": ["target" in found for found in limits],
            "cardinalities": [d.cardinality.replace("_", " ") for d in rules],
            "pair_types": [d.id for d, _ in pairs],
            "pair_versions": [d.version for d, _ in pairs],
            "pair_sources": [pair.source for _, pair in pairs],
            "pair_targets": [pair.target for _, pair in pairs],
        },
    )
    typed = sorted({d.id for d in rules if d.properties})
    if not typed:
        return
    rows = await session.execute(LINK_PROPERTIES, {"types": typed})
    found: list[Violation] = []
    for record_id, record_type, version, values in rows.tuples():
        definition = link_types.get((record_type, version))
        if definition is not None:
            found += property_violations(
                "link", record_id, definition.properties, values, value_types
            )
    await insert(session, found)


async def recompute_everything(session: AsyncSession) -> None:
    await recompute_objects(session)
    await recompute_links(session)


async def forget(session: AsyncSession, kind: str, ids: Collection[str]) -> None:
    if ids:
        await session.execute(
            text(
                "DELETE FROM ontology_violations WHERE record_kind = :kind "
                "AND record_id = ANY(CAST(:ids AS text[]))"
            ),
            {"kind": kind, "ids": sorted(ids)},
        )


def readable_primary(table: Any, readable: frozenset[str]) -> ColumnElement[bool]:
    """The violated property's primary value comes from a data source the reader reads."""
    sources = bindparam(None, sorted(readable), type_=ARRAY(String))
    return table.property_sources.op("->>")(ViolationRow.property) == any_(sources)


async def read(
    session: AsyncSession,
    visibility: "Visibility",
    kind: str,
    ids: Collection[str],
) -> dict[str, list[ContractViolation]]:
    """Violations of the listed records, joined through the reader's visibility.

    An object's violation shows only while the reader reads that property's primary value.
    """
    if not ids:
        return {}
    model = ObjectRow if kind == "object" else LinkRow
    statement = (
        select(
            ViolationRow.record_id, ViolationRow.property, ViolationRow.rule, ViolationRow.detail
        )
        .join(model, model.id == ViolationRow.record_id)
        .where(
            ViolationRow.record_kind == kind,
            ViolationRow.record_id.in_(sorted(ids)),
        )
        .order_by(ViolationRow.record_id, ViolationRow.property, ViolationRow.rule)
    )
    if kind == "object" and visibility.readable is not None:
        statement = statement.where(readable_primary(ObjectRow, visibility.readable))
    statement = (
        visibility.objects(statement, model)
        if kind == "object"
        else visibility.links(statement, model)
    )
    from harbor.source_policy import ALLOW_ALL

    partial = kind == "link" and visibility is not ALLOW_ALL
    found: dict[str, list[ContractViolation]] = {}
    for record_id, name, rule, detail in (await session.execute(statement)).tuples():
        if partial and rule == "cardinality":
            continue
        found.setdefault(record_id, []).append(
            ContractViolation(property=name, rule=rule, message=str(detail.get("message", rule)))
        )
    if partial:
        for record_id, message in await visible_cardinality(session, visibility, ids):
            found.setdefault(record_id, []).append(
                ContractViolation(property=LINK, rule="cardinality", message=message)
            )
        for flags in found.values():
            flags.sort(key=lambda flag: (flag.property, flag.rule))
    return found


async def visible_cardinality(
    session: AsyncSession, visibility: "Visibility", ids: Collection[str]
) -> list[tuple[str, str]]:
    """Cardinality judged only over links the viewer can see, so a flag never reveals a
    hidden link sharing an endpoint."""
    asked = (
        (
            await session.execute(
                visibility.links(
                    select(
                        LinkRow.id,
                        LinkRow.type_id,
                        LinkRow.type_version,
                        LinkRow.source_id,
                        LinkRow.target_id,
                    ).where(LinkRow.id.in_(sorted(ids)))
                )
            )
        )
        .tuples()
        .all()
    )
    if not asked:
        return []
    _, link_types, _ = await definitions(session)
    types = sorted({row[1] for row in asked})
    siblings = await session.execute(
        visibility.links(
            select(LinkRow.type_id, LinkRow.source_id, LinkRow.target_id).where(
                LinkRow.type_id.in_(types),
                LinkRow.source_id.in_(sorted({row[3] for row in asked}))
                | LinkRow.target_id.in_(sorted({row[4] for row in asked})),
            )
        )
    )
    sides: Counter[tuple[str, str, str]] = Counter()
    for type_id, source_id, target_id in siblings.tuples():
        sides[(type_id, "target", target_id)] += 1
        sides[(type_id, "source", source_id)] += 1
    flagged: list[tuple[str, str]] = []
    for link_id, type_id, version, source_id, target_id in asked:
        definition = link_types.get((type_id, version))
        if definition is None:
            continue
        limits = CARDINALITY_LIMITS[definition.cardinality]
        if ("source" in limits and sides[(type_id, "target", target_id)] > 1) or (
            "target" in limits and sides[(type_id, "source", source_id)] > 1
        ):
            flagged.append(
                (link_id, f"More links than {definition.cardinality.replace('_', ' ')} allows")
            )
    return flagged
