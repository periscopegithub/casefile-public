from fastapi import APIRouter, HTTPException, Request
from starlette.responses import Response

from harbor.assistant.cards import card_asset
from harbor.assistant.composition import effective_assistant
from harbor.config import Settings
from harbor.database import Database
from harbor.personal_gate import require_ai_transport


class UnsafeCardConfiguration(ValueError):
    """Experimental code is never allowed in either pre-production profile."""


def create_card_router(database: Database, settings: Settings) -> APIRouter:
    if settings.preproduction_enabled and settings.assistant_allow_installed_cards:
        raise UnsafeCardConfiguration("Pre-production cannot serve installed cards")
    router = APIRouter(prefix="/api/assistant/cards")

    @router.get("/{plugin_id}")
    @router.get("/{plugin_id}/{digest}")
    async def card(request: Request, plugin_id: str, digest: str | None = None) -> Response:
        require_ai_transport(request, settings)
        async with database.sessions() as session:
            assistant = await effective_assistant(session, settings)
        asset = card_asset(settings, plugin_id, assistant)
        if asset is None or (digest is not None and digest != asset.sha256):
            raise HTTPException(404, "Card unavailable")
        return Response(
            asset.content,
            media_type="text/javascript",
            headers={
                "ETag": f'"{asset.sha256}"',
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
