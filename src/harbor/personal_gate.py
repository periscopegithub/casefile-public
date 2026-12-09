from fastapi import HTTPException, Request

from harbor.auth import Identity
from harbor.config import Settings


def require_loopback(request: Request, *, callback: bool = False) -> None:
    if (
        request.client is None
        or request.client.host != "127.0.0.1"
        or request.url.hostname != "127.0.0.1"
        or request.url.scheme != "http"
        or any(
            header in request.headers
            for header in (
                "forwarded",
                "x-forwarded-for",
                "x-forwarded-host",
                "x-forwarded-proto",
            )
        )
    ):
        raise HTTPException(403, "Organisation AI is available only on this Mac")
    if callback:
        return
    origin = request.headers.get("origin")
    same_origin = str(request.base_url).rstrip("/")
    if origin != same_origin and not (
        origin is None
        and request.method == "GET"
        and request.headers.get("sec-fetch-site") == "same-origin"
    ):
        raise HTTPException(403, "Organisation AI requires a same-origin request")


def require_ai_admin(settings: Settings, user: Identity) -> None:
    if settings.preproduction_enabled:
        require_ai_member(settings, user)
    if (
        settings.auth_mode != "development" and not settings.preproduction_enabled
    ) or user.id not in settings.ai_administrators:
        raise HTTPException(403, "Organisation AI settings are limited to AI administrators")


def require_ai_member(settings: Settings, user: Identity) -> None:
    if settings.preproduction_enabled:
        if user.id not in settings.preproduction_user_ids:
            raise HTTPException(403, "This identity is not admitted to pre-production")
        return
    if settings.auth_mode != "development" or (
        user.id != "local-developer" and user.id not in settings.development_users
    ):
        raise HTTPException(403, "Organisation AI is limited to this deployment's local identities")


def require_ai_transport(request: Request, settings: Settings) -> None:
    if settings.deployment_profile == "preproduction":
        from harbor.preproduction_gate import require_remote_transport

        require_remote_transport(request, settings)
    else:
        require_loopback(request)


def require_personal_enabled(settings: Settings) -> None:
    if not settings.personal_ai_enabled:
        raise HTTPException(
            503, "Organisation AI is disabled; start the API and worker with --personal-ai"
        )
