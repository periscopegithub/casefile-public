"""Task 16: replicate previews of a Team's access (contract section 4.2)."""

from collections.abc import Callable, Iterable
from typing import Any, Final

import httpx
import org_fixture
import pytest
from test_admin_routes import (
    ACCESS_CHANGED,
    ADMIN,
    ADMINS_ONLY,
    REMOVED_LOCKED,
    SEED_IDS,
    TEAM_ORDER,
    UNKNOWN_TEAM,
    access,
    checked,
    events,
    grant,
    items,
    new_team,
    remove_team,
    removed_team,
)
from test_approval_paths import ok, refused

from harbor.config import Settings
from harbor.org_rules import access_diff, replicate_children

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
D7_ORDER: Final = (*SEED_IDS, *TEAM_ORDER)
LISTS: Final = ("was", "now", "added", "removed")


def in_d7_order(ids: Iterable[str]) -> list[str]:
    return sorted(ids, key=D7_ORDER.index)


def ids(entries: list[dict[str, str]]) -> list[str]:
    return [entry["id"] for entry in entries]


async def replicate(client: httpx.AsyncClient, team_id: str, mode: str) -> httpx.Response:
    return await client.post(f"{ADMIN}/teams/{team_id}/access/replicate", json={"mode": mode})


async def test_replicate_children_on_t0001_equals_the_org_rules_result(
    client_as: Clients, org: org_fixture.Org
) -> None:
    # When local-developer previews "replicate all children" on the root
    preview = ok(await replicate(client_as("local-developer"), "T0001", "children"))

    # Then now is the org_rules result and was the root's grants
    now = replicate_children(org.tree, org.grants, "T0001")
    added, removed = access_diff(org.grants["T0001"], now)
    assert set(ids(preview["now"])) == now
    assert set(ids(preview["was"])) == org.grants["T0001"]
    assert (set(ids(preview["added"])), set(ids(preview["removed"]))) == (added, removed)
    assert (preview["added"], preview["removed"]) == ([], [])

    # And every list is labelled and in D7 order
    for name in LISTS:
        assert preview[name] == items(in_d7_order(ids(preview[name]))), name
    assert preview["access_version"] == 2


async def test_replicate_parent_on_t0003_is_the_parents_grants_and_source(
    client_as: Clients,
) -> None:
    # When local-developer previews "replicate parent" on T0003
    preview = ok(await replicate(client_as("local-developer"), "T0003", "parent"))

    # Then now is T0002's grants and T0002 itself, without T0003's own source
    others = [seed for seed in SEED_IDS if seed not in {"seed-cnb-surveillance", "seed-spf"}]
    assert preview == {
        "was": items(("seed-cnb-surveillance", "seed-spf")),
        "now": items((*SEED_IDS, "T0002")),
        "added": items((*others, "T0002")),
        "removed": [],
        "access_version": 2,
    }


async def test_replicate_children_on_t0002_is_t0003s_grants_and_source(
    client_as: Clients,
) -> None:
    # When local-developer previews "replicate all children" on T0002
    preview = ok(await replicate(client_as("local-developer"), "T0002", "children"))

    # Then now is T0003's grants and T0003, and the other seeds are removed
    others = [seed for seed in SEED_IDS if seed not in {"seed-cnb-surveillance", "seed-spf"}]
    assert preview == {
        "was": items((*SEED_IDS, "T0003")),
        "now": items(("seed-cnb-surveillance", "seed-spf", "T0003")),
        "added": [],
        "removed": items(others),
        "access_version": 2,
    }


async def test_replicate_never_writes(settings: Settings, client_as: Clients) -> None:
    admin = client_as("local-developer")
    teams = ("T0001", "T0002", "T0003", "T0004", "T0005", "T0006")

    async def snapshot() -> tuple[list[dict[str, Any]], int]:
        return [await access(admin, team_id) for team_id in teams], len(await events(settings))

    # Given every Team's access and the admin event count
    before = await snapshot()

    # When both modes are previewed on several Teams
    for team_id in teams:
        for mode in ("parent", "children"):
            answer = await replicate(admin, team_id, mode)
            assert answer.status_code in {200, 422}, answer.text
    assert (await replicate(admin, "T0002", "children")).status_code == 200

    # Then no Team's access, access version or event changed
    assert await snapshot() == before


async def test_replicate_refusals(settings: Settings, client_as: Clients) -> None:
    admin = client_as("local-developer")

    # Given the root, a Team with no Team below it and a Team whose only child is removed
    refused(await replicate(admin, "T0001", "parent"), 422, "This Team has no parent.")
    refused(await replicate(admin, "T0003", "children"), 422, "This Team has no Teams below it.")
    removed = await removed_team(settings, "T0004")
    refused(await replicate(admin, "T0004", "children"), 422, "This Team has no Teams below it.")

    # Then a removed Team, an unknown Team and an unknown mode are refused too
    refused(await replicate(admin, removed, "parent"), 422, REMOVED_LOCKED)
    refused(await replicate(admin, "T0999", "parent"), 404, UNKNOWN_TEAM)
    siblings = await replicate(admin, "T0002", "siblings")
    assert siblings.status_code == 422, siblings.text

    # And ana is not a system admin
    refused(await replicate(client_as("ana"), "T0002", "children"), 403, ADMINS_ONLY)


async def test_removed_descendants_are_left_out_and_the_own_source_never_appears(
    settings: Settings, client_as: Clients
) -> None:
    # Given T0003 granted T0002, and a removed T0007 under T0003 that read OSINT
    await grant(settings, "T0003", "T0002")
    below = await new_team(settings, "T0003")
    await grant(settings, below, "seed-osint")
    await remove_team(settings, below)

    # When local-developer previews "replicate all children" on T0002
    preview = ok(await replicate(client_as("local-developer"), "T0002", "children"))

    # Then the removed Team's grant is left out, and T0002 is in none of the lists
    assert ids(preview["now"]) == ["seed-cnb-surveillance", "seed-spf", "T0003"]
    assert [name for name in LISTS if "T0002" in ids(preview[name])] == []
    assert below not in ids(preview["now"])


async def test_confirming_a_replicate_saves_now_and_a_stale_confirm_is_refused(
    client_as: Clients,
) -> None:
    admin = client_as("local-developer")

    # Given a preview of "replicate all children" on T0002
    preview = ok(await replicate(admin, "T0002", "children"))
    confirm = {
        "expected_access_version": preview["access_version"],
        "source_ids": ids(preview["now"]),
    }

    # When it is confirmed
    ok(await admin.put(f"{ADMIN}/teams/T0002/access", json=confirm))

    # Then T0002 reads exactly now
    assert checked(await access(admin, "T0002")) == ids(preview["now"])

    # And confirming the same preview again is refused
    refused(await admin.put(f"{ADMIN}/teams/T0002/access", json=confirm), 409, ACCESS_CHANGED)
