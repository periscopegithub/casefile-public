from typing import Final, Literal, Self

from pydantic import model_validator

from harbor.org_rules import Function
from harbor.schemas import Contract

NOT_NULL: Final = ("display_name", "is_admin", "active")


class TeamView(Contract):
    id: str
    parent_id: str | None
    label: str
    department: str
    market: str
    region: str
    function: Function
    active_members: int
    version: int
    removed: bool
    remove_refusal: str | None


class OrgTeam(TeamView):
    children: list["OrgTeam"]


class OrgChart(Contract):
    root: OrgTeam


class CreateTeam(Contract):
    # A null parent is org_store's refusal, and so is an unknown function, so both stay plain.
    parent_id: str | None
    department: str
    market: str
    region: str
    function: str


class UpdateTeam(Contract):
    # An absent or null field keeps its value.
    expected_version: int
    department: str | None = None
    market: str | None = None
    region: str | None = None
    function: str | None = None
    parent_id: str | None = None


class UserTeam(Contract):
    id: str
    label: str
    removed: bool


class UserView(Contract):
    staff_id: str
    display_name: str
    sign_in_email: str | None
    team: UserTeam | None
    is_admin: bool
    active: bool
    version: int


class CreateUser(Contract):
    staff_id: str
    display_name: str
    sign_in_email: str | None = None
    team_id: str | None = None
    is_admin: bool


class UpdateUser(Contract):
    # An absent field keeps its value; a null Team or e-mail clears it.
    expected_version: int
    display_name: str | None = None
    sign_in_email: str | None = None
    team_id: str | None = None
    is_admin: bool | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def no_null_flags(self) -> Self:
        for name in NOT_NULL:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be null")
        return self


class SourceItem(Contract):
    id: str
    label: str


class AccessItem(SourceItem):
    checked: bool


class AccessSection(Contract):
    title: str
    items: list[AccessItem]


class TeamAccessView(Contract):
    team: TeamView
    own_source: SourceItem
    sections: list[AccessSection]
    access_version: int


class SetAccess(Contract):
    expected_access_version: int
    source_ids: list[str]


class ReplicateRequest(Contract):
    mode: Literal["parent", "children"]


class ReplicatePreview(Contract):
    was: list[SourceItem]
    now: list[SourceItem]
    added: list[SourceItem]
    removed: list[SourceItem]
    access_version: int
