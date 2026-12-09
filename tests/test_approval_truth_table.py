from dataclasses import replace
from typing import TYPE_CHECKING

import org_fixture
import pytest
from fastapi import HTTPException

from harbor.auth import Identity, Member, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import Decision, OrgTree, TeamNode, approval_decision, matching_rules

if TYPE_CHECKING:
    from harbor.approval import ApprovalItem, ApprovalStatus

# The D16 standard org.
TEAMS = (
    TeamNode("T0001", None, "Head office", "Global", "Global", "read_approve"),
    TeamNode("T0002", "T0001", "Narcotics", "Singapore", "APAC", "read_approve"),
    TeamNode("T0003", "T0002", "Intel unit", "Singapore", "APAC", "read"),
    TeamNode("T0004", "T0001", "Financial crime", "Singapore", "APAC", "read"),
    TeamNode("T0005", "T0001", "Compliance", "Global", "Global", "global_approver"),
    TeamNode("T0006", "T0005", "Audit", "Hong Kong", "APAC", "global_approver"),
)
TREE = OrgTree.from_nodes(TEAMS)
# Staff id -> (Team id, active).
USERS: dict[str, tuple[str | None, bool]] = {
    "local-developer": ("T0001", True),
    "ana": ("T0003", True),
    "ben": ("T0002", True),
    "cara": ("T0001", True),
    "vic": ("T0004", True),
    "gil": ("T0005", True),
    "hal": ("T0006", True),
    "zoe": (None, True),
    "ida": ("T0003", False),
}
PROPOSERS = ("ana", "vic", "ben", "cara", "gil", "hal")

PROPOSED = "You proposed this change"
NOT_SET_UP = "Your account isn't set up in Ontograph. Ask a system admin."
NO_TEAM = "Ask a system admin to assign you to a Team."
CANNOT_APPROVE = "Your Team can't approve changes"
NOT_HIGHER = "Only a higher Team or a global approver can approve this change"

# The D16 truth-table rows: (proposer, approver, every rule that applies; the first decides).
ALLOWED = [
    ("ana", "ben", ("H",)),
    ("ana", "cara", ("H",)),
    ("ana", "local-developer", ("H",)),
    ("ana", "gil", ("G",)),
    ("ana", "hal", ("G",)),
    ("vic", "cara", ("H",)),
    ("vic", "local-developer", ("H",)),
    ("vic", "gil", ("G",)),
    ("vic", "hal", ("G",)),
    ("ben", "cara", ("H",)),
    ("ben", "local-developer", ("H",)),
    ("ben", "gil", ("G",)),
    ("ben", "hal", ("G",)),
    ("cara", "gil", ("G", "F")),
    ("cara", "hal", ("G", "F")),
    ("gil", "cara", ("H",)),
    ("gil", "local-developer", ("H",)),
    ("hal", "gil", ("H",)),
    ("hal", "cara", ("H",)),
    ("hal", "local-developer", ("H",)),
]
REFUSED = [
    ("ana", "vic", NOT_HIGHER),
    ("ana", "ana", PROPOSED),
    ("vic", "ben", NOT_HIGHER),
    ("ben", "ana", NOT_HIGHER),
    ("ben", "vic", NOT_HIGHER),
    ("ben", "ben", PROPOSED),
    ("cara", "local-developer", NOT_HIGHER),
    ("cara", "ben", NOT_HIGHER),
    ("cara", "ana", NOT_HIGHER),
    ("cara", "vic", NOT_HIGHER),
    ("cara", "cara", PROPOSED),
    ("gil", "hal", NOT_HIGHER),
    ("gil", "ben", NOT_HIGHER),
    ("gil", "ana", NOT_HIGHER),
    ("gil", "vic", NOT_HIGHER),
    ("gil", "gil", PROPOSED),
    ("hal", "ben", NOT_HIGHER),
    ("hal", "ana", NOT_HIGHER),
    ("hal", "vic", NOT_HIGHER),
    ("hal", "hal", PROPOSED),
]
# The two pairs D16 leaves out of vic's row.
UNLISTED = [("vic", "ana", NOT_HIGHER), ("vic", "vic", PROPOSED)]


def decide(tree: OrgTree, proposer: str, approver: str) -> tuple[Decision, tuple[str, ...]]:
    proposer_team = USERS[proposer][0]
    approver_team, active = USERS[approver]
    return (
        approval_decision(tree, proposer, proposer_team, approver, approver_team, active),
        matching_rules(tree, proposer, proposer_team, approver, approver_team, active),
    )


def allowed(rule: str) -> Decision:
    return Decision(allowed=True, rule=rule, reason=None)


def refused(reason: str) -> Decision:
    return Decision(allowed=False, rule=None, reason=reason)


def without(team_id: str) -> OrgTree:
    return OrgTree.from_nodes(replace(team, removed=team.id == team_id) for team in TEAMS)


READ_ONLY_ROOT = OrgTree.from_nodes((replace(TEAMS[0], function="read"), *TEAMS[1:]))


@pytest.mark.parametrize(
    ("proposer", "approver", "rules"),
    ALLOWED,
    ids=[f"{approver}-approves-{proposer}" for proposer, approver, _ in ALLOWED],
)
def test_each_allowed_pair_in_the_table_is_allowed_by_its_rules(
    proposer: str, approver: str, rules: tuple[str, ...]
) -> None:
    # Given the D16 org and a change drafted by the proposer.
    # When the approver asks to approve it.
    decision, matched = decide(TREE, proposer, approver)
    # Then every rule the table names applies, and the first one decides.
    assert matched == rules
    assert decision == allowed(rules[0])


@pytest.mark.parametrize(
    ("proposer", "approver", "reason"),
    REFUSED + UNLISTED,
    ids=[f"{approver}-refused-for-{proposer}" for proposer, approver, _ in REFUSED + UNLISTED],
)
def test_each_refused_pair_in_the_table_gets_its_reason(
    proposer: str, approver: str, reason: str
) -> None:
    decision, matched = decide(TREE, proposer, approver)
    assert matched == ()
    assert decision == refused(reason)


def test_each_row_names_every_active_user_with_a_team_exactly_once() -> None:
    # Given everyone who could approve at all.
    approvers = sorted(name for name, (team, active) in USERS.items() if team and active)
    pairs = [(proposer, approver) for proposer, approver, _ in ALLOWED + REFUSED + UNLISTED]
    # Then the cases above judge each of them once for every proposer.
    for proposer in PROPOSERS:
        assert sorted(a for p, a in pairs if p == proposer) == approvers, proposer


@pytest.mark.parametrize("proposer", PROPOSERS)
def test_an_inactive_user_can_never_approve(proposer: str) -> None:
    # Given ida, inactive in T0003.
    decision, matched = decide(TREE, proposer, "ida")
    assert matched == ()
    assert decision == refused(NOT_SET_UP)


@pytest.mark.parametrize("proposer", PROPOSERS)
def test_a_user_without_a_team_can_never_approve(proposer: str) -> None:
    # Given zoe, an active system admin without a Team.
    decision, matched = decide(TREE, proposer, "zoe")
    assert matched == ()
    assert decision == refused(NO_TEAM)


def test_with_a_read_only_root_a_global_approver_approves_another_by_fallback() -> None:
    # Given the D16 variant where T0001 is read only, so no Team above gil's can approve.
    # When hal asks to approve gil's change.
    decision, matched = decide(READ_ONLY_ROOT, "gil", "hal")
    # Then the fallback rule alone allows it.
    assert matched == ("F",)
    assert decision == allowed("F")
    # And T0001's members can no longer approve anyone's change.
    assert decide(READ_ONLY_ROOT, "gil", "cara")[0] == refused(CANNOT_APPROVE)
    assert decide(READ_ONLY_ROOT, "ana", "local-developer")[0] == refused(CANNOT_APPROVE)
    # And while T0002 above ana's Team can still approve, the fallback rule stays out.
    assert decide(READ_ONLY_ROOT, "ana", "ben") == (allowed("H"), ("H",))
    assert decide(READ_ONLY_ROOT, "ana", "gil") == (allowed("G"), ("G",))


@pytest.mark.parametrize("team", ["T0004", "T0099", None], ids=["removed", "unknown", "none"])
def test_without_an_active_proposer_team_only_the_fallback_rule_applies(team: str | None) -> None:
    # Given vic's change recorded under T0004, which has been removed, or under no known Team.
    tree = without("T0004")
    expected = {
        "gil": allowed("F"),
        "hal": allowed("F"),
        "cara": refused(NOT_HIGHER),
        "local-developer": refused(NOT_HIGHER),
        "ben": refused(NOT_HIGHER),
        "ana": refused(NOT_HIGHER),
        "vic": refused(PROPOSED),
    }
    # When each active user with a Team asks to approve it.
    for approver, decision in expected.items():
        approver_team, active = USERS[approver]
        judged = approval_decision(tree, "vic", team, approver, approver_team, active)
        matched = matching_rules(tree, "vic", team, approver, approver_team, active)
        # Then only a different user in a global approver Team may, by rule F alone.
        assert judged == decision, approver
        assert matched == ((decision.rule,) if decision.allowed else ()), approver


def test_a_removed_proposer_team_leaves_only_the_fallback_rule_for_the_team_above() -> None:
    # Given hal's change recorded under T0006, which has since been removed.
    tree = without("T0006")
    # When gil, in T0005 directly above T0006, asks to approve it.
    # Then rule F allows it instead of rule H.
    assert matching_rules(tree, "hal", "T0006", "gil", "T0005", True) == ("F",)
    assert approval_decision(tree, "hal", "T0006", "gil", "T0005", True) == allowed("F")
    # And cara's read-and-approve Team at the root no longer counts.
    assert approval_decision(tree, "hal", "T0006", "cara", "T0001", True) == refused(NOT_HIGHER)


@pytest.mark.parametrize(
    "tree",
    [TREE, READ_ONLY_ROOT, without("T0004"), without("T0006")],
    ids=["d16", "read-only-root", "without-T0004", "without-T0006"],
)
def test_the_decision_always_agrees_with_the_matching_rules(tree: OrgTree) -> None:
    # Given every pair of D16 users, ida and zoe included, on each tree.
    for proposer in USERS:
        for approver in USERS:
            # When both functions judge the pair.
            decision, matched = decide(tree, proposer, approver)
            # Then the first matching rule decides, and only a refusal has a reason.
            assert decision.rule == (matched[0] if matched else None), (proposer, approver)
            assert decision.allowed == bool(matched), (proposer, approver)
            assert (decision.reason is None) == decision.allowed, (proposer, approver)


async def members(settings: Settings, *staff_ids: str) -> dict[str, Member]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return {sid: await require_member(session, Identity(id=sid)) for sid in staff_ids}
    finally:
        await database.close()


async def statuses(
    settings: Settings, item_for: "dict[str, ApprovalItem]", judged: dict[str, Member]
) -> "dict[tuple[str, str], ApprovalStatus]":
    from harbor import approval

    database = Database(settings)
    try:
        async with database.sessions() as session:
            return {
                (proposer, approver): await approval.approver_status(
                    session,
                    member,
                    item,
                    reads_all=True,
                )
                for proposer, item in item_for.items()
                for approver, member in judged.items()
            }
    finally:
        await database.close()


def proposal_items() -> "dict[str, ApprovalItem]":
    from harbor.approval import ApprovalItem

    return {
        proposer: ApprovalItem("proposal", "x", proposer, USERS[proposer][0], recorded=True)
        for proposer in PROPOSERS
    }


ACTIVE = [sid for sid, (team, active) in USERS.items() if team and active]


@pytest.mark.anyio
async def test_the_database_matrix_matches_the_d16_table(
    settings: Settings, org: org_fixture.Org
) -> None:
    from harbor.approval import ApprovalStatus

    # Given the D16 org in the database and the Members its users resolve to
    judged = await members(settings, *ACTIVE)

    # When approval judges every proposer's proposal for every user with an active Team
    found = await statuses(settings, proposal_items(), judged)

    # Then the allowed pairs are allowed by their first rule
    for proposer, approver, rules in ALLOWED:
        assert found[(proposer, approver)] == ApprovalStatus(True, None, rules[0], True), (
            proposer,
            approver,
        )
    # And the refused pairs carry the table's reason
    for proposer, approver, reason in REFUSED + UNLISTED:
        assert found[(proposer, approver)] == ApprovalStatus(False, reason, None, False), (
            proposer,
            approver,
        )


@pytest.mark.anyio
async def test_the_database_matrix_with_a_read_only_root_lets_hal_approve_gil(
    settings: Settings,
) -> None:
    from harbor.approval import ApprovalStatus

    # Given the D16 variant whose root Team only reads
    await org_fixture.d16(settings, root_function="read")
    judged = await members(settings, "hal", "cara")

    # When approval judges gil's proposal for hal and for cara
    found = await statuses(settings, {"gil": proposal_items()["gil"]}, judged)

    # Then hal approves it by the fallback rule, and cara's read-only Team can't
    assert found[("gil", "hal")] == ApprovalStatus(True, None, "F", True)
    assert found[("gil", "cara")] == ApprovalStatus(False, CANNOT_APPROVE, None, False)


@pytest.mark.anyio
@pytest.mark.parametrize(("staff_id", "reason"), [("ida", NOT_SET_UP), ("zoe", NO_TEAM)])
async def test_ida_and_zoe_never_resolve_to_approvers(
    settings: Settings, org: org_fixture.Org, staff_id: str, reason: str
) -> None:
    # When ida, inactive, and zoe, without a Team, resolve to Members
    # Then neither does, so neither reaches an approval
    with pytest.raises(HTTPException) as refused_member:
        await members(settings, staff_id)
    assert (refused_member.value.status_code, refused_member.value.detail) == (403, reason)


@pytest.mark.anyio
async def test_a_creator_without_a_team_leaves_only_the_fallback_rule(
    settings: Settings, org: org_fixture.Org
) -> None:
    from harbor.approval import ApprovalStatus, creator_item

    # Given a revision whose creator has no users row
    item = creator_item("dataset_revision", "r1", "someone-gone")
    judged = await members(settings, "gil", "cara")

    # When gil and cara judge it
    found = await statuses(settings, {"someone-gone": item}, judged)

    # Then only a global approver may approve it, by the fallback rule
    assert found[("someone-gone", "gil")] == ApprovalStatus(True, None, "F", True)
    assert found[("someone-gone", "cara")] == ApprovalStatus(False, NOT_HIGHER, None, False)


@pytest.mark.anyio
async def test_a_legacy_proposal_is_judged_from_the_root(
    settings: Settings, org: org_fixture.Org
) -> None:
    from harbor.approval import ApprovalStatus, proposal_item
    from harbor.schemas import Proposal

    # Given ana's proposal stored without a recorded Team, as restored from before Task 14
    legacy = Proposal(
        id="p-legacy",
        title="Check the manifest",
        action="create_task",
        expected_version=1,
        evidence_ids=[],
        proposed_by="ana",
        idempotency_key="legacy-proposal-1",
    )
    item = proposal_item(legacy)
    judged = await members(settings, "ben", "gil")

    # Then it counts as proposed from the root Team
    assert item.team_id == "T0001"

    # And only approvers above or beside the root may approve it
    found = await statuses(settings, {"ana": item}, judged)
    assert found[("ana", "ben")] == ApprovalStatus(False, NOT_HIGHER, None, False)
    assert found[("ana", "gil")] == ApprovalStatus(True, None, "G", True)
