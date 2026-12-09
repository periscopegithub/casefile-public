from typing import Annotated

from pydantic import Field, StrictBool

from harbor.schemas import Contract

PluginId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
ProfileScope = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class PluginChoice(Contract):
    id: PluginId
    enabled: StrictBool


class SwitchPlugin(PluginChoice):
    expected_scope: ProfileScope
    expected_revision: int = Field(ge=0, strict=True)


class ClearOldSwitches(Contract):
    expected_scope: ProfileScope
    expected_revision: int = Field(ge=0, strict=True)


class PluginSwitchState(Contract):
    scope: ProfileScope
    revision: int = Field(default=0, ge=0, strict=True)
    overrides: dict[PluginId, StrictBool] = Field(default_factory=dict, max_length=100)


class PluginControls(Contract):
    scope: ProfileScope
    revision: int = Field(ge=0)
    choices: tuple[PluginChoice, ...]
    queued: int = Field(ge=0)
    running: int = Field(ge=0)
    saved_switches_out_of_scope: bool = False
