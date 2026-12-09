from harbor.assistant.composition import effective_assistant
from harbor.config import Settings
from harbor.database import Database
from harbor.model_connection import ModelConnection
from harbor.personal_auth_types import ErrorCode, PersonalAuthError, PersonalStatus


async def test_current_connection(
    database: Database, settings: Settings, connection: ModelConnection
) -> PersonalStatus:
    async with database.sessions() as session:
        pinned = await effective_assistant(session, settings)

    async def unchanged() -> None:
        async with database.sessions() as session:
            current = await effective_assistant(session, settings)
        if current.fingerprint != pinned.fingerprint or not current.has_mode("personal"):
            raise PersonalAuthError(ErrorCode.SESSION_CHANGED)

    await unchanged()
    result = await connection.test(guard=unchanged)
    await unchanged()
    return result
