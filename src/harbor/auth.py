import hmac
from typing import Final

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.config import Settings
from harbor.org_rules import ACCOUNT_NOT_SET_UP, NO_TEAM, Function, TeamNode

ADMINS_ONLY: Final = "System admins only."


class Identity(BaseModel):
    id: str
    email: str = ""
    by_email: bool = False


class Member(Identity):
    """A signed-in user as stored; `id` is the staff id."""

    model_config = ConfigDict(frozen=True)
    display_name: str
    team: TeamNode | None
    is_admin: bool
    readable: frozenset[str]

    @property
    def staff_id(self) -> str:
        return self.id

    @property
    def function(self) -> Function | None:
        return None if self.team is None else self.team.function


class SupabaseUser(BaseModel):
    id: str
    email: str | None = None
    email_confirmed_at: str | None = None


async def identify(request: Request, settings: Settings) -> Identity:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in to access this workspace")
    match settings.auth_mode:
        case "development":
            forwarded = any(
                h in request.headers
                for h in (
                    "forwarded",
                    "x-forwarded-for",
                    "cf-ray",
                    "cf-connecting-ip",
                )
            )
            local = request.url.hostname in {"localhost", "127.0.0.1", "testserver"}
            expected = settings.development_token.get_secret_value()
            if forwarded or not local or len(expected) < 32:
                raise HTTPException(403, "Development authentication is local-only")
            if hmac.compare_digest(token.encode(), expected.encode()):
                return Identity(id="local-developer")
            listed = [
                name
                for name, value in settings.development_users.items()
                if hmac.compare_digest(token.encode(), value.get_secret_value().encode())
            ]
            if not listed:
                raise HTTPException(401, "Invalid development token")
            return Identity(id=listed[0])
        case "supabase":
            if not settings.supabase_url.startswith("https://"):
                raise HTTPException(503, "Supabase authentication is not configured")
            try:
                async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                    response = await client.get(
                        settings.supabase_url.rstrip("/") + "/auth/v1/user",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "apikey": settings.supabase_publishable_key,
                        },
                    )
            except httpx.HTTPError as exc:
                raise HTTPException(503, "Authentication service unavailable") from exc
            if response.status_code != 200:
                raise HTTPException(401, "Session expired or invalid")
            user = SupabaseUser.model_validate(response.json())
            if settings.preproduction_enabled and user.id not in settings.preproduction_user_ids:
                raise HTTPException(403, "This identity is not admitted to pre-production")
            if settings.preproduction_enabled:
                from harbor.preproduction_limits import subject_rate_limit

                subject_rate_limit.check(settings.preproduction_origin, user.id)
            if not user.email_confirmed_at or user.email is None or not user.email.strip():
                raise HTTPException(403, ACCOUNT_NOT_SET_UP)
            return Identity(id=user.id, email=user.email.strip().lower(), by_email=True)


async def require_member(
    session: AsyncSession, identity: Identity, *, needs_team: bool = True, lock: bool = False
) -> Member:
    if identity.by_email:
        record = await org_store.user_by_email(session, identity.email, lock=lock)
    else:
        record = await org_store.user_record(session, identity.id, lock=lock)
    if record is None or not record.active:
        raise HTTPException(403, ACCOUNT_NOT_SET_UP)
    team = record.team if record.team is not None and not record.team.removed else None
    if needs_team and team is None:
        raise HTTPException(403, NO_TEAM)
    return Member(
        id=record.staff_id,
        email=record.sign_in_email or "",
        display_name=record.display_name,
        team=team,
        is_admin=record.is_admin,
        readable=record.readable,
    )


def require_admin(user: Identity) -> Member:
    """System admins only (D11); an admin reads data by her Team like everyone else."""
    if not isinstance(user, Member) or not user.is_admin:
        raise HTTPException(403, ADMINS_ONLY)
    return user
