from typing import Final, Literal

from pydantic import Field, JsonValue

from harbor.schemas import Contract

NOT_ONTOGRAPH: Final = "This archive is not an Ontograph backup."

EventKind = Literal[
    "team.created",
    "team.updated",
    "team.removed",
    "user.created",
    "user.updated",
    "access.changed",
    "source.registered",
]


class BackupTeam(Contract):
    id: str
    parent_id: str | None
    department: str
    market: str
    region: str
    function: Literal["read", "read_approve", "global_approver"]
    version: int = Field(ge=1)
    access_version: int = Field(ge=1)
    created_at: str
    removed_at: str | None = None


class BackupUser(Contract):
    staff_id: str
    display_name: str
    sign_in_email: str | None = None
    team_id: str | None = None
    is_admin: bool
    active: bool
    version: int = Field(ge=1)
    created_at: str


class BackupDataSource(Contract):
    id: str
    kind: Literal["team", "seed"]
    label: str
    team_id: str | None = None
    created_at: str | None = Field(default=None, exclude_if=lambda v: v is None)


class BackupGrant(Contract):
    team_id: str
    source_id: str


class BackupAdminEvent(Contract):
    id: int = Field(ge=1)
    recorded_at: str
    actor: str
    kind: EventKind
    target: str
    payload: dict[str, JsonValue]


class OrgArchive(Contract):
    teams: list[BackupTeam]
    users: list[BackupUser]
    data_sources: list[BackupDataSource]
    team_source_access: list[BackupGrant]
    admin_events: list[BackupAdminEvent]


class BackupJob(Contract):
    id: str
    user_id: str
    kind: str
    status: str
    payload_json: str
    created_at: str
    attempts: int
    error: str | None
    deduplication_key: str | None


class Envelope(Contract):
    format: Literal["ontograph-backup"] = "ontograph-backup"
    version: Literal[2] = 2
    payload: str
    sha256: str
