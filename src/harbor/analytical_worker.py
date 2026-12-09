import logging
from typing import cast

import anyio
from fastapi import HTTPException
from pydantic import ValidationError

from harbor.ai_events import EventDetail, EventDraft
from harbor.analytical_engine import AnalyticalEngine
from harbor.analytical_state import finish_personal, read_trace
from harbor.assistant.composition import effective_assistant
from harbor.assistant.seams import LOOP, PERSONAL_CONNECTION
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.inference import InferenceUnavailable
from harbor.jobs import unexpected_failure
from harbor.organisation_ai import pause_reason, stop_questions
from harbor.personal_auth_types import ErrorCode, PersonalAuthError, PersonalStatus
from harbor.schemas import Run


async def process_personal(database: Database, settings: Settings, job: JobRow) -> None:
    async with database.sessions() as session:
        trace = await read_trace(session, job)
    engine: AnalyticalEngine | None = None
    result: Run | None = None
    error: str | None = None
    interrupted = False

    async def watch(engine: AnalyticalEngine, scope: anyio.CancelScope) -> None:
        nonlocal error
        while True:
            await anyio.sleep(0.5)
            try:
                await engine.check_connection()
            except (HTTPException, InferenceUnavailable, PersonalAuthError):
                error = error or (
                    "Organisation AI connection or access changed; the turn was stopped"
                )
                scope.cancel()
                return
            except Exception as exc:
                failure = unexpected_failure(job, exc)
                error = error or failure
                scope.cancel()
                return

    try:
        async with database.sessions() as session:
            assistant = await effective_assistant(session, settings)
        settings = assistant.effective(settings)
        loop = assistant.ctx.find(LOOP)
        connect = assistant.ctx.find(PERSONAL_CONNECTION)
        if loop is None or connect is None:
            raise InferenceUnavailable("Organisation AI is not part of this assistant profile")
        engine = cast(
            AnalyticalEngine, loop(database, settings, job, trace, connect(settings), assistant)
        )
        with anyio.fail_after(trace.reasoning.time_budget_seconds if trace.reasoning else 120):
            async with anyio.create_task_group() as group:
                group.start_soon(watch, engine, group.cancel_scope)
                try:
                    answer = await engine.run()
                    result = Run.model_validate_json(job.payload_json).model_copy(
                        update={
                            "status": "completed",
                            "analytical_result": answer,
                            "attempts": job.attempts,
                        }
                    )
                except (
                    PersonalAuthError,
                    InferenceUnavailable,
                    HTTPException,
                    ValidationError,
                ) as exc:
                    error = (
                        f"Organisation AI unavailable ({exc.code.value}); no automatic retry"
                        if isinstance(exc, PersonalAuthError)
                        else str(exc)
                        if isinstance(exc, InferenceUnavailable)
                        else "Response or sources could not be validated; no automatic retry"
                    )
                    if isinstance(exc, HTTPException) and exc.status_code == 503:
                        error = (
                            "Organisation AI worker is offline. "
                            "Ask your operator to start it with --personal-ai."
                        )
                    if isinstance(exc, PersonalAuthError) and exc.code in {
                        ErrorCode.REAUTH_REQUIRED,
                        ErrorCode.MODEL_UNAVAILABLE,
                        ErrorCode.USAGE_LIMIT_EXCEEDED,
                        ErrorCode.USAGE_UNAVAILABLE,
                        ErrorCode.RATE_LIMITED,
                    }:
                        with anyio.CancelScope(shield=True):
                            paused: PersonalStatus | None = None
                            try:
                                paused = await engine.connection.invalidate(
                                    engine.trace.connection_generation, exc.code
                                )
                            except PersonalAuthError:
                                pass
                            except Exception as failure:
                                unexpected_failure(job, failure)
                            if paused is not None and paused.paused_reason == exc.code.value:
                                cause = EventDetail(reason=exc.code.value, triggered_by=job.user_id)
                                try:
                                    await stop_questions(
                                        database,
                                        pause_reason(exc.code.value),
                                        "provider",
                                        code=exc.code.value,
                                        keep=job.id,
                                        event=EventDraft("paused", cause, outcome="failure"),
                                    )
                                except Exception as failure:
                                    unexpected_failure(job, failure)
                except Exception as exc:
                    error = unexpected_failure(job, exc)
                finally:
                    group.cancel_scope.cancel()
    except TimeoutError:
        error = "Analytical time limit reached; no automatic retry"
    except anyio.get_cancelled_exc_class():
        interrupted = True
        error = "Worker interrupted; no automatic retry"
        raise
    except InferenceUnavailable as exc:
        error = str(exc)
    except Exception as exc:
        error = unexpected_failure(job, exc)
    finally:
        if not interrupted:
            if result is None and not error:
                error = "Unexpected assistant error; no automatic retry"
            if error:
                logging.getLogger("harbor.worker").warning(
                    "personal_chat.stopped", extra={"job_id": job.id}
                )
            await finish_personal(
                database,
                settings,
                job,
                trace if engine is None else engine.trace,
                result if error is None else None,
                error,
            )
