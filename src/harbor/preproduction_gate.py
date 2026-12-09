import hmac

from fastapi import HTTPException, Request

from harbor.config import Settings


def require_remote_transport(request: Request, settings: Settings) -> None:
    """Authenticate the local proxy hop independently of the application user."""
    supplied = request.headers.get("x-origin-secret", "")
    expected = settings.preproduction_origin_secret.get_secret_value()
    origin = request.headers.get("origin")
    same_origin_read = (
        origin is None
        and request.method in {"GET", "HEAD"}
        and request.headers.get("sec-fetch-site") == "same-origin"
    )
    if (
        request.client is None
        or request.client.host != "127.0.0.1"
        or len(expected) < 32
        or not hmac.compare_digest(supplied.encode(), expected.encode())
        or not (origin == settings.preproduction_origin or same_origin_read)
    ):
        raise HTTPException(403, "Use the authorized pre-production application")
