from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.auth import Identity, Member, require_member
from harbor.schemas import Workspace
from harbor.store import load_workspace


async def action_access(session: AsyncSession, user: Identity) -> tuple[Workspace, Member]:
    """The locked workspace and the Member as read after the lock; later checks use that Member.

    The org share lock comes before the users lock, so the tree and the Team stay as read until
    the decision commits (contract D-13).
    """
    await require_member(session, user)
    workspace = await load_workspace(session, locked=True, ontology=False)
    session.expire_all()
    await org_store.share_lock(session)
    return workspace, await require_member(session, user, lock=True)
