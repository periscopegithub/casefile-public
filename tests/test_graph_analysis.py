import pytest

from harbor.graph_contracts import AnalysisRequest, GraphAnalysis
from harbor.graph_queries import AnalysisGraph, analyze_graph
from harbor.ontology_contracts import LinkRecord, LinkType


@pytest.mark.parametrize(
    "directional,source,target,hops,status",
    [
        (False, "a", "c", 2, "found"),
        (False, "c", "a", 2, "found"),
        (True, "c", "a", 2, "no_path"),
        (False, "a", "c", 1, "limit_reached"),
        (False, "a", "disconnected", 4, "no_path"),
    ],
)
def test_path_respects_direction_and_depth(
    directional: bool, source: str, target: str, hops: int, status: str
) -> None:
    # Given a two-hop chain with declared directionality.
    graph = AnalysisGraph(
        links=(
            LinkRecord(
                id="ab", type_id="relation", source_id="a", target_id="b", evidence_ids=["e"]
            ),
            LinkRecord(
                id="bc", type_id="relation", source_id="b", target_id="c", evidence_ids=["e"]
            ),
        ),
        types=(
            LinkType(id="relation", label="Relation", directional=directional, allowed_pairs=[]),
        ),
        complete=True,
    )
    # When bounded traversal runs.
    result = analyze_graph(
        graph, AnalysisRequest(source_id=source, target_id=target, max_hops=hops)
    )
    # Then it distinguishes absence from reaching a limit.
    assert result.status == status
    if status == "found":
        assert result.path_ids == [source, "b", target]
        assert result.common_ids == ["b"] if not directional else result.common_ids == []


def test_partial_graph_does_not_claim_disconnection() -> None:
    # Given a graph truncated at the database budget.
    graph = AnalysisGraph(links=(), types=(), complete=False)
    # When no path is found in the loaded portion.
    result = analyze_graph(graph, AnalysisRequest(source_id="a", target_id="b"))
    # Then absence is explicitly inconclusive.
    assert result.status == "limit_reached" and not result.graph_complete


@pytest.mark.parametrize("follow_direction,status", [(True, "no_path"), (False, "found")])
def test_ignoring_direction_reaches_against_directed_links(
    follow_direction: bool, status: str
) -> None:
    # Given a directed chain a -> b -> c.
    graph = AnalysisGraph(
        links=(
            LinkRecord(
                id="ab", type_id="employs", source_id="a", target_id="b", evidence_ids=["e"]
            ),
            LinkRecord(
                id="bc", type_id="employs", source_id="b", target_id="c", evidence_ids=["e"]
            ),
        ),
        types=(LinkType(id="employs", label="Employs", directional=True, allowed_pairs=[]),),
        complete=True,
    )
    # When a search runs from c back to a.
    result = analyze_graph(
        graph,
        AnalysisRequest(source_id="c", target_id="a", follow_direction=follow_direction),
    )
    # Then only a search that ignores direction connects them, through b.
    assert result.status == status
    if status == "found":
        assert result.path_ids == ["c", "b", "a"]
        assert result.edge_ids == ["bc", "ab"]
        assert result.common_ids == ["b"]


def test_follow_direction_defaults_to_true() -> None:
    # Given a request that does not mention direction, then the API keeps today's behaviour.
    assert AnalysisRequest(source_id="a", target_id="b").follow_direction is True


def undirected(*pairs: tuple[str, str, str]) -> AnalysisGraph:
    return AnalysisGraph(
        links=tuple(
            LinkRecord(id=link, type_id="relation", source_id=a, target_id=b, evidence_ids=["e"])
            for link, a, b in pairs
        ),
        types=(LinkType(id="relation", label="Relation", directional=False, allowed_pairs=[]),),
        complete=True,
    )


def listed(result: GraphAnalysis) -> list[tuple[list[str], list[str]]]:
    return [(path.path_ids, path.edge_ids) for path in result.paths]


def test_every_minimal_path_is_listed_in_order() -> None:
    # Given a diamond a-b-d, a-c-d and a longer a-e-f-d.
    graph = undirected(
        ("ab", "a", "b"),
        ("bd", "b", "d"),
        ("ac", "a", "c"),
        ("cd", "c", "d"),
        ("ae", "a", "e"),
        ("ef", "e", "f"),
        ("fd", "f", "d"),
    )
    # When a path is searched from a to d.
    result = analyze_graph(graph, AnalysisRequest(source_id="a", target_id="d"))
    # Then both two-hop paths are listed in order and the first is the reported path.
    assert listed(result) == [(["a", "b", "d"], ["ab", "bd"]), (["a", "c", "d"], ["ac", "cd"])]
    assert listed(result)[0] == (result.path_ids, result.edge_ids)
    assert result.paths_truncated is False


def test_parallel_links_are_separate_minimal_paths() -> None:
    # Given two links between a and b.
    graph = undirected(("ab1", "a", "b"), ("ab2", "a", "b"))
    # When a path is searched from a to b.
    result = analyze_graph(graph, AnalysisRequest(source_id="a", target_id="b"))
    # Then each link is its own minimal path.
    assert listed(result) == [(["a", "b"], ["ab1"]), (["a", "b"], ["ab2"])]


def test_minimal_paths_stop_at_twenty_and_say_so() -> None:
    # Given 21 middle nodes, each linking a and b.
    middles = [f"m{index:02}" for index in range(21)]
    graph = undirected(
        *[(f"a{node}", "a", node) for node in middles],
        *[(f"{node}b", node, "b") for node in middles],
    )
    # When a path is searched from a to b.
    result = analyze_graph(graph, AnalysisRequest(source_id="a", target_id="b"))
    # Then twenty paths are listed and the answer says more exist.
    assert listed(result) == [(["a", node, "b"], [f"a{node}", f"{node}b"]) for node in middles[:20]]
    assert result.paths_truncated is True


def test_paths_are_left_out_of_dumps_without_a_path() -> None:
    # Given an unconnected pair and a single-path pair.
    graph = undirected(("ab", "a", "b"))
    missing = analyze_graph(graph, AnalysisRequest(source_id="a", target_id="z"))
    found = analyze_graph(graph, AnalysisRequest(source_id="a", target_id="b"))
    # When both answers are dumped.
    missing_dump, found_dump = missing.model_dump(), found.model_dump()
    # Then the no-path answer dumps as before and the found one lists its path only.
    assert missing.status == "no_path"
    assert "paths" not in missing_dump and "paths_truncated" not in missing_dump
    assert found_dump["paths"] == [{"path_ids": ["a", "b"], "edge_ids": ["ab"]}]
    assert "paths_truncated" not in found_dump
