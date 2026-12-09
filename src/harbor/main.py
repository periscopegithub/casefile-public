import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import Response
from starlette.types import Scope

from harbor.action_routes import create_action_router
from harbor.admin_routes import create_admin_router
from harbor.api_contracts import PublicConfig
from harbor.assistant.card_routes import create_card_router
from harbor.assistant.models import personal_connection
from harbor.assistant.plugin_eligibility import PluginEligibilityUnavailable
from harbor.assistant.runtime import assistant_for
from harbor.assistant.seams import PERSONAL_CONNECTION
from harbor.assistant.suggestions import create_suggestions_router
from harbor.change_routes import create_change_router
from harbor.chat_routes import create_chat_router
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_routes import create_dataset_router
from harbor.entity_routes import create_entity_router
from harbor.graph_routes import create_graph_router
from harbor.import_routes import create_import_router
from harbor.join_routes import create_join_router
from harbor.object_routes import create_object_router
from harbor.personal_routes import create_personal_router
from harbor.pipeline_routes import create_pipeline_router
from harbor.presentation import create_presentation_router
from harbor.property_lineage import create_lineage_router
from harbor.review_queue import create_review_router
from harbor.routes import create_router
from harbor.source_documents import create_source_document_router
from harbor.trigger_routes import create_trigger_router
from harbor.type_routes import create_type_router

SPA_RESERVED: Final = frozenset({"api", "health", "assets"})


class SpaStaticFiles(StaticFiles):
    """The built web app with a history-API fallback (D4)."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as error:
            if error.status_code != 404 or path.split("/", 1)[0] in SPA_RESERVED:
                raise
        return await super().get_response("index.html", scope)


def create_app(settings: Settings | None = None) -> FastAPI:
    from harbor.dashboard_routes import create_dashboard_router
    from harbor.operations_routes import create_operations_router
    from harbor.summary_routes import create_summary_router

    config = settings or Settings().model_copy(update={"personal_ai_enabled": False})
    assistant = assistant_for(config)
    config = assistant.effective(config)
    database = Database(config)
    connection = (assistant.ctx.find(PERSONAL_CONNECTION) or personal_connection)(config)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            await database.verify_schema()
            yield
        finally:
            await database.close()

    app = FastAPI(title="Ontograph", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(PluginEligibilityUnavailable)
    async def unavailable_plugins(_: Request, exc: PluginEligibilityUnavailable) -> JSONResponse:
        logging.getLogger("harbor.assistant").error("plugin_eligibility.unavailable")
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    if config.preproduction_enabled:
        from harbor.preproduction_middleware import PreproductionMiddleware

        app.add_middleware(PreproductionMiddleware, settings=config)
    app.include_router(create_router(database, config))
    app.include_router(create_card_router(database, config))
    app.include_router(create_object_router(database, config))
    app.include_router(create_action_router(database, config))
    app.include_router(create_review_router(database, config))
    app.include_router(create_admin_router(database, config))
    app.include_router(create_type_router(database, config))
    app.include_router(create_presentation_router(database, config))
    app.include_router(create_entity_router(database, config))
    app.include_router(create_suggestions_router(database, config))
    app.include_router(create_source_document_router(database, config))
    app.include_router(create_change_router(database, config))
    app.include_router(create_trigger_router(database, config))
    app.include_router(create_lineage_router(database, config))
    app.include_router(create_graph_router(database, config))
    app.include_router(create_chat_router(database, config, connection))
    app.include_router(create_personal_router(database, config, connection))
    if config.preproduction_enabled:
        from harbor.admin_test_routes import create_admin_test_router

        app.include_router(create_admin_test_router(database, config, connection))
    app.include_router(create_import_router(database, config))
    app.include_router(create_dataset_router(database, config))
    app.include_router(create_pipeline_router(database, config))
    app.include_router(create_join_router(database, config))
    app.include_router(create_operations_router(database, config))
    app.include_router(create_summary_router(database, config))
    app.include_router(create_dashboard_router(database, config))
    if config.auth_mode == "development":
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
        )

    @app.get("/api/config")
    def public_config() -> PublicConfig:
        return PublicConfig(
            auth_mode=config.auth_mode,
            supabase_url=config.supabase_url,
            supabase_publishable_key=config.supabase_publishable_key,
            ai_available=config.ai_available,
            deployment_profile=config.deployment_profile,
            connection_console_url=config.preproduction_console_origin
            if config.preproduction_enabled
            else None,
            release_id=config.preproduction_release_id if config.preproduction_enabled else None,
            qa=config.qa_mode,
        )

    @app.get("/health", response_model=str)
    def health() -> str:
        return "ok"

    if config.web_dir.is_dir() and config.deployment_profile != "preproduction":
        app.mount("/", SpaStaticFiles(directory=config.web_dir, html=True), name="web")
    return app
