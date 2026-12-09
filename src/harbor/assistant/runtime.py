import json
import re
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from pydantic import JsonValue

from harbor.analytical_contracts import ModelAnswer
from harbor.assistant.seams import CONTEXT, LOOP, MODES, PROMPT, RESERVED, TOOLS
from harbor.config import Settings
from harbor.plugins import Catalog, Context, Mounted, PluginError, Profile, compose, mount

PROFILES: Final = Path(__file__).with_name("profiles")
BASE_PROFILE: Final = PROFILES / "default.yml"
PROFILE_NAME: Final = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
ACCEPTED_PROMPT_SHA256: Final = "5b79fb22366649824e090600bd45a8d070f820d1139cbf4344a6188691aeaaae"
ACCEPTED_PROMPT_VERSION: Final = "ontograph-copilot-v1"
ACCEPTED_FINGERPRINT: Final = "9658175a5114de12976c6a0f8b7a62f24b1fd8f90edd3c020ede2ce0c3a1326c"
SECRET_WORDS: Final = ("key", "token", "secret", "password", "credential")
CATALOG: Final = Catalog(
    {
        "harbor/assistant-core": "harbor.assistant.core:PLUGIN",
        "harbor/policy-tool-bounds": "harbor.assistant.policies:TOOL_BOUNDS",
        "harbor/policy-tool-scope": "harbor.assistant.policies:TOOL_SCOPE",
        "harbor/policy-reference-handles": "harbor.assistant.policies:REFERENCE_HANDLES",
        "harbor/policy-answer-validation": "harbor.assistant.policies:ANSWER_VALIDATION",
        "harbor/policy-next-steps": "harbor.assistant.next_steps:PLUGIN",
        "harbor/model-evidence-search": "harbor.assistant.models:EVIDENCE_SEARCH",
        "harbor/model-hosted-live": "harbor.assistant.models:HOSTED_LIVE",
        "harbor/model-personal-chatgpt": "harbor.assistant.models:PERSONAL_CHATGPT",
        "harbor/tool-search-evidence": (
            "harbor.assistant.tool_plugins.search_evidence.tool:PLUGIN"
        ),
        "harbor/tool-inspect-object": ("harbor.assistant.tool_plugins.inspect_object.tool:PLUGIN"),
        "harbor/tool-list-summaries": ("harbor.assistant.tool_plugins.list_summaries.tool:PLUGIN"),
        "harbor/tool-inspect-summary": (
            "harbor.assistant.tool_plugins.inspect_summary.tool:PLUGIN"
        ),
        "harbor/tool-contributions": ("harbor.assistant.tool_plugins.contributions.tool:PLUGIN"),
        "harbor/tool-compare-summaries": (
            "harbor.assistant.tool_plugins.compare_summaries.tool:PLUGIN"
        ),
        "harbor/context-pinned-runs": "harbor.assistant.context:PINNED_RUNS",
        "harbor/context-conversation-history": "harbor.assistant.context:CONVERSATION_HISTORY",
        "harbor/context-current-view": "harbor.assistant.context:CURRENT_VIEW",
        "harbor/analytical-loop": "harbor.assistant.loop:PLUGIN",
    }
)


def redacted(config: Any) -> JsonValue:
    if isinstance(config, dict):
        return {
            str(key): "<redacted>"
            if any(word in str(key).lower() for word in SECRET_WORDS)
            else redacted(value)
            for key, value in config.items()
        }
    if isinstance(config, list | tuple):
        return [redacted(item) for item in config]
    return config if isinstance(config, str | int | float | bool) or config is None else str(config)


@dataclass(frozen=True, slots=True)
class Assistant:
    ctx: Context
    profile: Profile
    mounted: tuple[Mounted, ...]

    @property
    def instructions(self) -> str:
        return self.ctx.get(PROMPT).render()

    @property
    def prompt_sha256(self) -> str:
        return sha256(self.instructions.encode()).hexdigest()

    @property
    def fingerprint(self) -> str:
        tools = self.ctx.get(TOOLS)
        composition = {
            "instructions_sha256": self.prompt_sha256,
            "tools": [
                [name, definition.version, definition.pinned_scope, definition.plugin]
                for name in tools.names()
                if (definition := tools.get(name)) is not None
            ],
            "plugins": [
                [entry.row.id, entry.plugin.name, entry.plugin.version, dict(entry.row.config)]
                for entry in self.mounted
            ],
        }
        return sha256(json.dumps(composition, sort_keys=True, default=str).encode()).hexdigest()

    @property
    def prompt_version(self) -> str:
        digest = self.fingerprint
        if digest == ACCEPTED_FINGERPRINT and self.prompt_sha256 == ACCEPTED_PROMPT_SHA256:
            return ACCEPTED_PROMPT_VERSION
        return f"{ACCEPTED_PROMPT_VERSION}+{digest[:8]}"

    @property
    def system_prompt_sha256(self) -> str:
        return sha256(self.system_prompt().encode()).hexdigest()

    def system_prompt(self) -> str:
        return self.instructions + json.dumps(ModelAnswer.model_json_schema())

    def plugin_for(self, service: str) -> str | None:
        owner = self.ctx.provider(service)
        return next((m.plugin.name for m in self.mounted if m.row.id == owner), None)

    def has_mode(self, mode: str) -> bool:
        available = self.ctx.get(MODES).has(mode)
        return available and (mode != "personal" or self.ctx.find(LOOP) is not None)

    def effective(self, settings: Settings) -> Settings:
        update: dict[str, Any] = {}
        if not self.has_mode("personal"):
            update["personal_ai_enabled"] = False
        if not self.has_mode("live"):
            update |= {"cloudflare_free_plan_confirmed": False, "nvidia_free_plan_confirmed": False}
        return settings.model_copy(update=update) if update else settings

    def describe(self) -> dict[str, JsonValue]:
        return {
            "profile": self.profile.name,
            "description": self.profile.description,
            "sources": list(self.profile.sources),
            "prompt_version": self.prompt_version,
            "prompt_sha256": self.prompt_sha256,
            "fingerprint": self.fingerprint,
            "system_prompt_sha256": self.system_prompt_sha256,
            "modes": [mode for mode in self.ctx.get(MODES).names() if self.has_mode(mode)],
            "tools": list(self.ctx.get(TOOLS).names()),
            "context": list(self.ctx.get(CONTEXT).keys()),
            "plugins": [
                {
                    "id": entry.row.id,
                    "plugin": entry.plugin.name,
                    "role": entry.plugin.role,
                    "mandatory": entry.plugin.mandatory,
                    "version": entry.plugin.version,
                    "description": entry.plugin.description,
                    "services": list(entry.services),
                    "events": list(entry.events),
                    "requires": list(entry.plugin.requires),
                    "config": redacted(dict(entry.row.config)),
                    "origin": entry.row.origin,
                }
                for entry in self.mounted
            ],
            "disabled": [row.id for row in self.profile.rows if row.disabled],
        }


def base_profile(name: str) -> Path:
    path = PROFILES / f"{name}.yml"
    if not PROFILE_NAME.fullmatch(name) or not path.is_file():
        raise PluginError(f"unknown built-in assistant profile '{name[:40]}'")
    return path


@cache
def load_assistant(layers: tuple[str, ...], base: str = "default") -> Assistant:
    profile = compose(base_profile(base), tuple(Path(layer) for layer in layers), CATALOG)
    ctx = Context(reserved=RESERVED)
    return Assistant(ctx, profile, mount(ctx, profile, CATALOG))


def profile_layers(settings: Settings) -> tuple[str, ...]:
    return tuple(
        str(Path(path).resolve())
        for path in (settings.assistant_profile_patch, settings.assistant_profile_overlay)
        if path is not None
    )


def assistant_for(settings: Settings) -> Assistant:
    return load_assistant(profile_layers(settings), settings.assistant_profile)
