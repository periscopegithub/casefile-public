from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from test_preproduction_gate import ADMIN, MEMBER, preproduction, request

from harbor.auth import identify


@pytest.mark.anyio
@pytest.mark.parametrize("subject,admitted", [(ADMIN, True), (MEMBER, True), ("outsider", False)])
async def test_supabase_identity_requires_explicit_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, subject: str, admitted: bool
) -> None:
    settings = preproduction(tmp_path)
    factory = httpx.AsyncClient

    def upstream(incoming: httpx.Request) -> httpx.Response:
        assert str(incoming.url) == settings.supabase_url + "/auth/v1/user"
        return httpx.Response(
            200,
            json={
                "id": subject,
                "email": f"{subject}@example.org",
                "email_confirmed_at": "2026-11-01T00:00:00Z",
            },
        )

    def auth_client(*, timeout: float, follow_redirects: bool) -> httpx.AsyncClient:
        return factory(
            transport=httpx.MockTransport(upstream),
            timeout=timeout,
            follow_redirects=follow_redirects,
        )

    monkeypatch.setattr("harbor.auth.httpx.AsyncClient", auth_client)
    incoming = request(settings.preproduction_origin)
    incoming.scope["headers"].append((b"authorization", b"Bearer fictional-auth-token"))
    if admitted:
        assert (await identify(incoming, settings)).id == subject
    else:
        with pytest.raises(HTTPException) as denied:
            await identify(incoming, settings)
        assert denied.value.status_code == 403
