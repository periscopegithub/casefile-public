import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, Self

Function = Literal["read", "read_approve", "global_approver"]
Rule = Literal["H", "G", "F"]

FUNCTIONS: Final[tuple[Function, ...]] = ("read", "read_approve", "global_approver")
FUNCTION_LABELS: Final[Mapping[Function, str]] = MappingProxyType(
    {"read": "Read only", "read_approve": "Read and approve", "global_approver": "Global approver"}
)
APPROVE_FUNCTIONS: Final[frozenset[Function]] = frozenset({"read_approve", "global_approver"})
# D6's text, for pydantic, OpenAPI and the web app, where $ matches only at the very end.
STAFF_ID_PATTERN: Final = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$"
# Python's $ also matches before a final newline, so the Python matcher ends with \Z instead.
STAFF_ID: Final = re.compile(STAFF_ID_PATTERN.removesuffix("$") + r"\Z")
TEAM_ID: Final = re.compile(r"T[0-9]{4,}")
TEAM_FIELDS: Final = ("department", "market", "region")
FIELD_MAX: Final = 80
_NOT_SLUG: Final = re.compile(r"[^a-z0-9]+")

SAME_PERSON: Final = "You proposed this change"
ACCOUNT_NOT_SET_UP: Final = "Your account isn't set up in Ontograph. Ask a system admin."
NO_TEAM: Final = "Ask a system admin to assign you to a Team."
TEAM_CANNOT_APPROVE: Final = "Your Team can't approve changes"
HIGHER_TEAM_ONLY: Final = "Only a higher Team or a global approver can approve this change"
CANNOT_READ_ALL: Final = "You can't read every record or document this change touches"

FIELD_LENGTH: Final[Mapping[str, str]] = MappingProxyType(
    {
        "department": "Department must be 1 to 80 characters.",
        "market": "Market must be 1 to 80 characters.",
        "region": "Region must be 1 to 80 characters.",
    }
)
UNKNOWN_FUNCTION: Final = "Function must be Read only, Read and approve or Global approver."
UNKNOWN_TEAM: Final = "That Team doesn't exist."
ROOT_CANNOT_MOVE: Final = "The root Team can't move."
REMOVED_CANNOT_MOVE: Final = "A removed Team can't move."
UNKNOWN_PARENT: Final = "The new parent Team doesn't exist."
UNDER_REMOVED: Final = "A Team can't move under a removed Team."
UNDER_ITSELF: Final = "A Team can't move under itself."
UNDER_DESCENDANT: Final = "A Team can't move under one of its own descendants."
ROOT_CANNOT_BE_REMOVED: Final = "The root Team can't be removed."
ALREADY_REMOVED: Final = "That Team is already removed."
HAS_CHILD_TEAMS: Final = "A Team with active child Teams can't be removed."
HAS_ACTIVE_USERS: Final = "A Team with active users can't be removed."
NO_PARENT: Final = "This Team has no parent."
NO_TEAMS_BELOW: Final = "This Team has no Teams below it."
ONE_ROOT: Final = "The org chart needs exactly one active root Team."
NO_SLUG: Final = "A data source label needs a letter or a digit."
NOT_ASCII_LETTERS: Final = "Letters and digits in a data source label must be A to Z or 0 to 9."


class OrgRuleError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class TeamNode:
    id: str
    parent_id: str | None
    department: str
    market: str
    region: str
    function: Function
    removed: bool = False


@dataclass(frozen=True, slots=True)
class OrgTree:
    root_id: str
    nodes: Mapping[str, TeamNode]
    children: Mapping[str, tuple[str, ...]]

    @classmethod
    def from_nodes(cls, nodes: Iterable[TeamNode]) -> Self:
        teams: dict[str, TeamNode] = {}
        for node in nodes:
            if node.id in teams:
                raise OrgRuleError(f"Team {node.id} appears more than once.")
            if node.function not in FUNCTIONS:
                raise OrgRuleError(f"Team {node.id} has an unknown function.")
            teams[node.id] = node
        roots = [node for node in teams.values() if node.parent_id is None]
        if len(roots) != 1 or roots[0].removed:
            raise OrgRuleError(ONE_ROOT)
        children: dict[str, list[TeamNode]] = {}
        for node in teams.values():
            if node.parent_id is None:
                continue
            if node.parent_id not in teams:
                raise OrgRuleError(f"Team {node.id} has an unknown parent {node.parent_id}.")
            children.setdefault(node.parent_id, []).append(node)
        for node in teams.values():
            _lineage(teams, node.id)  # raises when the parent chain loops
        ordered = {
            parent: tuple(child.id for child in sorted(below, key=team_sort_key))
            for parent, below in children.items()
        }
        return cls(roots[0].id, MappingProxyType(teams), MappingProxyType(ordered))


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    rule: Rule | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class DataSource:
    id: str
    kind: Literal["team", "seed"]
    label: str
    team_id: str | None = None


@dataclass(frozen=True, slots=True)
class Section:
    title: str
    items: tuple[tuple[str, str], ...]


def team_label(node: TeamNode) -> str:
    label = f"{node.department} {node.market} {node.region} ({node.id})"
    return f"{label} (removed)" if node.removed else label


def team_sort_key(node: TeamNode) -> tuple[str, str, str, int, str]:
    # Ties go by id number, so T9999 sorts before T10000.
    return (
        node.region.casefold(),
        node.market.casefold(),
        node.department.casefold(),
        len(node.id),
        node.id,
    )


def approve_capable(node: TeamNode) -> bool:
    return node.function in APPROVE_FUNCTIONS


def ancestors(tree: OrgTree, team_id: str | None) -> tuple[TeamNode, ...]:
    team = _active(tree, team_id)
    if team is None:
        return ()
    above = (tree.nodes[parent_id] for parent_id in _lineage(tree.nodes, team.id))
    return tuple(node for node in above if not node.removed)


def descendants(tree: OrgTree, team_id: str | None) -> tuple[TeamNode, ...]:
    team = _active(tree, team_id)
    if team is None:
        return ()
    found: list[TeamNode] = []
    pending = list(reversed(tree.children.get(team.id, ())))
    while pending:
        node = tree.nodes[pending.pop()]
        if not node.removed:
            found.append(node)
        pending.extend(reversed(tree.children.get(node.id, ())))
    return tuple(found)


def next_team_id(ids: Iterable[str]) -> str:
    numbers = [int(team_id[1:]) for team_id in ids if TEAM_ID.fullmatch(team_id)]
    return f"T{max(numbers, default=0) + 1:04d}"


def validate_new_team(fields: Mapping[str, object]) -> str | None:
    for name in TEAM_FIELDS:
        value = fields.get(name)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= FIELD_MAX:
            return FIELD_LENGTH[name]
    if fields.get("function") not in FUNCTIONS:
        return UNKNOWN_FUNCTION
    return None


def validate_move(tree: OrgTree, team_id: str, new_parent: str) -> str | None:
    team = tree.nodes.get(team_id)
    if team is None:
        return UNKNOWN_TEAM
    if team.parent_id is None:
        return ROOT_CANNOT_MOVE
    if team.removed:
        return REMOVED_CANNOT_MOVE
    parent = tree.nodes.get(new_parent)
    if parent is None:
        return UNKNOWN_PARENT
    if parent.removed:
        return UNDER_REMOVED
    if parent.id == team.id:
        return UNDER_ITSELF
    if team.id in _lineage(tree.nodes, parent.id):
        return UNDER_DESCENDANT
    return None


def validate_remove(
    tree: OrgTree, team_id: str, active_member_counts: Mapping[str, int]
) -> str | None:
    team = tree.nodes.get(team_id)
    if team is None:
        return UNKNOWN_TEAM
    if team.parent_id is None:
        return ROOT_CANNOT_BE_REMOVED
    if team.removed:
        return ALREADY_REMOVED
    if descendants(tree, team.id):
        return HAS_CHILD_TEAMS
    if active_member_counts.get(team.id, 0) > 0:
        return HAS_ACTIVE_USERS
    return None


def matching_rules(
    tree: OrgTree,
    proposer_id: str,
    proposer_team_id: str | None,
    approver_id: str,
    approver_team_id: str | None,
    approver_active: bool,
) -> tuple[Rule, ...]:
    approver_team = _active(tree, approver_team_id)
    if approver_team is None or _refusal(proposer_id, approver_id, approver_active, approver_team):
        return ()
    is_global = approver_team.function == "global_approver"
    proposer_team = _active(tree, proposer_team_id)
    if proposer_team is None:
        # A removed or unknown proposer Team has no Teams above it, so only rule F applies.
        return ("F",) if is_global else ()
    above = ancestors(tree, proposer_team.id)
    rules: list[Rule] = []
    if approve_capable(approver_team) and any(node.id == approver_team.id for node in above):
        rules.append("H")
    if is_global and proposer_team.function != "global_approver":
        rules.append("G")
    if is_global and not any(approve_capable(node) for node in above):
        rules.append("F")
    return tuple(rules)


def approval_decision(
    tree: OrgTree,
    proposer_id: str,
    proposer_team_id: str | None,
    approver_id: str,
    approver_team_id: str | None,
    approver_active: bool,
) -> Decision:
    approver_team = _active(tree, approver_team_id)
    reason = _refusal(proposer_id, approver_id, approver_active, approver_team)
    if reason is None:
        rules = matching_rules(
            tree, proposer_id, proposer_team_id, approver_id, approver_team_id, approver_active
        )
        if rules:
            return Decision(allowed=True, rule=rules[0], reason=None)
        # Only a read-only Team above the proposer hears that its Team can't approve.
        above = ancestors(tree, proposer_team_id)
        is_above = approver_team is not None and any(node.id == approver_team.id for node in above)
        reason = TEAM_CANNOT_APPROVE if is_above else HIGHER_TEAM_ONLY
    return Decision(allowed=False, rule=None, reason=reason)


def readable_sources(team_id: str | None, grants: Mapping[str, frozenset[str]]) -> frozenset[str]:
    if team_id is None:
        return frozenset()
    return grants.get(team_id, frozenset()) | {team_id}


def replicate_parent(
    tree: OrgTree, grants: Mapping[str, frozenset[str]], team_id: str
) -> frozenset[str]:
    team = tree.nodes.get(team_id)
    if team is None:
        raise OrgRuleError(UNKNOWN_TEAM)
    if team.parent_id is None:
        raise OrgRuleError(NO_PARENT)
    # A Team's own source stays implicit (D7), so neither replicate offers it.
    return (grants.get(team.parent_id, frozenset()) | {team.parent_id}) - {team.id}


def replicate_children(
    tree: OrgTree, grants: Mapping[str, frozenset[str]], team_id: str
) -> frozenset[str]:
    if team_id not in tree.nodes:
        raise OrgRuleError(UNKNOWN_TEAM)
    below = descendants(tree, team_id)
    if not below:
        raise OrgRuleError(NO_TEAMS_BELOW)
    chosen = frozenset(node.id for node in below).union(
        *(grants.get(node.id, frozenset()) for node in below)
    )
    return chosen - {team_id}


def access_diff(was: Iterable[str], now: Iterable[str]) -> tuple[frozenset[str], frozenset[str]]:
    before, after = frozenset(was), frozenset(now)
    return after - before, before - after


def order_sources(sources: Iterable[DataSource], tree: OrgTree) -> list[Section]:
    seeds: list[DataSource] = []
    teams: list[tuple[TeamNode, DataSource]] = []
    for source in sources:
        if source.kind == "seed":
            seeds.append(source)
            continue
        team = tree.nodes.get(source.team_id or source.id)
        if team is None:
            raise OrgRuleError(f"Data source {source.id} names a Team that doesn't exist.")
        teams.append((team, source))
    seeds.sort(key=lambda source: (source.label.casefold(), source.id))
    teams.sort(key=lambda pair: team_sort_key(pair[0]))
    return [
        Section("External sources", tuple((source.id, source.label) for source in seeds)),
        Section("Teams", tuple((source.id, team_label(team)) for team, source in teams)),
    ]


def seed_source_id(label: str, *, text_category: bool = False) -> str:
    # Letters, marks and digits outside ASCII would be lost ("Café" would get the id of "Caf") or,
    # like the Kelvin sign, lowered to ASCII. Other characters outside ASCII are separators (D7).
    if any(not char.isascii() and unicodedata.category(char)[0] in "LMN" for char in label):
        raise OrgRuleError(NOT_ASCII_LETTERS)
    slug = _NOT_SLUG.sub("-", label.lower()).strip("-")
    if not slug:
        raise OrgRuleError(NO_SLUG)
    # The text category "cnb-informant" and the agency "CNB Informant" need two ids.
    return f"seed-text-{slug}" if text_category else f"seed-{slug}"


def _active(tree: OrgTree, team_id: str | None) -> TeamNode | None:
    node = tree.nodes.get(team_id) if team_id is not None else None
    return node if node is not None and not node.removed else None


def _lineage(teams: Mapping[str, TeamNode], team_id: str) -> list[str]:
    found: list[str] = []
    seen = {team_id}
    parent_id = teams[team_id].parent_id
    while parent_id is not None:
        if parent_id in seen:
            raise OrgRuleError(f"Team {team_id} doesn't lead up to the root Team.")
        seen.add(parent_id)
        found.append(parent_id)
        parent_id = teams[parent_id].parent_id
    return found


def _refusal(
    proposer_id: str, approver_id: str, approver_active: bool, approver_team: TeamNode | None
) -> str | None:
    # Staff ids are unique ignoring case, so ids that differ only in case are one person.
    if approver_id.casefold() == proposer_id.casefold():
        return SAME_PERSON
    if not approver_active:
        return ACCOUNT_NOT_SET_UP
    if approver_team is None:
        return NO_TEAM
    return None
