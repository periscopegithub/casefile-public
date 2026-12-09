from typing import Literal

from harbor.org_rules import Function
from harbor.schemas import Contract


class PublicConfig(Contract):
    auth_mode: Literal["supabase", "development"]
    supabase_url: str
    supabase_publishable_key: str
    ai_available: bool
    deployment_profile: Literal["local", "preproduction", "preproduction_console"] = "local"
    connection_console_url: str | None = None
    release_id: str | None = None
    qa: bool = False


class SessionUser(Contract):
    staff_id: str
    display_name: str
    is_admin: bool


class SessionTeam(Contract):
    id: str
    label: str
    function: Function


class SessionInfo(Contract):
    user: SessionUser
    team: SessionTeam | None
    ai_admin: bool


class JobInfo(Contract):
    id: str
    status: str
    kind: str
    error: str | None = None


QueueTab = Literal["awaiting", "mine", "all"]
QueueKind = Literal["proposal", "type_change"]


class QueueProposer(Contract):
    staff_id: str
    team_label: str


class QueueItem(Contract):
    kind: QueueKind
    id: str
    title: str
    proposer: QueueProposer
    created_at: str
    can_approve: bool
    reason: str | None


class ReviewQueue(Contract):
    tab: QueueTab
    items: list[QueueItem]
    next_offset: int | None


class ApprovalEligibility(Contract):
    can_approve: bool
    reason: str | None
