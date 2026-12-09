from typing import assert_never

from sqlalchemy import text

from harbor.config import Settings
from harbor.database import SessionFactory


class InferenceUnavailable(RuntimeError):
    pass


async def reserve_model_call(settings: Settings, sessions: SessionFactory) -> None:
    limit: int | None
    match settings.daily_model_calls:
        case "unlimited":
            limit = None
        case int() as bounded_limit:
            limit = bounded_limit
        case unreachable:
            assert_never(unreachable)
    async with sessions.begin() as session:
        row = await session.execute(
            text(
                "INSERT INTO model_usage(day,calls) "
                "SELECT to_char(timezone('UTC', now()),'YYYY-MM-DD'),1 "
                "WHERE CAST(:limit AS integer) IS NULL OR :limit > 0 "
                "ON CONFLICT(day) DO UPDATE SET calls=model_usage.calls+1 "
                "WHERE CAST(:limit AS integer) IS NULL OR model_usage.calls < :limit "
                "RETURNING calls"
            ),
            {"limit": limit},
        )
        if row.scalar_one_or_none() is None:
            raise InferenceUnavailable(
                "Daily application model allowance exhausted; evidence search remains available"
            )


async def model_calls_today(settings: Settings, sessions: SessionFactory) -> tuple[int, int | None]:
    async with sessions() as session:
        used = await session.scalar(
            text(
                "SELECT calls FROM model_usage "
                "WHERE day = to_char(timezone('UTC', now()),'YYYY-MM-DD')"
            )
        )
    limit = None if settings.daily_model_calls == "unlimited" else settings.daily_model_calls
    return int(used or 0), limit
