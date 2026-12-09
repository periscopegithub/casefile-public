from typing import Final

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.analytical_contracts import EvidenceReference
from harbor.auth import Identity
from harbor.chat_records import owned_turn, run_contract, turn_allowed
from harbor.chat_rows import ConversationRow
from harbor.requests import ProposalRequest
from harbor.schemas import AssistantOrigin, Run
from harbor.source_turns import cited_reference_ids, turn_lineage

NOT_FOUND: Final = "Conversation turn not found"


def cited_evidence_ids(run: Run) -> set[str]:
    """The evidence an answer shows as cited, not all it retrieved."""
    cited: set[str] = set()
    if run.result is not None:
        cited |= {c.evidence_id for f in run.result.findings for c in f.citations}
    answer = run.analytical_result
    if answer is not None:
        named = cited_reference_ids(answer)
        cited |= {
            r.evidence_id
            for r in answer.references
            if isinstance(r, EvidenceReference) and r.id in named
        }
    return cited


async def validate_assistant_origin(
    session: AsyncSession, user: Identity, request: ProposalRequest
) -> AssistantOrigin:
    """The proposer's own visible, completed turn; anyone else's reads as a missing one."""
    asked = request.origin
    if asked is None:
        raise HTTPException(404, NOT_FOUND)
    conversation = await session.get(ConversationRow, asked.conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(404, NOT_FOUND)
    found = await owned_turn(session, conversation, asked.turn_id)
    if found is None:
        raise HTTPException(404, NOT_FOUND)
    turn, job = found
    run = run_contract(job)
    visibility = await source_policy.visibility_for(session, user)
    if not await turn_allowed(session, await turn_lineage(session, visibility), turn, run):
        raise HTTPException(404, NOT_FOUND)
    if run.status != "completed":
        raise HTTPException(409, "Only a completed answer can start a draft")
    if not set(request.evidence_ids) <= cited_evidence_ids(run):
        raise HTTPException(422, "The draft's sources must come from the assistant answer")
    return AssistantOrigin(kind="assistant", conversation_id=conversation.id, turn_id=turn.id)
