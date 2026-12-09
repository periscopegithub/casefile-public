from semantica.context.context_graph import ContextGraph

from harbor.schemas import ToolStep, Workspace, graph_entities, graph_links


def inspect_graph(workspace: Workspace, entity_ids: list[str]) -> ToolStep:
    graph = ContextGraph(advanced_analytics=False)
    links = graph_links(workspace.ontology, {e.id for e in workspace.evidence})
    for entity in graph_entities(workspace.ontology):
        graph.add_node(entity.id, entity.kind, content=entity.name)
    for edge in links:
        graph.add_edge(edge.source, edge.target, edge_type="co_mentioned")
    selected = {eid for eid in entity_ids[:5] if graph.has_node(eid)}
    related = [link for link in links if link.source in selected or link.target in selected][:40]
    evidence_ids = sorted({eid for link in related for eid in link.evidence_ids})[:20]
    return ToolStep(
        tool="graph_neighborhood",
        evidence_ids=evidence_ids,
        summary=f"Semantica graph: {len(selected)} selected entities, "
        f"{len(related)} source-backed co-mentions. Association is not guilt.",
    )
