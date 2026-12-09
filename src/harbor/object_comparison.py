# One two-object comparison for both the graph's Compare tab and the assistant. Values compare
# as canonical JSON, so true, 1, 1.0 and "1" all differ, and a stored null differs from an
# absent property. Each side shows the values its reader sees; a displayed value cites the
# readable candidates that record exactly it with a proof, as stored (the assistant tool
# re-verifies quotes), and unreadable values appear nowhere. Each object's links are read up to
# MAX_LINKS, by id.
import json
from collections.abc import Iterable
from typing import Any, Final

from sqlalchemy import Select, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import object_sets, source_policy
from harbor.object_comparison_contracts import (
    Classification,
    ComparisonRequest,
    LinkSummary,
    NeighbourRef,
    ObjectComparison,
    ObjectSummary,
    PropertyRow,
    ValueCell,
    ValueSource,
)
from harbor.ontology_contracts import (
    LinkRecord,
    ObjectRecord,
    PropertyAssertion,
    PropertyValue,
    SourceReference,
)
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.source_policy import Visibility, reader_name_sql

STATEMENT_TIMEOUT: Final = object_sets.STATEMENT_TIMEOUT
MAX_LINKS: Final = 500
MAX_LINKED: Final = 100
MAX_DIRECT: Final = 20
MAX_SOURCES: Final = 5


class ObjectNotFound(LookupError):
    """Either object is unknown or hidden from the viewer; callers must not say which."""


def canonical(value: PropertyValue) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def cited(source: SourceReference, assertion_id: str | None = None) -> ValueSource:
    return ValueSource(
        assertion_id=assertion_id,
        evidence_id=source.evidence_id,
        evidence_version=source.version,
        locator=source.locator,
        quote=source.quote,
    )


def cell(record: ObjectRecord, name: str, assertions: list[PropertyAssertion]) -> ValueCell | None:
    if name not in record.properties:
        return None
    value = record.properties[name]
    shown = canonical(value)
    recorded = [a for a in assertions if a.property_name == name]
    proved = [
        cited(a.source, a.id)
        for a in recorded
        if a.source is not None and canonical(a.value) == shown
    ]
    return ValueCell(
        value=value,
        sources=proved[:MAX_SOURCES],
        other_values=len({canonical(a.value) for a in recorded} - {shown}),
    )


def classify(left: ValueCell | None, right: ValueCell | None) -> Classification:
    if left is None:
        return "right_only"
    if right is None:
        return "left_only"
    return "same" if canonical(left.value) == canonical(right.value) else "different"


def summary(record: ObjectRecord) -> ObjectSummary:
    return ObjectSummary(
        id=record.id,
        name=record.name,
        type_id=record.type_id,
        type_version=record.type_version,
        version=record.version,
        source=cited(record.source) if record.source else None,
    )


def link_lineage(links: Iterable[LinkRecord | LinkSummary]) -> tuple[str, ...]:
    """Every evidence id these links cite: their evidence and their own source."""
    return tuple(
        dict.fromkeys(
            evidence_id
            for link in links
            for evidence_id in (
                *link.evidence_ids,
                *((link.source.evidence_id,) if link.source else ()),
            )
        )
    )


def link_summary(link: LinkRecord) -> LinkSummary:
    return LinkSummary(
        id=link.id,
        type_id=link.type_id,
        source_id=link.source_id,
        target_id=link.target_id,
        evidence_ids=link.evidence_ids,
        source=cited(link.source) if link.source else None,
    )


def links_of(object_id: str) -> Select[Any]:
    return select(LinkRow).where(
        or_(LinkRow.source_id == object_id, LinkRow.target_id == object_id),
    )


async def read_links(
    session: AsyncSession, visibility: Visibility, object_id: str
) -> tuple[list[LinkRecord], bool]:
    statement = visibility.links(links_of(object_id), LinkRow)
    found = await source_policy.read_links(
        session, visibility, statement.order_by(LinkRow.id).limit(MAX_LINKS + 1)
    )
    return found[:MAX_LINKS], len(found) > MAX_LINKS


def far_ends(links: list[LinkRecord], object_id: str) -> set[str]:
    return {link.target_id if link.source_id == object_id else link.source_id for link in links}


async def linked_objects(
    session: AsyncSession, visibility: Visibility, object_ids: set[str]
) -> list[ObjectRecord]:
    if not object_ids:
        return []
    statement = select(ObjectRow).where(ObjectRow.id.in_(sorted(object_ids)))
    return await source_policy.read_objects(
        session,
        visibility,
        visibility.objects(statement, ObjectRow)
        .order_by(reader_name_sql(ObjectRow, visibility.readable), ObjectRow.id)
        .limit(MAX_LINKED + 1),
    )


async def comparison(
    session: AsyncSession, visibility: Visibility, request: ComparisonRequest
) -> ObjectComparison:
    left = await object_sets.get_object(session, visibility, request.left_id)
    right = await object_sets.get_object(session, visibility, request.right_id)
    if left is None or right is None:
        raise ObjectNotFound("Object not found")
    left_assertions = await object_sets.visible_assertions(session, visibility, left.id)
    right_assertions = await object_sets.visible_assertions(session, visibility, right.id)
    left_links, left_capped = await read_links(session, visibility, left.id)
    right_links, right_capped = await read_links(session, visibility, right.id)
    rows = []
    for name in sorted(left.properties.keys() | right.properties.keys()):
        left_cell = cell(left, name, left_assertions)
        right_cell = cell(right, name, right_assertions)
        rows.append(
            PropertyRow(
                property=name,
                classification=classify(left_cell, right_cell),
                left=left_cell,
                right=right_cell,
            )
        )
    ends = {left.id, right.id}
    between = {link.id: link for link in [*left_links, *right_links]}
    direct = sorted(
        (link for link in between.values() if {link.source_id, link.target_id} == ends),
        key=lambda link: link.id,
    )
    shared = (far_ends(left_links, left.id) & far_ends(right_links, right.id)) - ends
    neighbours = await linked_objects(session, visibility, shared)
    joining: dict[str, list[LinkRecord]] = {}
    for link in sorted(between.values(), key=lambda link: link.id):
        for end in {link.source_id, link.target_id} - ends:
            joining.setdefault(end, []).append(link)
    return ObjectComparison(
        left=summary(left),
        right=summary(right),
        rows=rows,
        linked_to_both=[
            NeighbourRef(
                id=record.id,
                name=record.name,
                type_id=record.type_id,
                source=cited(record.source) if record.source else None,
                lineage=link_lineage(joining.get(record.id, ())),
            )
            for record in neighbours[:MAX_LINKED]
        ],
        linked_truncated=len(neighbours) > MAX_LINKED,
        direct_links=[link_summary(link) for link in direct[:MAX_DIRECT]],
        links_truncated=left_capped or right_capped or len(direct) > MAX_DIRECT,
    )


async def compare_objects(
    session: AsyncSession, visibility: Visibility, request: ComparisonRequest
) -> ObjectComparison:
    await session.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    try:
        return await comparison(session, visibility, request)
    except DBAPIError as error:
        if str(getattr(error.orig, "sqlstate", "")) == "57014":
            raise object_sets.ObjectQueryTimeout("Comparison took too long") from None
        raise
