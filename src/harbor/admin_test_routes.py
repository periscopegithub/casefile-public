from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from harbor.admin_test_contracts import AdminTestStatus, StartAdminTest
from harbor.admin_test_queue import AdminTestQueue
from harbor.admin_test_state import finish_test
from harbor.auth import Identity, Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.model_allowance import InferenceUnavailable
from harbor.model_connection import ModelConnection
from harbor.personal_auth_types import PersonalAuthError
from harbor.personal_gate import require_ai_admin, require_ai_transport


def create_admin_test_router(
    database: Database, settings: Settings, connection: ModelConnection
) -> APIRouter:
    router = APIRouter(prefix="/api/personal-ai/tests")
    queue = AdminTestQueue(database, settings, connection)

    async def admin(request: Request, response: Response) -> tuple[Identity, Member]:
        response.headers["Cache-Control"] = "private, no-store"
        require_ai_transport(request, settings)
        signed = await identify(request, settings)
        async with database.sessions() as session:
            actor = await require_member(session, signed)
        require_ai_admin(settings, signed)
        return signed, actor

    @router.post("", status_code=202)
    async def start(
        payload: StartAdminTest, caller: Annotated[tuple[Identity, Member], Depends(admin)]
    ) -> AdminTestStatus:
        signed, actor = caller
        try:
            job = await queue.enqueue(actor, payload, signed=signed)
        except PersonalAuthError as exc:
            raise HTTPException(503, f"Connection test unavailable ({exc.code.value})") from None
        except InferenceUnavailable:
            raise HTTPException(429, "Application model allowance exhausted") from None
        return AdminTestStatus.model_validate(job, from_attributes=True)

    @router.get("/{operation_id}")
    async def status(
        operation_id: str, _: Annotated[tuple[Identity, Member], Depends(admin)]
    ) -> AdminTestStatus:
        async with database.sessions() as session:
            job = await session.get(JobRow, operation_id)
            if job is None or job.kind != "admin_test":
                raise HTTPException(404, "Connection test not found")
            return AdminTestStatus.model_validate(job, from_attributes=True)

    @router.post("/{operation_id}/cancel")
    async def cancel(
        operation_id: str, _: Annotated[tuple[Identity, Member], Depends(admin)]
    ) -> AdminTestStatus:
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, operation_id, with_for_update=True)
            if job is None or job.kind != "admin_test":
                raise HTTPException(404, "Connection test not found")
            if job.status in {"queued", "running"}:
                finish_test(
                    session,
                    job,
                    "Connection test cancelled; start a new test explicitly",
                    status="cancelled",
                )
            return AdminTestStatus.model_validate(job, from_attributes=True)

    return router
