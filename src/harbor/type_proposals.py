import json
import re

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import type_store
from harbor.action_contracts import DefinitionError
from harbor.ontology_contracts import (
    DEFINITIONS,
    ChangeReason,
    Classification,
    Interface,
    LinkType,
    ObjectType,
    TypeChange,
    TypeDefinition,
    TypeStatus,
    ValueType,
)
from harbor.requests import TypeChangeRequest
from harbor.type_changes import classify, validate_value_type

SUBJECT_KINDS = {
    "object_type": "object",
    "link_type": "link",
    "value_type": "value",
    "interface": "interface",
}
DEFINITION_LIMIT = 64 * 1024
PROPERTY_LIMIT = 200
PROPERTY_NAME = r"^[a-z][a-z0-9_]{0,39}$"


def invalid(path: str, message: str, rule: str = "invalid") -> HTTPException:
    location = f"definition.{path}" if path else "definition"
    return HTTPException(422, {"path": location, "message": message, "rule": rule})


def parse(request: TypeChangeRequest) -> TypeDefinition:
    if request.definition is None:
        raise invalid("", "A definition is required")
    if len(json.dumps(request.definition)) > DEFINITION_LIMIT:
        raise invalid("", "Definitions are limited to 64 KB")
    properties = request.definition.get("properties")
    if isinstance(properties, list) and len(properties) > PROPERTY_LIMIT:
        raise invalid("properties", f"Definitions are limited to {PROPERTY_LIMIT} properties")
    try:
        return DEFINITIONS[request.type_kind].model_validate(request.definition)
    except ValidationError as exc:
        error = exc.errors()[0]
        path = ".".join(str(part) for part in error["loc"])
        raise invalid(path, error["msg"]) from exc


async def references(
    session: AsyncSession,
) -> tuple[dict[tuple[str, int], ValueType], dict[tuple[str, int], Interface]]:
    values = await type_store.all_versions(session, "value")
    interfaces = await type_store.all_versions(session, "interface")
    return (
        {
            (d.id, d.version): d
            for found in values.values()
            for d in found
            if isinstance(d, ValueType)
        },
        {
            (d.id, d.version): d
            for found in interfaces.values()
            for d in found
            if isinstance(d, Interface)
        },
    )


async def check_shape(
    session: AsyncSession, after: TypeDefinition, before: TypeDefinition | None
) -> None:
    if isinstance(after, ValueType):
        try:
            validate_value_type(after)
        except DefinitionError as exc:
            raise invalid(exc.path, exc.message) from exc
        return
    known = (
        {p.name for p in before.properties}
        if isinstance(before, ObjectType | LinkType | Interface)
        else set()
    )
    if len({p.name for p in after.properties}) != len(after.properties):
        raise invalid("properties", "Property names must be distinct", "duplicate")
    objects = await type_store.all_versions(session, "object")
    kinds = {
        p.name: (d.id, p.kind)
        for found in objects.values()
        for d in found[-1:]
        if isinstance(d, ObjectType) and d.id != after.id
        for p in d.properties
    }
    for index, prop in enumerate(after.properties):
        if prop.name in known:
            continue
        if not re.fullmatch(PROPERTY_NAME, prop.name):
            raise invalid(
                f"properties.{index}.name", "Use lowercase letters, digits and underscores"
            )
        other = kinds.get(prop.name)
        if isinstance(after, ObjectType) and other and other[1] != prop.kind:
            raise invalid(
                f"properties.{index}.kind",
                f"{prop.name} is already {'an' if other[1][0] in 'aeiou' else 'a'} {other[1]} "
                f"property on {other[0]}",
                "kind",
            )
    if isinstance(after, LinkType):
        names = set(objects)
        for index, pair in enumerate(after.allowed_pairs):
            for side in ("source", "target"):
                if getattr(pair, side) not in names:
                    raise invalid(
                        f"allowed_pairs.{index}.{side}",
                        f"Unknown object type {getattr(pair, side)}",
                    )


def first_refusal(classification: Classification) -> ChangeReason | None:
    return next((r for r in classification.reasons if r.kind == "refused"), None)


def schema_part_classification(
    before: TypeDefinition | None, after: TypeDefinition
) -> Classification:
    if before is None:
        return Classification(
            kind="compatible",
            reasons=[
                ChangeReason(path="", rule="new", message=f"New {after.id}", kind="compatible")
            ],
        )
    reasons = [
        ChangeReason(
            path="",
            rule="version",
            message="Types adopt this version through their own change",
            kind="compatible",
        )
    ]
    if after.id != before.id:
        reasons.append(
            ChangeReason(path="id", rule="identity", message="Ids never change", kind="refused")
        )
    if after.version != before.version + 1:
        reasons.append(
            ChangeReason(
                path="version",
                rule="version",
                message=f"The next version is {before.version + 1}",
                kind="refused",
            )
        )
    if isinstance(before, ValueType) and isinstance(after, ValueType) and before.base != after.base:
        reasons.append(
            ChangeReason(
                path="base", rule="kind", message="The base kind cannot change", kind="refused"
            )
        )
    refused = any(r.kind == "refused" for r in reasons)
    return Classification(kind="refused" if refused else "compatible", reasons=reasons)


async def prepare_type_change(session: AsyncSession, request: TypeChangeRequest) -> TypeChange:
    kind = request.type_kind
    current = await type_store.latest(session, kind, request.type_id)
    status: TypeStatus | None = await type_store.status_of(session, kind, request.type_id)
    if request.subject == "status":
        return status_change(request, current, status)
    if SUBJECT_KINDS[request.subject] != kind:
        raise HTTPException(422, "The subject does not match the type kind")
    if request.base_version == 0:
        taken = current is not None
        if kind in {"object", "link"}:
            other = "link" if kind == "object" else "object"
            taken = taken or await type_store.latest(session, other, request.type_id) is not None
        if taken:
            raise HTTPException(409, "That id is taken")
    elif current is None:
        raise HTTPException(404, "Type not found")
    elif current.version != request.base_version:
        raise HTTPException(409, "This type has a newer version; reload")
    after = parse(request)
    if after.id != request.type_id:
        raise invalid("id", "The id must match the type being changed", "identity")
    if after.version != request.base_version + 1:
        raise invalid("version", f"The next version is {request.base_version + 1}", "version")
    await check_shape(session, after, current)
    if isinstance(after, ObjectType | LinkType) and isinstance(
        current, ObjectType | LinkType | None
    ):
        value_types, interfaces = await references(session)
        classification = classify(current, after, value_types=value_types, interfaces=interfaces)
    else:
        classification = schema_part_classification(current, after)
    refusal = first_refusal(classification)
    if refusal is not None:
        raise invalid(refusal.path, refusal.message, refusal.rule)
    new = current is None
    return TypeChange(
        subject=request.subject,
        type_kind=kind,
        type_id=request.type_id,
        base_version=request.base_version,
        before=current,
        after=after,
        status_before=status,
        status_after=("experimental" if kind in {"object", "link"} else "active")
        if new
        else status,
        classification=classification,
        reason=request.reason,
    )


def status_change(
    request: TypeChangeRequest, current: TypeDefinition | None, status: TypeStatus | None
) -> TypeChange:
    if current is None:
        raise HTTPException(404, "Type not found")
    if request.status is None:
        raise HTTPException(422, "Choose a status")
    if current.version != request.base_version:
        raise HTTPException(409, "This type has a newer version; reload")
    before = status or "active"
    if request.status == before:
        raise HTTPException(409, "No change")
    if before == "deprecated" and request.status == "experimental":
        raise HTTPException(422, "A deprecated type can only return to active")
    return TypeChange(
        subject="status",
        type_kind=request.type_kind,
        type_id=request.type_id,
        base_version=request.base_version,
        before=current,
        status_before=before,
        status_after=request.status,
        classification=Classification(
            kind="compatible",
            reasons=[
                ChangeReason(
                    path="status",
                    rule="status",
                    message=f"{before.title()} → {request.status.title()}",
                    kind="compatible",
                )
            ],
        ),
        reason=request.reason,
    )
