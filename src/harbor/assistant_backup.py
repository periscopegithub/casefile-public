from collections.abc import Sequence
from typing import TYPE_CHECKING

from harbor.chat_contracts import BackupChatTurn
from harbor.import_backup import MaintenanceError
from harbor.schemas import AssistantOrigin, Workspace

if TYPE_CHECKING:
    from harbor.maintenance import Backup

FORMAT = 26


def needs_format(turns: Sequence[BackupChatTurn], workspaces: Sequence[Workspace]) -> bool:
    return any(t.source_turn_id is not None or t.source_relation is not None for t in turns) or any(
        isinstance(p.origin, AssistantOrigin) for w in workspaces for p in w.proposals
    )


def require_format(backup: "Backup") -> None:
    if backup.version < FORMAT and needs_format(backup.chat_turns, backup.workspaces):
        raise MaintenanceError(
            "Assistant turn sources and assistant proposal origins need backup format 26"
        )


def validate(backup: "Backup") -> None:
    turns = {t.id: t for t in backup.chat_turns}
    for turn in backup.chat_turns:
        if turn.source_turn_id is None and turn.source_relation is None:
            continue
        if turn.source_turn_id is None or turn.source_relation is None:
            raise MaintenanceError("A chat turn's source needs both a turn and a relation")
        source = turns.get(turn.source_turn_id)
        if source is None:
            raise MaintenanceError("A chat turn's source is not in the backup")
        if source.conversation_id != turn.conversation_id:
            raise MaintenanceError("A chat turn's source is in another conversation")
        if source.sequence >= turn.sequence:
            raise MaintenanceError("A chat turn's source must be an earlier turn")
    jobs = {j.id: j for j in backup.jobs}
    owners = {c.id: c.user_id for c in backup.conversations}
    for workspace in backup.workspaces:
        for proposal in workspace.proposals:
            origin = proposal.origin
            if not isinstance(origin, AssistantOrigin):
                continue
            turn = turns.get(origin.turn_id)
            if turn is None:
                raise MaintenanceError("An assistant draft names a turn not in the backup")
            if turn.conversation_id != origin.conversation_id:
                raise MaintenanceError("An assistant draft names a turn in another conversation")
            job = jobs.get(turn.id)
            if job is None or (job.kind, job.status) != ("chat", "completed"):
                raise MaintenanceError("An assistant draft names a turn without a completed answer")
            owner = owners.get(origin.conversation_id)
            if job.user_id != proposal.proposed_by or owner != proposal.proposed_by:
                raise MaintenanceError("An assistant draft names another member's turn")
