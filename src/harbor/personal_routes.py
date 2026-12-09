import logging
import secrets
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from pydantic import Field, JsonValue

from harbor.ai_events import AdminEvent, EventDetail, EventDraft, recent, record
from harbor.assistant.composition import switch_lock
from harbor.assistant.connection_test import test_current_connection
from harbor.assistant.runtime import assistant_for
from harbor.auth import Identity, Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.inference import InferenceUnavailable
from harbor.model_allowance import model_calls_today, reserve_model_call
from harbor.model_connection import ModelConnection
from harbor.organisation_ai import (
    STOP_REASONS,
    UsageReport,
    question_counts,
    stop_questions,
    usage_report,
)
from harbor.personal_auth_types import PersonalAuthError, PersonalStatus
from harbor.personal_gate import (
    require_ai_admin,
    require_ai_member,
    require_ai_transport,
    require_loopback,
    require_personal_enabled,
)
from harbor.personal_reasoning import REGISTRY_VERSION, Effort, supported_efforts
from harbor.plugin_switch_clear import clear_switch_router
from harbor.plugin_switch_contracts import SwitchPlugin
from harbor.plugin_switches import describe_plugins, record_switch, switch_plugin
from harbor.preproduction_oauth import OAuthInitiators, callback_parameters, complete_authorized
from harbor.schemas import Contract


class ConnectionStatus(Contract):
    enabled: bool
    connected: bool = False
    ready: bool = False
    model: str | None = None
    generation: str = ""
    error: str | None = None
    effort: Effort = "model_default"
    supported_efforts: tuple[Effort, ...] = ("model_default",)
    tested_effort: Effort | None = None
    time_budget_seconds: int = 120
    capability_registry_version: str = REGISTRY_VERSION
    disabled_by_profile: bool = False
    provider: str = "ChatGPT (Sign in with ChatGPT)"
    paused_reason: str | None = None
    paused_at: float | None = None
    allowance_used: int = 0
    allowance_limit: int | None = None
    can_manage: bool = False
    queued: int | None = None
    running: int | None = None
    connection_mode: Literal["local", "mac_console"] = "local"
    connection_console_url: str | None = None
    asynchronous_tests: bool = False


class SelectPersonalModel(Contract):
    model: str = Field(min_length=1, max_length=200)


class AvailableModel(Contract):
    slug: str
    display_name: str
    supported_efforts: tuple[Effort, ...]


class SelectPersonalEffort(SelectPersonalModel):
    effort: Effort
    expected_generation: str = Field(min_length=1, max_length=100)


class ConnectResponse(Contract):
    authorize_url: str


def public_status(status: PersonalStatus) -> ConnectionStatus:
    return ConnectionStatus(
        enabled=True,
        connected=status.connected,
        ready=status.ready,
        model=status.model,
        generation=status.generation,
        effort=status.effort,
        supported_efforts=status.supported_efforts,
        tested_effort=status.tested_effort,
        time_budget_seconds=status.time_budget_seconds,
        capability_registry_version=status.capability_registry_version,
        paused_reason=status.paused_reason,
        paused_at=status.paused_at,
    )


def auth_failure(exc: PersonalAuthError) -> HTTPException:
    logging.getLogger("harbor.personal").warning(
        "personal_connection.unavailable", extra={"reason": exc.code.value}
    )
    return HTTPException(
        503,
        (f"Organisation AI unavailable ({exc.code.value}). Evidence search remains available."),
    )


def create_personal_router(
    database: Database,
    settings: Settings,
    connection: ModelConnection,
) -> APIRouter:
    router = APIRouter(prefix="/api/personal-ai")
    started: list[tuple[str, str]] = []  # the latest Connect: (OAuth state, administrator)
    attempts = OAuthInitiators(settings.data_dir)

    async def signed_member(request: Request) -> tuple[Identity, Member]:
        # A dependency, so FastAPI runs it once per request. The AI gates compare the signed
        # identity (in pre-production, the Supabase subject); every stored actor id is the
        # Member's staff id.
        require_ai_transport(request, settings)
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return signed, await require_member(session, signed)

    async def admin(caller: Annotated[tuple[Identity, Member], Depends(signed_member)]) -> Member:
        signed, user = caller
        require_ai_admin(settings, signed)
        return user

    async def member(
        caller: Annotated[tuple[Identity, Member], Depends(signed_member)],
    ) -> Identity:
        signed, _ = caller
        require_ai_member(settings, signed)
        return signed

    async def stop(action: str, actor: str, event: EventDraft | None = None) -> None:
        await stop_questions(database, STOP_REASONS[action], actor, code=action, event=event)

    def initiator(state: str) -> str | None:
        if started and state and secrets.compare_digest(started[0][0].encode(), state.encode()):
            return started.pop()[1]
        return None

    async def view_for(view: ConnectionStatus, *, manage: bool) -> ConnectionStatus:
        used, limit = await model_calls_today(settings, database.sessions)
        view = view.model_copy(
            update={
                "provider": connection.provider_label,
                "can_manage": manage,
                "allowance_used": used,
                "allowance_limit": limit,
                "connection_mode": "mac_console"
                if settings.deployment_profile == "preproduction"
                else "local",
                "connection_console_url": settings.preproduction_console_origin
                if settings.preproduction_enabled
                else None,
                "asynchronous_tests": settings.preproduction_enabled,
            }
        )
        if not manage:
            return view.model_copy(update={"generation": ""})
        queued, running = await question_counts(database)
        return view.model_copy(update={"queued": queued, "running": running})

    @router.get("/status")
    async def status(signed: Annotated[Identity, Depends(member)]) -> ConnectionStatus:
        manage = signed.id in settings.ai_administrators
        if not settings.personal_ai_enabled:
            return ConnectionStatus(
                enabled=False,
                disabled_by_profile=not assistant_for(settings).has_mode("personal"),
                can_manage=manage,
                connection_mode="mac_console"
                if settings.deployment_profile == "preproduction"
                else "local",
                connection_console_url=settings.preproduction_console_origin
                if settings.preproduction_enabled
                else None,
                asynchronous_tests=settings.preproduction_enabled,
            )
        try:
            view = public_status(await connection.status())
        except PersonalAuthError as exc:
            view = ConnectionStatus(enabled=True, error=exc.code.value)
        return await view_for(view, manage=manage)

    @router.post("/connect")
    async def connect(
        request: Request,
        _: Annotated[Member, Depends(admin)],
        caller: Annotated[tuple[Identity, Member], Depends(signed_member)],
    ) -> ConnectResponse:
        signed, user = caller
        if settings.deployment_profile == "preproduction":
            raise HTTPException(404, "Not found")
        require_personal_enabled(settings)
        try:
            url = await connection.begin(str(request.url_for("personal_callback")))
        except PersonalAuthError as exc:
            raise auth_failure(exc) from None
        state = parse_qs(urlsplit(url).query).get("state", [""])[0]
        if settings.preproduction_enabled:
            if not state:
                raise HTTPException(503, "Connection could not be started")
            attempts.bind(state, user.id, signed.id)
        else:
            started[:] = [(state, user.id)] if state else []
        await record(database, user.id, "connect.started")
        return ConnectResponse(authorize_url=url)

    @router.get("/callback", name="personal_callback")
    async def callback(request: Request) -> HTMLResponse:
        if settings.deployment_profile == "preproduction":
            raise HTTPException(404, "Not found")
        require_loopback(request, callback=True)
        require_personal_enabled(settings)
        parameters = callback_parameters(request)
        code, state, client_id, error = (
            parameters.code,
            parameters.state,
            parameters.client_id,
            parameters.error,
        )
        message = "Connection was not completed. Return to Ontograph and start Connect again."
        actor: str | None
        signed: str | None = None
        if settings.preproduction_enabled:
            bound = attempts.consume(state)
            if bound is None:
                raise HTTPException(400, "Authorization attempt expired or already completed")
            actor = bound.actor
            signed = bound.actor if bound.signed is None else bound.signed
            require_ai_admin(settings, Identity(id=signed))
        else:
            actor = initiator(state)
        if error is None and code and state:
            try:
                if settings.preproduction_enabled:
                    await complete_authorized(connection, settings, signed or "", parameters)
                else:
                    await connection.complete(code, state, client_id)
            except PersonalAuthError as exc:
                auth_failure(exc)
                if actor is not None:
                    await record(
                        database,
                        actor,
                        "connect.failed",
                        outcome="failure",
                        detail=EventDetail(reason=exc.code.value),
                    )
            else:
                # complete() verified the state; the initiator is unknown only after a restart.
                await stop(
                    "reconnect", actor or "ai-administrator", EventDraft("connect.completed")
                )
                message = (
                    "Connected. Return to Ontograph, check the status, "
                    "then select a model and test it."
                )
        elif error is not None and actor is not None:
            await record(
                database,
                actor,
                "connect.failed",
                outcome="failure",
                detail=EventDetail(reason="authorization_declined"),
            )
        return HTMLResponse(
            "<!doctype html><html lang='en'><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Ontograph Organisation AI</title><h1>Ontograph Organisation AI</h1>"
            f"<p>{message}</p></html>",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
            },
        )

    @router.get("/models")
    async def models(_: Annotated[Member, Depends(admin)]) -> list[AvailableModel]:
        require_personal_enabled(settings)
        try:
            return [
                AvailableModel(
                    slug=item.slug,
                    display_name=item.display_name,
                    supported_efforts=supported_efforts(item.slug),
                )
                for item in await connection.models()
            ]
        except PersonalAuthError as exc:
            raise auth_failure(exc) from None

    @router.post("/model")
    async def model(
        payload: SelectPersonalModel, user: Annotated[Member, Depends(admin)]
    ) -> ConnectionStatus:
        require_personal_enabled(settings)
        try:
            before = await connection.status()
            if payload.model != before.model:
                await stop("model", user.id)
            result = await connection.select_model(payload.model)
            if result.generation != before.generation:
                changed = EventDetail(model=result.model, previous_model=before.model)
                await stop("model", user.id, EventDraft("model.changed", changed))
            return await view_for(public_status(result), manage=True)
        except PersonalAuthError as exc:
            raise auth_failure(exc) from None

    @router.post("/effort")
    async def effort(
        payload: SelectPersonalEffort, user: Annotated[Member, Depends(admin)]
    ) -> ConnectionStatus:
        require_personal_enabled(settings)
        try:
            before = await connection.status()
            current = (before.model, before.generation) == (
                payload.model,
                payload.expected_generation,
            )
            if current and payload.effort != before.effort:
                await stop("effort", user.id)
            result = await connection.select_effort(
                payload.model, payload.effort, payload.expected_generation
            )
            if result.generation != payload.expected_generation:
                changed = EventDetail(
                    model=payload.model, effort=payload.effort, previous_effort=before.effort
                )
                await stop("effort", user.id, EventDraft("effort.changed", changed))
            return await view_for(public_status(result), manage=True)
        except PersonalAuthError as exc:
            raise auth_failure(exc) from None

    @router.post("/test")
    async def test(user: Annotated[Member, Depends(admin)]) -> ConnectionStatus:
        if settings.preproduction_enabled:
            raise HTTPException(409, "Use a background connection test")
        require_personal_enabled(settings)
        try:
            current = await connection.status()
        except PersonalAuthError as exc:
            raise auth_failure(exc) from None
        if not current.connected or not current.model:
            raise HTTPException(409, "Connect and select an available model first")
        model = current.model

        async def failed(reason: str) -> None:
            await record(
                database,
                user.id,
                "test.failed",
                outcome="failure",
                detail=EventDetail(model=model, reason=reason),
            )

        try:
            await reserve_model_call(settings, database.sessions)
        except InferenceUnavailable as exc:
            await failed("allowance_exhausted")
            raise HTTPException(429, str(exc)) from None
        await stop("test", user.id)
        try:
            result = await test_current_connection(database, settings, connection)
        except PersonalAuthError as exc:
            await failed(exc.code.value)
            raise auth_failure(exc) from None
        except InferenceUnavailable as exc:
            await failed("unavailable")
            raise HTTPException(429, str(exc)) from None
        except TimeoutError:
            await failed("time_limit")
            raise HTTPException(
                504, "Connection test time limit reached; no automatic retry"
            ) from None
        usage = result.last_test_usage
        await record(
            database,
            user.id,
            "test.passed",
            detail=EventDetail(model=result.model, tokens=usage.total_tokens if usage else None),
        )
        return await view_for(public_status(result), manage=True)

    @router.get("/plugins")
    async def plugins(_: Annotated[Member, Depends(admin)]) -> dict[str, JsonValue]:
        async with database.sessions.begin() as session:
            await switch_lock(session)
            return await describe_plugins(session, settings)

    @router.post("/plugins/switch")
    async def switch(
        payload: SwitchPlugin, user: Annotated[Member, Depends(admin)]
    ) -> dict[str, JsonValue]:
        async with database.sessions.begin() as session:
            if await switch_plugin(session, settings, payload):
                await stop_questions(session, STOP_REASONS["plugins"], user.id, code="plugins")
                record_switch(session, user.id, payload)
            return await describe_plugins(session, settings)

    @router.post("/disconnect")
    async def disconnect(user: Annotated[Member, Depends(admin)]) -> ConnectionStatus:
        await stop("disconnect", user.id)
        try:
            result = await connection.disconnect()
        except PersonalAuthError as exc:
            raise auth_failure(exc) from None
        await stop("disconnect", user.id, EventDraft("disconnect"))
        view = await view_for(public_status(result), manage=True)
        return view.model_copy(update={"enabled": settings.personal_ai_enabled})

    @router.get("/admin/events")
    async def events(_: Annotated[Member, Depends(admin)]) -> list[AdminEvent]:
        return await recent(database)

    @router.get("/admin/usage")
    async def usage(_: Annotated[Member, Depends(admin)]) -> UsageReport:
        return await usage_report(database)

    if settings.deployment_profile == "preproduction":
        router.routes = [
            route
            for route in router.routes
            if not isinstance(route, APIRoute)
            or route.path
            not in {
                "/api/personal-ai/connect",
                "/api/personal-ai/callback",
                "/api/personal-ai/test",
            }
        ]
    router.include_router(clear_switch_router(database, settings, admin))
    return router
