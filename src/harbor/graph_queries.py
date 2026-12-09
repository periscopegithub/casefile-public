from collections import deque
from collections.abc import Collection
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy, type_store, type_violations
from harbor.graph_contracts import (
    MAX_PATHS,
    AnalysisRequest,
    GraphAnalysis,
    GraphPath,
    GraphRequest,
    GraphSlice,
)
from harbor.ontology_contracts import LinkRecord, LinkType
from harbor.ontology_rows import LinkRow, LinkTypeRow, ObjectRow
from harbor.source_policy import Visibility, read_links, read_objects


async def require_nodes(session: AsyncSession, ids: set[str], visibility: Visibility) -> None:
    statement = select(ObjectRow.id).where(ObjectRow.id.in_(ids))
    present = set(await session.scalars(visibility.objects(statement, ObjectRow)))
    if present != ids:
        raise HTTPException(404, "Object not found")


async def visible_nodes(session: AsyncSession, ids: set[str], visibility: Visibility) -> set[str]:
    if not ids:
        return set()
    statement = select(ObjectRow.id).where(ObjectRow.id.in_(ids))
    return set(await session.scalars(visibility.objects(statement, ObjectRow)))


async def readable_degrees(
    session: AsyncSession, ids: Collection[str], visibility: Visibility
) -> dict[str, int]:
    wanted = set(ids)
    if not wanted:
        return {}
    touching = select(LinkRow.id, LinkRow.source_id, LinkRow.target_id).where(
        or_(LinkRow.source_id.in_(wanted), LinkRow.target_id.in_(wanted))
    )
    degrees = dict.fromkeys(sorted(wanted), 0)
    for _, source_id, target_id in await session.execute(visibility.links(touching, LinkRow)):
        for endpoint in {source_id, target_id} & wanted:
            degrees[endpoint] += 1
    return degrees


async def graph_slice(
    session: AsyncSession, query: GraphRequest, visibility: Visibility
) -> GraphSlice:
    if query.drop_missing:
        ids = await visible_nodes(session, set(query.node_ids), visibility)
        if query.expand_id:
            await require_nodes(session, {query.expand_id}, visibility)
            ids.add(query.expand_id)
    else:
        ids = set(query.node_ids)
        if query.expand_id:
            ids.add(query.expand_id)
        await require_nodes(session, ids, visibility)
    truncated = False
    if query.expand_id:
        touching = select(LinkRow).where(
            or_(LinkRow.source_id == query.expand_id, LinkRow.target_id == query.expand_id),
        )
        rows = list(
            await session.scalars(
                visibility.links(touching, LinkRow).order_by(LinkRow.id).limit(501)
            )
        )
        neighbors = sorted(
            {endpoint for row in rows[:500] for endpoint in (row.source_id, row.target_id)} - ids
        )
        capacity = max(0, 100 - len(ids))
        truncated = len(rows) > 500 or len(neighbors) > capacity
        ids.update(neighbors[:capacity])
    if len(ids) > 100:
        raise HTTPException(422, "Graph is limited to 100 objects")
    chosen = select(ObjectRow).where(ObjectRow.id.in_(ids))
    objects = await read_objects(
        session, visibility, visibility.objects(chosen, ObjectRow).order_by(ObjectRow.id)
    )
    between = select(LinkRow).where(
        LinkRow.source_id.in_(ids),
        LinkRow.target_id.in_(ids),
    )
    links = await read_links(
        session, visibility, visibility.links(between, LinkRow).order_by(LinkRow.id).limit(501)
    )
    shown = links[:500]
    states = await type_store.statuses(session)
    return GraphSlice(
        objects=objects,
        links=shown,
        link_types=[
            LinkType.model_validate(row.payload)
            for row in await session.scalars(select(LinkTypeRow))
        ],
        truncated=truncated or len(links) > 500,
        link_violations=await type_violations.read(
            session, visibility, "link", [link.id for link in shown]
        ),
        statuses={
            type_id: status
            for (kind, type_id), status in states.items()
            if kind in {"object", "link"} and status != "active"
        },
        degrees=await readable_degrees(session, [record.id for record in objects], visibility),
        source_labels=await source_policy.source_labels(
            session, {link.data_source_id for link in shown}
        ),
    )


@dataclass(frozen=True, slots=True)
class AnalysisGraph:
    links: tuple[LinkRecord, ...]
    types: tuple[LinkType, ...]
    complete: bool


def analyze_graph(graph: AnalysisGraph, query: AnalysisRequest) -> GraphAnalysis:
    directions = {(kind.id, kind.version): kind.directional for kind in graph.types}
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for link in graph.links:
        if query.link_types and link.type_id not in query.link_types:
            continue
        adjacency.setdefault(link.source_id, []).append((link.target_id, link.id))
        if not query.follow_direction or not directions[(link.type_id, link.type_version)]:
            adjacency.setdefault(link.target_id, []).append((link.source_id, link.id))
    for neighbors in adjacency.values():
        neighbors.sort()
    common = sorted(
        {node for node, _ in adjacency.get(query.source_id, [])}
        & {node for node, _ in adjacency.get(query.target_id, [])}
        - {query.source_id, query.target_id}
    )
    visited = {query.source_id}
    depth = {query.source_id: 0}
    pending = deque([(query.source_id, [query.source_id], [])])
    limited = not graph.complete
    while pending:
        current, path, edges = pending.popleft()
        if current == query.target_id:
            paths = minimal_paths(adjacency, depth, query.source_id, query.target_id)
            return GraphAnalysis(
                status="found",
                path_ids=path,
                edge_ids=edges,
                common_ids=common[:100],
                common_truncated=len(common) > 100 or not graph.complete,
                max_hops=query.max_hops,
                visited=len(visited),
                graph_complete=graph.complete,
                paths=paths[:MAX_PATHS],
                paths_truncated=len(paths) > MAX_PATHS,
            )
        neighbors = adjacency.get(current, [])
        if len(edges) >= query.max_hops:
            limited |= any(node not in visited for node, _ in neighbors)
            continue
        for node, edge in neighbors:
            if node not in visited:
                if len(visited) >= 1000:
                    limited = True
                    continue
                visited.add(node)
                depth[node] = len(edges) + 1
                pending.append((node, [*path, node], [*edges, edge]))
    return GraphAnalysis(
        status="limit_reached" if limited else "no_path",
        common_ids=common[:100],
        common_truncated=len(common) > 100 or not graph.complete,
        max_hops=query.max_hops,
        visited=len(visited),
        graph_complete=graph.complete,
    )


def minimal_paths(
    adjacency: dict[str, list[tuple[str, str]]], depth: dict[str, int], source: str, target: str
) -> list[GraphPath]:
    layers: dict[int, list[str]] = {}
    for node, level in depth.items():
        layers.setdefault(level, []).append(node)
    useful = {target}
    for level in range(depth[target] - 1, -1, -1):
        useful.update(
            node
            for node in layers.get(level, [])
            if any(
                next_node in useful and depth[next_node] == level + 1
                for next_node, _ in adjacency.get(node, [])
            )
        )
    found: list[GraphPath] = []

    def walk(node: str, path: list[str], edges: list[str]) -> None:
        if node == target:
            found.append(GraphPath(path_ids=path, edge_ids=edges))
            return
        for next_node, edge in adjacency.get(node, []):
            if len(found) > MAX_PATHS:
                return
            if next_node in useful and depth.get(next_node) == depth[node] + 1:
                walk(next_node, [*path, next_node], [*edges, edge])

    walk(source, [source], [])
    return found


async def graph_analysis(
    session: AsyncSession, query: AnalysisRequest, visibility: Visibility
) -> GraphAnalysis:
    await require_nodes(session, {query.source_id, query.target_id}, visibility)
    every = select(LinkRow)
    rows = list(
        await session.scalars(visibility.links(every, LinkRow).order_by(LinkRow.id).limit(5001))
    )
    graph = AnalysisGraph(
        links=tuple(LinkRecord.model_validate(row.payload) for row in rows[:5000]),
        types=tuple(
            LinkType.model_validate(row.payload)
            for row in await session.scalars(select(LinkTypeRow))
        ),
        complete=len(rows) <= 5000,
    )
    return analyze_graph(graph, query)
