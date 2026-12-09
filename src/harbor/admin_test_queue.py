from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from harbor.admin_test_connection import clear_readiness, test_connection
from harbor.admin_test_contracts import AdminTestPayload, StartAdminTest, environment_profile
from harbor.assistant.composition import effective_assistant, switch_lock
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.model_allowance import reserve_model_call
from harbor.model_connection import ModelConnection
from harbor.organisation_ai import STOP_REASONS, stop_questions
from harbor.personal_gate import require_ai_admin, require_personal_enabled
from harbor.personal_reasoning import ReasoningConfiguration, supported_efforts


@dataclass(frozen=True, slots=True)
class AdminTestQueue:
    database: Database
    settings: Settings
    connection: ModelConnection

    async def enqueue(
        self, actor: Identity, request: StartAdminTest, *, signed: Identity | None = None
    ) -> JobRow:
        # The AI gates compare the signed identity (pre-production: the Supabase subject); the
        # job stores the actor's id.
        gate = actor if signed is None else signed
        require_ai_admin(self.settings, gate)
        require_personal_enabled(self.settings)
        key = sha256((actor.id + "\0" + request.idempotency_key).encode()).hexdigest()
        async with self.database.sessions.begin() as session:
            await switch_lock(session)
            await session.execute(
                text(
                    "SELECT pg_advisory_xact_lock(hashtext(current_schema()), "
                    "hashtext('admin-tests'))"
                )
            )
            existing = await session.scalar(
                select(JobRow).where(
                    JobRow.kind == "admin_test",
                    JobRow.deduplication_key == key,
                )
            )
            if existing is not None:
                pin = AdminTestPayload.model_validate_json(existing.payload_json)
                if pin.expected_generation != request.expected_generation:
                    raise HTTPException(409, "Idempotency key already belongs to another request")
                return existing
            status = await self.connection.status()
            if status.generation != request.expected_generation:
                raise HTTPException(409, "Connection changed; refresh before testing")
            if not status.connected or not status.model:
                raise HTTPException(409, "Connect and select an available model first")
            if status.effort not in supported_efforts(status.model):
                raise HTTPException(409, "Select a supported thinking effort first")
            active = await session.scalar(
                select(JobRow.id)
                .where(
                    JobRow.kind == "admin_test",
                    JobRow.status.in_(["queued", "running"]),
                )
                .limit(1)
            )
            if active is not None:
                raise HTTPException(409, "A connection test is already active")
            recent = await session.scalar(
                select(func.count())
                .select_from(JobRow)
                .where(
                    JobRow.kind == "admin_test",
                    JobRow.user_id == actor.id,
                    JobRow.created_at >= now() - timedelta(minutes=1),
                )
            )
            if recent is not None and recent >= 3:
                raise HTTPException(429, "Too many connection tests; try again later")
            assistant = await effective_assistant(session, self.settings)
            pin = AdminTestPayload(
                expected_generation=status.generation,
                model=status.model,
                reasoning=ReasoningConfiguration.for_effort(status.effort),
                assistant_fingerprint=assistant.fingerprint,
                assistant_profile=assistant.profile.name,
                deployment_profile=environment_profile(self.settings),
                usage_reserved=True,
                signed_id=None if gate.id == actor.id else gate.id,
            )
            connection = test_connection(self.connection)
            await reserve_model_call(
                self.settings,
                async_sessionmaker(
                    bind=await session.connection(),
                    join_transaction_mode="create_savepoint",
                ),
            )
            await clear_readiness(connection, pin)
            await stop_questions(session, STOP_REASONS["test"], actor.id, code="test")
            require_ai_admin(self.settings, gate)
            job = JobRow(
                id=str(uuid4()),
                user_id=actor.id,
                kind="admin_test",
                status="queued",
                payload_json=pin.model_dump_json(),
                deduplication_key=key,
            )
            session.add(job)
            await session.flush()
            return job
