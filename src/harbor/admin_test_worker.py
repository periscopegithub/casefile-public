from dataclasses import dataclass
from typing import Final, Literal

import anyio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from harbor.admin_test_connection import (
    commit_readiness,
    dispatch_test,
    release_readiness,
    test_connection,
)
from harbor.admin_test_contracts import AdminTestPayload, environment_profile
from harbor.admin_test_state import finish_test
from harbor.ai_events import EventDetail, EventDraft
from harbor.assistant.composition import effective_assistant
from harbor.assistant.seams import PERSONAL_CONNECTION
from harbor.auth import Identity, require_member
from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.jobs import unexpected_failure
from harbor.model_allowance import InferenceUnavailable
from harbor.organisation_ai import STOP_REASONS, pause_reason, stop_questions
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import ErrorCode, PersonalAuthError
from harbor.personal_gate import require_ai_admin, require_personal_enabled

MEMBER_LEFT: Final = (
    "Connection test cancelled: the administrator who started it is no longer an active user "
    "with a Team"
)


class MemberLeft(HTTPException):
    """The job's user failed D6 (unknown, inactive or without an active Team).

    An HTTPException so the readiness guards in admin_test_connection roll back on it.
    """

    def __init__(self) -> None:
        super().__init__(403, MEMBER_LEFT)


@dataclass(frozen=True, slots=True)
class TestExecution:
    database: Database
    settings: Settings
    job: JobRow
    pin: AdminTestPayload
    connection: PersonalConnection

    async def authority(self) -> None:
        try:
            async with self.database.sessions() as session:
                await require_member(session, Identity(id=self.job.user_id))
        except HTTPException:
            raise MemberLeft from None
        signed = self.job.user_id if self.pin.signed_id is None else self.pin.signed_id
        require_ai_admin(self.settings, Identity(id=signed))
        require_personal_enabled(self.settings)
        async with self.database.sessions() as session:
            assistant = await effective_assistant(session, self.settings)
        if (assistant.fingerprint, assistant.profile.name, environment_profile(self.settings)) != (
            self.pin.assistant_fingerprint,
            self.pin.assistant_profile,
            self.pin.deployment_profile,
        ) or not assistant.has_mode("personal"):
            raise PersonalAuthError(ErrorCode.SESSION_CHANGED)
        if self.pin.deadline is None or now() >= self.pin.deadline:
            raise TimeoutError

    async def check(self) -> None:
        await self.authority()
        async with self.database.sessions() as session:
            active = await session.get(JobRow, self.job.id)
            if (
                active is None
                or active.status != "running"
                or active.lease_token != self.job.lease_token
                or active.lease_until is None
                or active.lease_until <= now()
            ):
                raise PersonalAuthError(ErrorCode.SESSION_CHANGED)
        status = await self.connection.status()
        if not status.connected or (status.generation, status.model, status.effort) != (
            self.pin.expected_generation,
            self.pin.model,
            self.pin.reasoning.effort,
        ):
            raise PersonalAuthError(ErrorCode.SESSION_CHANGED)

    async def run(self) -> bool:
        await self.check()
        await stop_questions(
            self.database, STOP_REASONS["test"], self.job.user_id, code="test", keep=self.job.id
        )
        usage = await dispatch_test(self.connection, self.pin, self.check)
        await self.check()
        readiness_written = False
        with anyio.CancelScope(shield=True):
            try:
                async with self.database.sessions.begin() as session:
                    active = await session.get(JobRow, self.job.id, with_for_update=True)
                    if (
                        active is None
                        or active.status != "running"
                        or (active.lease_token != self.job.lease_token)
                    ):
                        return False
                    await commit_readiness(
                        self.connection,
                        self.pin,
                        usage,
                        operation_id=self.job.id,
                        guard=self.authority,
                    )
                    readiness_written = True
                    finish_test(
                        session,
                        active,
                        None,
                        status="completed",
                        tokens=usage.total_tokens if usage else None,
                    )
            except SQLAlchemyError:
                if readiness_written:
                    await self.connection.invalidate(
                        self.pin.expected_generation, ErrorCode.STREAM_INTERRUPTED
                    )
                raise
            await release_readiness(self.connection, self.pin, self.job.id, guard=self.authority)
        return True


async def process_admin_test(database: Database, settings: Settings, job: JobRow) -> None:
    error: str | None = None
    status: Literal["failed", "cancelled"] = "failed"
    execution: TestExecution | None = None
    interrupted = False
    completed = False

    async def watch(scope: anyio.CancelScope) -> None:
        nonlocal error, status
        while execution is not None:
            await anyio.sleep(0.5)
            try:
                await execution.check()
            except MemberLeft:
                error, status = MEMBER_LEFT, "cancelled"
                scope.cancel()
                return
            except (HTTPException, PersonalAuthError, TimeoutError):
                error = "Connection test stopped: authorization or configuration changed"
                scope.cancel()
                return

    try:
        pin = AdminTestPayload.model_validate_json(job.payload_json)
        async with database.sessions() as session:
            assistant = await effective_assistant(session, settings)
        connect = assistant.ctx.find(PERSONAL_CONNECTION)
        if connect is None:
            raise PersonalAuthError(ErrorCode.NOT_CONNECTED)
        connection = test_connection(connect(settings))
        execution = TestExecution(database, settings, job, pin, connection)
        await execution.check()
        async with database.sessions.begin() as session:
            active = await session.get(JobRow, job.id, with_for_update=True)
            if (
                active is None
                or active.status != "running"
                or active.lease_token != job.lease_token
            ):
                return
            saved = AdminTestPayload.model_validate_json(active.payload_json)
            if saved.dispatched_at is not None:
                return
            active.payload_json = saved.model_copy(
                update={"dispatched_at": now()}
            ).model_dump_json()
        remaining = (pin.deadline - now()).total_seconds() if pin.deadline else 0
        with anyio.fail_after(max(0, remaining)):
            async with anyio.create_task_group() as group:
                group.start_soon(watch, group.cancel_scope)
                try:
                    completed = await execution.run()
                except MemberLeft:
                    error, status = MEMBER_LEFT, "cancelled"
                except PersonalAuthError as exc:
                    error = f"Connection test unavailable ({exc.code.value}); no automatic retry"
                    if exc.code in {
                        ErrorCode.REAUTH_REQUIRED,
                        ErrorCode.MODEL_UNAVAILABLE,
                        ErrorCode.USAGE_LIMIT_EXCEEDED,
                        ErrorCode.USAGE_UNAVAILABLE,
                        ErrorCode.RATE_LIMITED,
                    }:
                        await execution.check()
                        paused = await connection.invalidate(pin.expected_generation, exc.code)
                        if paused.paused_reason == exc.code.value:
                            await stop_questions(
                                database,
                                pause_reason(exc.code.value),
                                "provider",
                                code=exc.code.value,
                                keep=job.id,
                                event=EventDraft(
                                    "paused", EventDetail(reason=exc.code.value), outcome="failure"
                                ),
                            )
                except (HTTPException, InferenceUnavailable, ValidationError):
                    error = "Connection test stopped: authorization or configuration changed"
                finally:
                    group.cancel_scope.cancel()
        if completed:
            error = None
    except MemberLeft:
        error, status = MEMBER_LEFT, "cancelled"
    except TimeoutError:
        error = "Connection test time limit reached; no automatic retry"
    except (HTTPException, PersonalAuthError, InferenceUnavailable, ValidationError):
        error = "Connection test stopped: authorization or configuration changed"
    except anyio.get_cancelled_exc_class():
        interrupted = True
        error = "Connection test interrupted; start a new test explicitly; no automatic retry"
        raise
    except Exception as exc:
        error = unexpected_failure(job, exc)
    finally:
        if error is not None:
            with anyio.CancelScope(shield=True):
                async with database.sessions.begin() as session:
                    active = await session.get(JobRow, job.id, with_for_update=True)
                    if active is not None and active.lease_token == job.lease_token:
                        finish_test(session, active, error, status=status)
        if interrupted and execution is not None:
            with anyio.move_on_after(5, shield=True):
                await execution.connection.invalidate(
                    execution.pin.expected_generation, ErrorCode.STREAM_INTERRUPTED
                )
