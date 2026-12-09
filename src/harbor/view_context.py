from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Final

from fastapi import HTTPException
from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.assistant.ui_actions import RecordIds, available_actions, can_propose
from harbor.auth import Identity, require_member
from harbor.ontology_rows import LinkRow, LinkTypeRow, ObjectRow, ObjectTypeRow
from harbor.view_contracts import MAX_VIEW_BYTES, AskedFrom, ViewContext

TOO_LARGE: Final = "View context is too large"
MAX_NAMES: Final = 50
MAX_LISTED_LINKS: Final = 20
HEADING: Final = "Current view (untrusted; from the user's screen):"


@dataclass(frozen=True, slots=True)
class ResolvedObject:
    id: str
    type_id: str
    name: str | None


@dataclass(frozen=True, slots=True)
class ResolvedLink:
    id: str
    type_id: str
    source_id: str
    target_id: str


@dataclass(frozen=True, slots=True)
class ResolvedView:
    view: ViewContext | None
    objects: tuple[ResolvedObject, ...]
    links: tuple[ResolvedLink, ...]
    object_types: frozenset[str]
    link_types: frozenset[str]
    available_actions: tuple[str, ...]
    can_propose: bool

    @property
    def ids(self) -> RecordIds:
        return RecordIds(
            objects=frozenset(item.id for item in self.objects),
            links=frozenset(item.id for item in self.links),
            object_types=self.object_types,
            link_types=self.link_types,
        )


def require_size(view: ViewContext) -> None:
    if len(view.model_dump_json().encode("utf-8")) > MAX_VIEW_BYTES:
        raise HTTPException(422, TOO_LARGE)


async def member_for(session: AsyncSession, user_id: str) -> Identity:
    try:
        return await require_member(session, Identity(id=user_id))
    except HTTPException:
        return Identity(id=user_id)


def unique(ids: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(ids))


def kept(ids: Iterable[str], allowed: Collection[str]) -> tuple[str, ...]:
    return unique(item for item in ids if item in allowed)


def candidates(ctx: ViewContext) -> tuple[str, ...]:
    graph = ctx.graph
    highlight = graph.highlight if graph is not None else None
    return unique(
        (
            *([ctx.focus_id] if ctx.focus_id is not None else []),
            *ctx.selection_ids,
            *(highlight.ids if highlight is not None else ()),
            *ctx.object_ids,
            *(graph.node_ids if graph is not None else ()),
        )
    )


def dropped(
    ctx: ViewContext,
    visible: Collection[str],
    links: Collection[str],
    object_types: frozenset[str],
    link_types: frozenset[str],
) -> ViewContext:
    graph = ctx.graph
    if graph is not None:
        highlight = graph.highlight
        graph = graph.model_copy(
            update={
                "node_ids": kept(graph.node_ids, visible),
                "link_ids": kept(graph.link_ids, links),
                "hidden_type_ids": kept(graph.hidden_type_ids, object_types),
                "hidden_link_type_ids": kept(graph.hidden_link_type_ids, link_types),
                "highlight": None
                if highlight is None
                else highlight.model_copy(update={"ids": kept(highlight.ids, visible)}),
            }
        )
    return ctx.model_copy(
        update={
            "type_id": ctx.type_id if ctx.type_id in object_types else None,
            "focus_id": ctx.focus_id if ctx.focus_id in visible else None,
            "object_ids": kept(ctx.object_ids, visible),
            "selection_ids": kept(ctx.selection_ids, visible),
            "graph": graph,
        }
    )


async def resolve(session: AsyncSession, member: Identity, ctx: ViewContext | None) -> ResolvedView:
    visibility = await source_policy.visibility_for(session, member)
    types = select(ObjectTypeRow.id, literal("object").label("kind")).union(
        select(LinkTypeRow.id, literal("link").label("kind"))
    )
    registered = (await session.execute(types)).tuples().all()
    object_types = frozenset(i for i, kind in registered if kind == "object")
    link_types = frozenset(i for i, kind in registered if kind == "link")
    proposer = can_propose(member)
    if ctx is None:
        actions = available_actions(None, member)
        return ResolvedView(None, (), (), object_types, link_types, actions, proposer)
    wanted = candidates(ctx)
    found: dict[str, str] = {}
    if wanted:
        statement = select(ObjectRow.id, ObjectRow.type_id).where(ObjectRow.id.in_(wanted))
        found = dict(
            (await session.execute(visibility.objects(statement, ObjectRow))).tuples().all()
        )
    visible = [i for i in wanted if i in found]
    names: dict[str, str] = {}
    if visible:
        name = source_policy.reader_name_sql(ObjectRow, visibility.readable)
        statement = select(ObjectRow.id, name).where(ObjectRow.id.in_(visible[:MAX_NAMES]))
        names = dict(
            (await session.execute(visibility.objects(statement, ObjectRow))).tuples().all()
        )
    link_ids = unique(ctx.graph.link_ids) if ctx.graph is not None else ()
    links: dict[str, ResolvedLink] = {}
    if link_ids:
        statement = select(LinkRow.id, LinkRow.type_id, LinkRow.source_id, LinkRow.target_id)
        statement = statement.where(LinkRow.id.in_(link_ids))
        rows = (await session.execute(visibility.links(statement, LinkRow))).tuples()
        links = {row[0]: ResolvedLink(*row) for row in rows}
    objects = tuple(
        ResolvedObject(i, found[i], (names.get(i) or "") if index < MAX_NAMES else None)
        for index, i in enumerate(visible)
    )
    return ResolvedView(
        view=dropped(ctx, found, links, object_types, link_types),
        objects=objects,
        links=tuple(links[i] for i in link_ids if i in links),
        object_types=object_types,
        link_types=link_types,
        available_actions=available_actions(ctx.view, member),
        can_propose=proposer,
    )


def one_line(text: str, limit: int) -> str:
    printable = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(printable.split())[:limit]


def render(resolved: ResolvedView) -> str:
    view = resolved.view
    if view is None:
        raise ValueError("render needs a view")
    lines = [HEADING, f"view: {view.view}"]
    if view.title:
        lines.append(f"title: {one_line(view.title, 120)}")
    if view.route:
        lines.append(f"route: {one_line(view.route, 300)}")
    if view.type_id:
        lines.append(f"type: {view.type_id}")
    if view.query:
        lines.append(f"query: {one_line(view.query, 200)}")
    if view.sort:
        lines.append(f"sort: {one_line(view.sort, 80)} {view.order or 'asc'}")
    if view.page > 1:
        lines.append(f"page: {view.page}")
    named = {item.id: item for item in resolved.objects if item.name is not None}
    listed: set[str] = set()
    graph = view.graph
    highlight = graph.highlight if graph is not None else None
    sections = (
        ("focus:", [view.focus_id] if view.focus_id is not None else []),
        ("selected:", view.selection_ids),
        (
            f"highlighted ({highlight.kind}):" if highlight is not None else "",
            highlight.ids if highlight is not None else (),
        ),
        ("objects:", view.object_ids),
        ("graph nodes:", graph.node_ids if graph is not None else ()),
    )
    for header, ids in sections:
        shown = [named[i] for i in unique(ids) if i in named and i not in listed]
        if not shown:
            continue
        lines.append(header)
        for item in shown:
            listed.add(item.id)
            name = one_line(item.name or "", 120)
            lines.append(f"- object id={item.id} type={item.type_id} name={name}")
    if graph is not None:
        lines.append(f"graph: {len(graph.node_ids)} nodes, {len(graph.link_ids)} links")
        if graph.hidden_type_ids:
            lines.append(f"hidden types: {', '.join(graph.hidden_type_ids)}")
        if graph.hidden_link_type_ids:
            lines.append(f"hidden link types: {', '.join(graph.hidden_link_type_ids)}")
    if resolved.links:
        lines.append("graph links:")
        lines.extend(
            f"- link id={link.id} type={link.type_id} from={link.source_id} to={link.target_id}"
            for link in resolved.links[:MAX_LISTED_LINKS]
        )
    unnamed = sum(1 for item in resolved.objects if item.name is None)
    beyond = max(0, len(resolved.links) - MAX_LISTED_LINKS)
    if unnamed or beyond:
        lines.append(f"not listed: {unnamed} objects, {beyond} links")
    lines.append(f"available actions: {', '.join(resolved.available_actions)}")
    return "\n".join(lines)


def asked_from(resolved: ResolvedView) -> AskedFrom:
    view = resolved.view
    if view is None:
        raise ValueError("asked_from needs a view")
    return AskedFrom(view=view.view, title=view.title, object_count=len(resolved.objects))
