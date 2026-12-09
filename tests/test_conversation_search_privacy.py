import httpx
import org_fixture
import pytest
from fastapi import Request
from test_conversation_search_support import (
    ADMIN_TOKEN,
    BASE,
    SearchLab,
    add_history,
    conversation,
    evidence_turn,
    personal_turn,
)

from harbor import chat_routes
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import JobRow
from harbor.org_rules import ACCOUNT_NOT_SET_UP

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_conversation_search_support"]


@pytest.mark.parametrize("administrator", [False, True])
async def test_search_is_private_to_the_owner_even_for_administrators(
    search_lab: SearchLab, administrator: bool
) -> None:
    await add_history(search_lab, conversation("member-only", "amber member"), (evidence_turn(),))
    await add_history(
        search_lab,
        conversation("admin-only", "amber administrator").model_copy(
            update={"user_id": "search-admin"}
        ),
        (evidence_turn(),),
    )
    headers = {"Authorization": f"Bearer {ADMIN_TOKEN.get_secret_value()}"} if administrator else {}

    response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"}, headers=headers)

    assert response.status_code == 200
    assert [hit["conversation"]["id"] for hit in response.json()] == [
        "admin-only" if administrator else "member-only"
    ]


async def test_search_has_the_same_non_member_and_anonymous_denial_as_listing(
    search_lab: SearchLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given anonymous requests, and then an authenticated identity without an Ontograph user.
    paths = (BASE, f"{BASE}/search")
    anonymous = [await search_lab.client.get(path, headers={"Authorization": ""}) for path in paths]

    async def non_member(request: Request, settings: Settings) -> Identity:
        return Identity(id="no-membership")

    monkeypatch.setattr(chat_routes, "identify", non_member)

    # When the non-member lists and searches conversations.
    outside = [await search_lab.client.get(path) for path in paths]

    # Then search refuses both exactly as listing does.
    assert [response.status_code for response in anonymous] == [401, 401]
    assert [(response.status_code, response.json()) for response in outside] == [
        (403, {"detail": ACCOUNT_NOT_SET_UP})
    ] * 2


async def test_viewer_can_search_own_history_as_with_listing(search_lab: SearchLab) -> None:
    await add_history(search_lab, conversation("viewer"), (evidence_turn(),))
    async with search_lab.database.sessions.begin() as session:
        await org_fixture.add_member(session, "local-developer", "investigator")

    response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"})

    assert response.status_code == 200
    assert [hit["conversation"] for hit in response.json()] == (
        await search_lab.client.get(BASE)
    ).json()


@pytest.mark.parametrize("mismatch", ["user", "kind"])
async def test_mislinked_jobs_cannot_supply_search_text(
    search_lab: SearchLab, mismatch: str
) -> None:
    run = evidence_turn()
    await add_history(search_lab, conversation("owned"), (run,))
    async with search_lab.database.sessions.begin() as session:
        job = await session.get(JobRow, run.id)
        assert job is not None
        if mismatch == "user":
            job.user_id = "someone-else"
        else:
            job.kind = "investigate"

    response = await search_lab.client.get(f"{BASE}/search", params={"q": "amber"})

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(
    ("host", "peer", "headers"),
    [
        ("127.0.0.1", "127.0.0.1", {"Sec-Fetch-Site": "cross-site"}),
        ("127.0.0.1", "127.0.0.1", {"Origin": "https://other.invalid"}),
        ("127.0.0.1", "127.0.0.1", {"X-Forwarded-Host": "127.0.0.1"}),
        ("localhost", "127.0.0.1", {}),
        ("127.0.0.1", "192.0.2.1", {}),
    ],
)
async def test_personal_content_and_match_existence_require_the_original_transport_gate(
    search_lab: SearchLab, host: str, peer: str, headers: dict[str, str]
) -> None:
    await add_history(search_lab, conversation("personal"), (personal_turn(),))
    request_headers = httpx.Headers(search_lab.client.headers)
    request_headers.update(headers)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=search_lab.app, client=(peer, 12345)),
        base_url=f"http://{host}",
        headers=request_headers,
    ) as client:
        for query in ("cedar", "personal question", "unmatched-secret"):
            response = await client.get(f"{BASE}/search", params={"q": query})
            assert response.status_code == 403
            assert "cedar" not in response.text
        listed = await client.get(BASE)
        empty = await client.get(f"{BASE}/search")

    assert listed.status_code == empty.status_code == 200
    assert empty.json()[0]["snippet"] == "Shipment review"
    assert empty.json()[0]["matched_field"] == "title"
    assert "cedar" not in empty.text


async def test_authenticated_member_still_requires_ai_membership_for_personal_text(
    search_lab: SearchLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def authenticated_outsider(request: Request, settings: Settings) -> Identity:
        return Identity(id="authenticated-outsider")

    monkeypatch.setattr(chat_routes, "identify", authenticated_outsider)
    async with search_lab.database.sessions.begin() as session:
        await org_fixture.add_member(session, "authenticated-outsider", "investigator")
    await add_history(
        search_lab,
        conversation("personal").model_copy(update={"user_id": "authenticated-outsider"}),
        (personal_turn(),),
    )

    response = await search_lab.client.get(f"{BASE}/search", params={"q": "cedar"})

    assert response.status_code == 403
    assert "local identities" in response.json()["detail"]
    assert "cedar" not in response.text
    assert (await search_lab.client.get(BASE)).status_code == 200
    assert (await search_lab.client.get(f"{BASE}/search")).status_code == 200
