from collections.abc import Iterable

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.ontology_contracts import (
    Interface,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    ValueType,
)
from harbor.ontology_rows import AssertionRow, LinkRow, LinkTypeRow, ObjectRow, ObjectTypeRow
from harbor.schemas import Workspace
from harbor.source_policy import Visibility, candidate_list, read_links, read_objects
from harbor.type_rows import InterfaceRow, ValueTypeRow


async def load_ontology(session: AsyncSession, workspace: Workspace) -> Workspace:
    objects = [
        ObjectRecord.model_validate(r.payload)
        for r in await session.scalars(select(ObjectRow).order_by(ObjectRow.id))
    ]
    links = [
        LinkRecord.model_validate(r.payload)
        for r in await session.scalars(select(LinkRow).order_by(LinkRow.id))
    ]
    snapshot = OntologySnapshot(
        objects=objects,
        links=links,
        object_types=[
            ObjectType.model_validate(r.payload)
            for r in await session.scalars(
                select(ObjectTypeRow).order_by(ObjectTypeRow.id, ObjectTypeRow.version)
            )
        ],
        link_types=[
            LinkType.model_validate(r.payload)
            for r in await session.scalars(
                select(LinkTypeRow).order_by(LinkTypeRow.id, LinkTypeRow.version)
            )
        ],
        assertions=[
            PropertyAssertion.model_validate(r.payload)
            for r in await session.scalars(select(AssertionRow).order_by(AssertionRow.id))
        ],
        value_types=[
            ValueType.model_validate(r.payload)
            for r in await session.scalars(
                select(ValueTypeRow).order_by(ValueTypeRow.id, ValueTypeRow.version)
            )
        ],
        interfaces=[
            Interface.model_validate(r.payload)
            for r in await session.scalars(
                select(InterfaceRow).order_by(InterfaceRow.id, InterfaceRow.version)
            )
        ],
    )
    return workspace.model_copy(update={"ontology": snapshot})


async def load_ontology_slice(
    session: AsyncSession,
    workspace: Workspace,
    object_ids: Iterable[str],
    link_ids: Iterable[str],
    visibility: Visibility,
) -> Workspace:
    """Load only the given objects and links, their endpoints, assertions and types.

    Proposal routes work on this slice so a review costs the same however large the graph is.
    """
    links_wanted = {i for i in link_ids if i}
    links = (
        await read_links(
            session,
            visibility,
            visibility.links(select(LinkRow).where(LinkRow.id.in_(links_wanted))).order_by(
                LinkRow.id
            ),
        )
        if links_wanted
        else []
    )
    wanted = {i for i in object_ids if i} | {
        endpoint for link in links for endpoint in (link.source_id, link.target_id)
    }
    link_keys = {(link.type_id, link.type_version) for link in links}
    objects = await read_objects(
        session,
        visibility,
        visibility.objects(select(ObjectRow).where(ObjectRow.id.in_(wanted))).order_by(
            ObjectRow.id
        ),
    )
    keys = {(o.type_id, o.type_version) for o in objects}
    snapshot = OntologySnapshot(
        objects=objects,
        links=links,
        link_types=[
            LinkType.model_validate(r.payload)
            for r in await session.scalars(
                select(LinkTypeRow)
                .where(tuple_(LinkTypeRow.id, LinkTypeRow.version).in_(link_keys))
                .order_by(LinkTypeRow.id, LinkTypeRow.version)
            )
        ]
        if link_keys
        else [],
        object_types=[
            ObjectType.model_validate(r.payload)
            for r in await session.scalars(
                select(ObjectTypeRow)
                .where(tuple_(ObjectTypeRow.id, ObjectTypeRow.version).in_(keys))
                .order_by(ObjectTypeRow.id, ObjectTypeRow.version)
            )
        ]
        if keys
        else [],
        assertions=await candidate_list(session, visibility, [o.id for o in objects]),
    )
    return workspace.model_copy(update={"ontology": snapshot})
