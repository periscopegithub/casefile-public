import ast
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import pytest
from pydantic import Field, TypeAdapter, ValidationError

from harbor import org_rules
from harbor.org_rules import (
    FUNCTION_LABELS,
    STAFF_ID,
    DataSource,
    Decision,
    OrgRuleError,
    OrgTree,
    Section,
    TeamNode,
    access_diff,
    ancestors,
    approval_decision,
    descendants,
    next_team_id,
    order_sources,
    readable_sources,
    replicate_children,
    replicate_parent,
    seed_source_id,
    team_label,
    team_sort_key,
    validate_move,
    validate_new_team,
    validate_remove,
)

TEAMS = (
    TeamNode("T0001", None, "Head office", "Global", "Global", "read_approve"),
    TeamNode("T0002", "T0001", "Narcotics", "Singapore", "APAC", "read_approve"),
    TeamNode("T0003", "T0002", "Intel unit", "Singapore", "APAC", "read"),
    TeamNode("T0004", "T0001", "Financial crime", "Singapore", "APAC", "read"),
    TeamNode("T0005", "T0001", "Compliance", "Global", "Global", "global_approver"),
    TeamNode("T0006", "T0005", "Audit", "Hong Kong", "APAC", "global_approver"),
)
TREE = OrgTree.from_nodes(TEAMS)
ARCHIVE = TeamNode("T0007", "T0004", "Archive", "Singapore", "APAC", "read", removed=True)
ANALYSTS = TeamNode("T0008", "T0003", "Analysts", "Singapore", "APAC", "read")
WIDER = OrgTree.from_nodes((*TEAMS, ARCHIVE, ANALYSTS))
SEEDS = frozenset(
    {"seed-cnb-surveillance", "seed-ica", "seed-mas-tip-off", "seed-ontograph-seed", "seed-spf"}
)
EVERY_SOURCE = SEEDS | {team.id for team in TEAMS}
# The D16 grants. A Team's own source is implicit, so no Team grants itself.
GRANTS = {
    "T0001": EVERY_SOURCE - {"T0001"},
    "T0002": SEEDS | {"T0003"},
    "T0003": frozenset({"seed-cnb-surveillance", "seed-spf"}),
    "T0004": frozenset({"seed-mas-tip-off"}),
    "T0005": EVERY_SOURCE - {"T0005"},
    "T0006": EVERY_SOURCE - {"T0006"},
}
NEW_TEAM = {"department": "Narcotics", "market": "Singapore", "region": "APAC", "function": "read"}
NOT_SET_UP = "Your account isn't set up in Ontograph. Ask a system admin."
NO_TEAM = "Ask a system admin to assign you to a Team."
# The seed's 7 agencies and 7 text categories (plan, Facts) with their ids.
AGENCIES = {
    "CNB Surveillance": "seed-cnb-surveillance",
    "CNB Informant": "seed-cnb-informant",
    "ICA": "seed-ica",
    "MAS Tip-off": "seed-mas-tip-off",
    "SPF": "seed-spf",
    "Interpol Red Notice": "seed-interpol-red-notice",
    "OSINT": "seed-osint",
}
TEXT_CATEGORIES = {
    "cnb-intercept": "seed-text-cnb-intercept",
    "spf-surveillance": "seed-text-spf-surveillance",
    "mas-str": "seed-text-mas-str",
    "interpol-alert": "seed-text-interpol-alert",
    "cnb-informant": "seed-text-cnb-informant",
    "ica-intelligence": "seed-text-ica-intelligence",
    "forensic-report": "seed-text-forensic-report",
}


def team_ids(teams: Iterable[TeamNode]) -> list[str]:
    return [team.id for team in teams]


def staff_id_field() -> TypeAdapter[str]:
    # A request field checked with the exported D6 text, as a pydantic API model checks it.
    return TypeAdapter(Annotated[str, Field(pattern=org_rules.STAFF_ID_PATTERN)])


def test_the_rules_module_imports_only_pure_standard_modules() -> None:
    # Given the rules module's own source.
    source = Path(org_rules.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    # Then it imports nothing that reaches a database, the network, files or FastAPI.
    assert imported <= {"collections.abc", "dataclasses", "re", "types", "typing", "unicodedata"}


def test_functions_have_the_d6_labels() -> None:
    assert FUNCTION_LABELS == {
        "read": "Read only",
        "read_approve": "Read and approve",
        "global_approver": "Global approver",
    }


def test_the_reason_sentences_are_exported_word_for_word() -> None:
    assert org_rules.SAME_PERSON == "You proposed this change"
    assert org_rules.ACCOUNT_NOT_SET_UP == NOT_SET_UP
    assert org_rules.NO_TEAM == NO_TEAM
    assert org_rules.TEAM_CANNOT_APPROVE == "Your Team can't approve changes"
    assert (
        org_rules.HIGHER_TEAM_ONLY
        == "Only a higher Team or a global approver can approve this change"
    )
    assert (
        org_rules.CANNOT_READ_ALL == "You can't read every record or document this change touches"
    )


@pytest.mark.parametrize(
    "nodes",
    [
        pytest.param((), id="empty"),
        pytest.param((*TEAMS, replace(TEAMS[3], department="Copy")), id="duplicate-id"),
        pytest.param((*TEAMS, replace(ANALYSTS, parent_id="T0099")), id="unknown-parent"),
        pytest.param((*TEAMS, replace(ANALYSTS, parent_id=None)), id="second-root"),
        pytest.param((replace(TEAMS[0], removed=True), *TEAMS[1:]), id="removed-root"),
        pytest.param((replace(TEAMS[0], parent_id="T0006"), *TEAMS[1:]), id="no-root"),
        pytest.param((*TEAMS, replace(ANALYSTS, parent_id="T0008")), id="own-parent"),
        pytest.param(
            (
                *TEAMS,
                replace(ANALYSTS, parent_id="T0009"),
                replace(ANALYSTS, id="T0009", parent_id="T0008"),
            ),
            id="loop",
        ),
        pytest.param((*TEAMS, replace(ANALYSTS, function="admin")), id="unknown-function"),
    ],
)
def test_an_org_tree_needs_one_active_root_known_parents_and_no_loops(
    nodes: tuple[TeamNode, ...],
) -> None:
    with pytest.raises(OrgRuleError):
        OrgTree.from_nodes(nodes)


def test_a_team_label_keeps_the_typed_case_and_ends_with_the_id() -> None:
    team = TeamNode("T0042", "T0001", "eCommerce FRAUD", "hong Kong", "APAC", "read")
    assert team_label(team) == "eCommerce FRAUD hong Kong APAC (T0042)"


def test_a_removed_team_label_is_marked_removed() -> None:
    assert team_label(ARCHIVE) == "Archive Singapore APAC (T0007) (removed)"


def test_teams_sort_by_region_then_market_then_department_ignoring_case() -> None:
    # Given Teams that a later field alone would sort differently.
    teams = [
        TeamNode("T0001", None, "Head office", "Global", "Global", "read_approve"),
        TeamNode("T0002", "T0001", "narcotics", "Singapore", "APAC", "read"),
        TeamNode("T0003", "T0001", "Audit", "singapore", "apac", "read"),
        TeamNode("T0004", "T0001", "Zeta desk", "Hong Kong", "APAC", "read"),
        TeamNode("T0005", "T0001", "Alpha desk", "Global", "emea", "read"),
    ]
    # Then region decides first, then market, then department, all ignoring case.
    ordered = team_ids(sorted(teams, key=team_sort_key))
    assert ordered == ["T0004", "T0003", "T0002", "T0005", "T0001"]


def test_teams_with_the_same_fields_ignoring_case_sort_by_id_number() -> None:
    teams = [
        TeamNode("T10000", "T0001", "Narcotics", "Singapore", "APAC", "read"),
        TeamNode("T9999", "T0001", "NARCOTICS", "singapore", "apac", "read"),
        TeamNode("T0007", "T0001", "narcotics", "SINGAPORE", "Apac", "read"),
    ]
    assert team_ids(sorted(teams, key=team_sort_key)) == ["T0007", "T9999", "T10000"]


def test_ancestors_run_from_the_parent_up_to_the_root() -> None:
    assert team_ids(ancestors(WIDER, "T0008")) == ["T0003", "T0002", "T0001"]
    assert team_ids(ancestors(TREE, "T0006")) == ["T0005", "T0001"]


@pytest.mark.parametrize(
    "team_id", ["T0001", "T0007", "T0099", None], ids=["root", "removed", "unknown", "none"]
)
def test_the_root_and_a_removed_or_unknown_team_have_no_ancestors(team_id: str | None) -> None:
    assert ancestors(WIDER, team_id) == ()


def test_a_removed_team_takes_no_part_in_ancestors_or_descendants() -> None:
    # Given an active Team left under the removed T0007, which the tree rules never allow.
    desk = TeamNode("T0009", "T0007", "Desk", "Singapore", "APAC", "read")
    tree = OrgTree.from_nodes((*TEAMS, ARCHIVE, desk))
    # Then T0007 is skipped in both directions, and has no descendants of its own.
    assert team_ids(ancestors(tree, "T0009")) == ["T0004", "T0001"]
    assert team_ids(descendants(tree, "T0004")) == ["T0009"]
    assert descendants(tree, "T0007") == ()


def test_descendants_are_the_active_teams_below_depth_first_in_sort_order() -> None:
    # Given T0001's children T0002, T0004 and T0005, a removed T0007 and a third level T0008.
    # Then each Team comes before its own children, siblings in sort order, removed Teams left out.
    assert team_ids(descendants(WIDER, "T0001")) == [
        "T0004",
        "T0002",
        "T0003",
        "T0008",
        "T0005",
        "T0006",
    ]
    assert descendants(WIDER, "T0008") == ()
    assert descendants(WIDER, "T0099") == ()


@pytest.mark.parametrize(
    ("existing", "expected"),
    [
        pytest.param([], "T0001", id="first"),
        pytest.param(["T0002", "T0001", "T0005"], "T0006", id="after-the-highest"),
        pytest.param(["T9999"], "T10000", id="five-digits"),
        pytest.param(["T10000", "T9999"], "T10001", id="by-number"),
        pytest.param(
            ["T0003", "T12", "X0009", "T0009x", "t0010", "T0011\n", "seed-spf"],
            "T0004",
            id="other-ids-ignored",
        ),
    ],
)
def test_the_next_team_id_follows_the_highest_team_number(
    existing: list[str], expected: str
) -> None:
    assert next_team_id(existing) == expected


def test_a_new_team_needs_trimmed_fields_of_1_to_80_characters_and_a_known_function() -> None:
    assert validate_new_team(NEW_TEAM) is None
    assert validate_new_team({**NEW_TEAM, "region": "  " + "x" * 80 + "  "}) is None


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        pytest.param({"department": "   "}, "Department must be 1 to 80 characters.", id="blank"),
        pytest.param({"market": "x" * 81}, "Market must be 1 to 80 characters.", id="too-long"),
        pytest.param({"region": None}, "Region must be 1 to 80 characters.", id="not-text"),
        pytest.param(
            {"function": "admin"},
            "Function must be Read only, Read and approve or Global approver.",
            id="unknown-function",
        ),
        pytest.param(
            {"department": "", "function": "admin"},
            "Department must be 1 to 80 characters.",
            id="first-problem-wins",
        ),
    ],
)
def test_a_new_team_with_a_bad_field_gets_one_sentence(
    change: dict[str, object], sentence: str
) -> None:
    assert validate_new_team({**NEW_TEAM, **change}) == sentence


def test_a_new_team_missing_a_field_gets_that_fields_sentence() -> None:
    fields = {name: value for name, value in NEW_TEAM.items() if name != "market"}
    assert validate_new_team(fields) == "Market must be 1 to 80 characters."


@pytest.mark.parametrize(
    ("team_id", "new_parent", "sentence"),
    [
        pytest.param(
            "T0002", "T0003", "A Team can't move under one of its own descendants.", id="child"
        ),
        pytest.param(
            "T0002",
            "T0008",
            "A Team can't move under one of its own descendants.",
            id="grandchild",
        ),
        pytest.param("T0002", "T0002", "A Team can't move under itself.", id="itself"),
        pytest.param("T0001", "T0002", "The root Team can't move.", id="root"),
        pytest.param(
            "T0003", "T0007", "A Team can't move under a removed Team.", id="removed-parent"
        ),
        pytest.param("T0003", "T0099", "The new parent Team doesn't exist.", id="unknown-parent"),
        pytest.param("T0007", "T0001", "A removed Team can't move.", id="removed-team"),
        pytest.param("T0099", "T0001", "That Team doesn't exist.", id="unknown-team"),
    ],
)
def test_a_move_that_would_break_the_tree_is_refused(
    team_id: str, new_parent: str, sentence: str
) -> None:
    assert validate_move(WIDER, team_id, new_parent) == sentence


def test_a_team_can_move_under_any_active_team_outside_its_own_branch() -> None:
    assert validate_move(WIDER, "T0002", "T0006") is None
    assert validate_move(WIDER, "T0008", "T0004") is None
    assert validate_move(WIDER, "T0003", "T0002") is None


@pytest.mark.parametrize(
    ("team_id", "members", "sentence"),
    [
        pytest.param("T0001", {}, "The root Team can't be removed.", id="root"),
        pytest.param(
            "T0002", {}, "A Team with active child Teams can't be removed.", id="active-child"
        ),
        pytest.param(
            "T0006", {"T0006": 1}, "A Team with active users can't be removed.", id="active-user"
        ),
        pytest.param("T0007", {}, "That Team is already removed.", id="removed"),
        pytest.param("T0099", {}, "That Team doesn't exist.", id="unknown"),
    ],
)
def test_removing_the_root_a_parent_an_occupied_or_a_gone_team_is_refused(
    team_id: str, members: dict[str, int], sentence: str
) -> None:
    assert validate_remove(WIDER, team_id, members) == sentence


def test_a_team_with_no_active_children_or_users_can_be_removed() -> None:
    # Given T0004, whose only child T0007 is removed, and the leaf T0008.
    assert validate_remove(WIDER, "T0004", {"T0004": 0, "T0003": 2}) is None
    assert validate_remove(WIDER, "T0008", {}) is None


def test_replicate_parent_offers_the_parents_grants_and_the_parents_own_source() -> None:
    # Given T0002, whose grants include T0003 itself.
    # When replicating T0003's parent.
    chosen = replicate_parent(TREE, GRANTS, "T0003")
    # Then T0002's grants and T0002 come in, minus T0003: a Team's own source stays implicit.
    assert chosen == (GRANTS["T0002"] | {"T0002"}) - {"T0003"}
    assert chosen == SEEDS | {"T0002"}


def test_replicate_parent_is_refused_for_the_root() -> None:
    assert issubclass(OrgRuleError, ValueError)
    with pytest.raises(OrgRuleError, match=r"^This Team has no parent\.$"):
        replicate_parent(TREE, GRANTS, "T0001")


def test_replicate_children_combines_every_descendants_grants_and_own_sources() -> None:
    # Given the five Teams below T0001.
    below = ("T0002", "T0003", "T0004", "T0005", "T0006")
    # When replicating T0001's children.
    chosen = replicate_children(TREE, GRANTS, "T0001")
    # Then it is the union of their grants and ids, minus T0001's own source.
    assert chosen == frozenset().union(*(GRANTS[team] | {team} for team in below)) - {"T0001"}
    assert chosen == EVERY_SOURCE - {"T0001"}


def test_replicate_children_reaches_every_depth_and_leaves_out_removed_teams() -> None:
    # Given the third level T0008 and the removed T0007, each with a grant of its own.
    grants = {
        **GRANTS,
        "T0007": frozenset({"seed-osint"}),
        "T0008": frozenset({"seed-interpol-red-notice"}),
    }
    # Then T0002's children bring in T0003 and its child T0008, with their grants.
    assert replicate_children(WIDER, grants, "T0002") == {
        "T0003",
        "seed-cnb-surveillance",
        "seed-spf",
        "T0008",
        "seed-interpol-red-notice",
    }
    # And the removed T0007 adds nothing to T0001's selection.
    chosen = replicate_children(WIDER, grants, "T0001")
    assert "T0007" not in chosen
    assert "seed-osint" not in chosen


@pytest.mark.parametrize("team_id", ["T0008", "T0004"], ids=["leaf", "only-removed-children"])
def test_replicate_children_is_refused_without_an_active_team_below(team_id: str) -> None:
    with pytest.raises(OrgRuleError, match=r"^This Team has no Teams below it\.$"):
        replicate_children(WIDER, GRANTS, team_id)


def test_access_diff_lists_what_now_adds_and_what_it_drops() -> None:
    was = frozenset({"T0002", "seed-spf"})
    now = frozenset({"seed-spf", "seed-ica"})
    assert access_diff(was, now) == (frozenset({"seed-ica"}), frozenset({"T0002"}))
    assert access_diff(was, was) == (frozenset(), frozenset())


def test_a_team_reads_its_own_source_and_its_explicit_grants_only() -> None:
    assert readable_sources("T0003", GRANTS) == {"T0003", "seed-cnb-surveillance", "seed-spf"}
    assert readable_sources("T0008", GRANTS) == {"T0008"}
    assert readable_sources(None, GRANTS) == frozenset()


def test_order_sources_puts_external_sources_first_then_teams_in_d6_order() -> None:
    # Given seed and Team sources in no order, a removed Team among them, with stale stored labels.
    sources = [
        DataSource("T0005", "team", "stale", "T0005"),
        DataSource("seed-spf", "seed", "SPF"),
        DataSource("T0003", "team", "stale", "T0003"),
        DataSource("seed-cnb-surveillance", "seed", "CNB Surveillance"),
        DataSource("T0007", "team", "stale", "T0007"),
        DataSource("seed-mas-tip-off", "seed", "MAS Tip-off"),
        DataSource("seed-ica", "seed", "ica"),
        DataSource("T0001", "team", "stale", "T0001"),
        DataSource("T0006", "team", "stale", "T0006"),
        DataSource("T0004", "team", "stale", "T0004"),
        DataSource("T0002", "team", "stale", "T0002"),
    ]
    # When ordering them for a Team's access list.
    sections = order_sources(sources, WIDER)
    # Then external sources come first by label ignoring case, then Teams by region, market and
    # department, each labelled from the tree.
    assert sections == [
        Section(
            "External sources",
            (
                ("seed-cnb-surveillance", "CNB Surveillance"),
                ("seed-ica", "ica"),
                ("seed-mas-tip-off", "MAS Tip-off"),
                ("seed-spf", "SPF"),
            ),
        ),
        Section(
            "Teams",
            (
                ("T0006", "Audit Hong Kong APAC (T0006)"),
                ("T0007", "Archive Singapore APAC (T0007) (removed)"),
                ("T0004", "Financial crime Singapore APAC (T0004)"),
                ("T0003", "Intel unit Singapore APAC (T0003)"),
                ("T0002", "Narcotics Singapore APAC (T0002)"),
                ("T0005", "Compliance Global Global (T0005)"),
                ("T0001", "Head office Global Global (T0001)"),
            ),
        ),
    ]


def test_external_sources_with_the_same_label_ignoring_case_sort_by_id() -> None:
    sources = [
        DataSource("seed-osint-b", "seed", "OSINT"),
        DataSource("seed-osint-a", "seed", "osint"),
    ]
    assert order_sources(sources, TREE) == [
        Section("External sources", (("seed-osint-a", "osint"), ("seed-osint-b", "OSINT"))),
        Section("Teams", ()),
    ]


def test_both_source_sections_are_there_even_when_empty() -> None:
    assert order_sources([], TREE) == [Section("External sources", ()), Section("Teams", ())]


def test_a_team_source_for_a_team_outside_the_tree_is_an_error() -> None:
    with pytest.raises(OrgRuleError):
        order_sources([DataSource("T0099", "team", "Ghost", "T0099")], TREE)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("MAS Tip-off", "seed-mas-tip-off"),
        ("Ontograph seed", "seed-ontograph-seed"),
        ("Interpol Red Notice", "seed-interpol-red-notice"),
        ("  SPF / (Police)  ", "seed-spf-police"),
        ("--A--", "seed-a"),
        ("a  -  b", "seed-a-b"),
        ("Agency #1", "seed-agency-1"),
        ("3M", "seed-3m"),
    ],
)
def test_a_seed_source_id_is_the_lowercase_label_with_dashes(label: str, expected: str) -> None:
    assert seed_source_id(label) == expected


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        pytest.param("MAS Tip\u2011off", "seed-mas-tip-off", id="non-breaking-hyphen"),
        pytest.param("CNB\u00a0Informant", "seed-cnb-informant", id="no-break-space"),
        pytest.param("O\u2019Brien Unit", "seed-o-brien-unit", id="curly-apostrophe"),
        pytest.param("Interpol \u2014 Red Notice", "seed-interpol-red-notice", id="em-dash"),
        pytest.param("\ufeffICA\u200b", "seed-ica", id="invisible"),
    ],
)
def test_spaces_and_punctuation_outside_ascii_turn_into_dashes_too(
    label: str, expected: str
) -> None:
    assert seed_source_id(label) == expected


def test_the_15_seed_sources_get_15_different_ids() -> None:
    # Given the seed's agencies and text categories, where the agency "CNB Informant" and the
    # text category "cnb-informant" have the same slug.
    # When each source, Ontograph seed included, gets its id.
    plain = {label: seed_source_id(label) for label in (*AGENCIES, "Ontograph seed")}
    text = {label: seed_source_id(label, text_category=True) for label in TEXT_CATEGORIES}
    # Then agencies keep the D7 form, text categories start with "seed-text-", and no id repeats.
    assert plain == {**AGENCIES, "Ontograph seed": "seed-ontograph-seed"}
    assert text == TEXT_CATEGORIES
    assert len({*plain.values(), *text.values()}) == 15


@pytest.mark.parametrize(
    "label",
    ["Café", "Cafe\u0301", "警察", "\u212a9 Unit", "Unit \u0663", "\uff33PF", "Unit \u00b2"],
    ids=[
        "accent",
        "combining-accent",
        "han",
        "kelvin-sign",
        "arabic-digit",
        "fullwidth",
        "superscript",
    ],
)
def test_a_seed_label_with_letters_or_digits_outside_ascii_is_refused(label: str) -> None:
    # Given a label whose letters or digits an ASCII slug would drop or change, giving "Café" the
    # id of "Caf" and the Kelvin sign in "K9 Unit" the id of a plain "k".
    with pytest.raises(OrgRuleError) as refused:
        seed_source_id(label)
    # Then it is refused, as a text category too.
    assert (
        str(refused.value) == "Letters and digits in a data source label must be A to Z or 0 to 9."
    )
    with pytest.raises(OrgRuleError):
        seed_source_id(label, text_category=True)


@pytest.mark.parametrize(
    "label",
    [" -- ", "...", "", "\u2014\u00a0\u2019"],
    ids=["dashes", "dots", "empty", "punctuation-outside-ascii"],
)
def test_a_seed_label_without_a_letter_or_digit_has_no_id(label: str) -> None:
    with pytest.raises(OrgRuleError) as refused:
        seed_source_id(label)
    assert str(refused.value) == "A data source label needs a letter or a digit."


def test_the_staff_id_pattern_text_is_d6_word_for_word() -> None:
    # Pydantic, OpenAPI and the web app take this text, and none of them can read \Z.
    assert org_rules.STAFF_ID_PATTERN == r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$"


@pytest.mark.parametrize(
    "staff_id", ["local-developer", "ana", "A", "S1234567", "ana.lim_2-b", "a" * 40]
)
def test_a_staff_id_starts_with_a_letter_or_digit_and_runs_to_40_characters(
    staff_id: str,
) -> None:
    assert STAFF_ID.fullmatch(staff_id)
    # And a request field checked with the D6 text takes it too.
    assert staff_id_field().validate_python(staff_id) == staff_id


@pytest.mark.parametrize(
    "staff_id",
    [
        *["", "-ana", ".ana", "_ana", "a" * 41, "ana lim", "ana@x", "anä", "ana\n", "\nana"],
        pytest.param("\u212a", id="kelvin-sign"),
        pytest.param("\u0663", id="arabic-digit"),
    ],
)
def test_any_other_staff_id_is_refused(staff_id: str) -> None:
    # Then match and search refuse it too, so "ana\n" can't pass for a second "ana".
    found = [STAFF_ID.fullmatch(staff_id), STAFF_ID.match(staff_id), STAFF_ID.search(staff_id)]
    assert found == [None, None, None]
    # And so does a request field checked with the D6 text, where $ only matches at the end.
    with pytest.raises(ValidationError):
        staff_id_field().validate_python(staff_id)


@pytest.mark.parametrize(
    ("proposer", "proposer_team", "approver", "approver_team", "active", "reason"),
    [
        pytest.param("ana", "T0003", "ana", "T0005", True, "You proposed this change", id="self"),
        pytest.param(
            "ana", "T0003", "ANA", "T0005", True, "You proposed this change", id="self-any-case"
        ),
        pytest.param(
            "ana", "T0003", "ana", None, False, "You proposed this change", id="self-first"
        ),
        pytest.param("ana", "T0003", "ida", "T0005", False, NOT_SET_UP, id="inactive"),
        pytest.param("ana", "T0003", "ida", None, False, NOT_SET_UP, id="inactive-before-team"),
        pytest.param("ana", "T0003", "zoe", None, True, NO_TEAM, id="no-team"),
        pytest.param("ana", "T0003", "zoe", "T0099", True, NO_TEAM, id="unknown-team"),
        pytest.param("ana", "T0003", "zoe", "T0009", True, NO_TEAM, id="removed-team"),
        pytest.param(
            "ivy", "T0010", "vic", "T0004", True, "Your Team can't approve changes", id="read-above"
        ),
        pytest.param(
            "ana",
            "T0003",
            "vic",
            "T0004",
            True,
            "Only a higher Team or a global approver can approve this change",
            id="read-not-above",
        ),
        pytest.param(
            "vic",
            "T0004",
            "ben",
            "T0002",
            True,
            "Only a higher Team or a global approver can approve this change",
            id="not-above",
        ),
    ],
)
def test_an_approver_is_refused_for_the_first_reason_that_applies(
    proposer: str,
    proposer_team: str,
    approver: str,
    approver_team: str | None,
    active: bool,
    reason: str,
) -> None:
    # Given the D16 org plus a removed global approver Team T0009 and a desk T0010 under vic's Team.
    gone = TeamNode("T0009", "T0001", "Old audit", "Global", "Global", "global_approver", True)
    desk = TeamNode("T0010", "T0004", "Desk", "Singapore", "APAC", "read", False)
    tree = OrgTree.from_nodes((*TEAMS, gone, desk))
    # When the approver asks to approve the proposer's change.
    decision = approval_decision(tree, proposer, proposer_team, approver, approver_team, active)
    # Then the first D9 reason that applies refuses it.
    assert decision == Decision(allowed=False, rule=None, reason=reason)
