# The one place in src that builds a Cause (plan D8). A proposal stamps the Team recorded when it
# was proposed; one restored from before that field stamps the root's source, never the reviewer's.
from datetime import UTC, date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.auth import Identity, Member
from harbor.database import now
from harbor.dataset_contracts import DatasetRevision
from harbor.ontograph_seed_source import ONTOGRAPH_SEED
from harbor.ontology_writes import ROOT_SOURCE, Cause, CauseKind
from harbor.schemas import Proposal


async def team_source(session: AsyncSession, staff_id: str) -> str:
    record = await org_store.user_record(session, staff_id)
    if record is None or record.team is None:
        return ROOT_SOURCE
    return record.team.id


def proposal_date(proposal: Proposal) -> date:
    if proposal.proposed_at:
        try:
            proposed = datetime.fromisoformat(proposal.proposed_at)
        except ValueError:
            return now().date()
        if proposed.tzinfo is None:
            proposed = proposed.replace(tzinfo=UTC)
        return proposed.astimezone(UTC).date()
    return now().date()


def proposal_cause(proposal: Proposal, reviewer: str, *, creates_values: bool) -> Cause:
    if not creates_values:
        return kept_cause(reviewer, "proposal", proposal.id)
    return Cause(
        reviewer,
        "proposal",
        proposal.id,
        proposal.proposer_team_id or ROOT_SOURCE,
        proposal.source_date or proposal_date(proposal),
    )


async def revision_cause(session: AsyncSession, revision: DatasetRevision, reviewer: str) -> Cause:
    return Cause(
        reviewer,
        "dataset_revision",
        revision.id,
        await team_source(session, revision.created_by),
        now().date(),
    )


def upload_source(user: Identity) -> str:
    if not isinstance(user, Member) or user.team is None:
        raise RuntimeError("An upload needs an uploader with a Team")
    return user.team.id


def kept_cause(actor: str, kind: CauseKind, cause_id: str) -> Cause:
    return Cause(actor, kind, cause_id)


def setup_cause() -> Cause:
    return Cause("system", "setup", "initialize")


def import_cause(actor: str, batch_id: str) -> Cause:
    return Cause(actor, "import", batch_id, ONTOGRAPH_SEED)


def seed_cause(sha256: str) -> Cause:
    return Cause("operator", "seed", sha256, ONTOGRAPH_SEED)


def rollback_cause(actor: str, batch_id: str) -> Cause:
    return Cause(actor, "import_rollback", batch_id)


def restore_cause(name: str) -> Cause:
    return Cause("system", "restore", name)


__all__ = [
    "ROOT_SOURCE",
    "import_cause",
    "kept_cause",
    "proposal_cause",
    "proposal_date",
    "restore_cause",
    "revision_cause",
    "rollback_cause",
    "seed_cause",
    "setup_cause",
    "team_source",
    "upload_source",
]
