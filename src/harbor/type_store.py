from collections import defaultdict
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.ontology_contracts import Interface, LinkType, ObjectType, ValueType
from harbor.ontology_rows import LinkTypeRow, ObjectTypeRow
from harbor.type_contracts import Definition, TypeEntry, TypeKind, TypeRegistry, TypeStatus
from harbor.type_rows import InterfaceRow, TypeStateRow, ValueTypeRow

Row = type[ObjectTypeRow] | type[LinkTypeRow] | type[ValueTypeRow] | type[InterfaceRow]
Contract = type[ObjectType] | type[LinkType] | type[ValueType] | type[Interface]
KINDS: dict[TypeKind, tuple[Row, Contract]] = {
    "object": (ObjectTypeRow, ObjectType),
    "link": (LinkTypeRow, LinkType),
    "value": (ValueTypeRow, ValueType),
    "interface": (InterfaceRow, Interface),
}


async def versions(session: AsyncSession, kind: TypeKind, type_id: str) -> list[Definition]:
    model, contract = KINDS[kind]
    rows = await session.scalars(select(model).where(model.id == type_id).order_by(model.version))
    return [contract.model_validate(r.payload) for r in rows]


async def latest(session: AsyncSession, kind: TypeKind, type_id: str) -> Definition | None:
    model, contract = KINDS[kind]
    row = await session.scalar(
        select(model).where(model.id == type_id).order_by(model.version.desc()).limit(1)
    )
    return None if row is None else contract.model_validate(row.payload)


async def status_of(session: AsyncSession, kind: TypeKind, type_id: str) -> TypeStatus | None:
    row = await session.get(TypeStateRow, (kind, type_id))
    return None if row is None else cast(TypeStatus, row.status)


async def statuses(session: AsyncSession) -> dict[tuple[str, str], TypeStatus]:
    rows = await session.scalars(select(TypeStateRow))
    return {(r.type_kind, r.type_id): cast(TypeStatus, r.status) for r in rows}


async def all_versions(session: AsyncSession, kind: TypeKind) -> dict[str, list[Definition]]:
    model, contract = KINDS[kind]
    found: dict[str, list[Definition]] = defaultdict(list)
    for row in await session.scalars(select(model).order_by(model.id, model.version)):
        found[row.id].append(contract.model_validate(row.payload))
    return dict(found)


async def load_registry(session: AsyncSession) -> TypeRegistry:
    states = await statuses(session)
    loaded = {kind: await all_versions(session, kind) for kind in KINDS}
    current = {kind: {i: v[-1] for i, v in found.items()} for kind, found in loaded.items()}
    typed = [
        d
        for d in [*current["object"].values(), *current["link"].values()]
        if isinstance(d, ObjectType | LinkType)
    ]
    used_by: dict[str, set[str]] = defaultdict(set)
    implementers: dict[str, set[str]] = defaultdict(set)
    for definition in typed:
        for prop in definition.properties:
            if prop.value_type is not None:
                used_by[prop.value_type.id].add(definition.id)
        if isinstance(definition, ObjectType):
            for ref in definition.implements:
                implementers[ref.id].add(definition.id)

    def entries(kind: TypeKind) -> list[TypeEntry]:
        return [
            TypeEntry(
                kind=kind,
                id=type_id,
                label=found[-1].label,
                status=states.get((kind, type_id), "active"),
                latest_version=found[-1].version,
                versions=[d.version for d in found],
                definition=found[-1],
                implementers=sorted(implementers[type_id]) if kind == "interface" else [],
                used_by=sorted(used_by[type_id]) if kind == "value" else [],
            )
            for type_id, found in loaded[kind].items()
        ]

    return TypeRegistry(
        object_types=entries("object"),
        link_types=entries("link"),
        value_types=entries("value"),
        interfaces=entries("interface"),
    )
