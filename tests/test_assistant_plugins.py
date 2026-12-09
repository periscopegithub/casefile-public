import json
import re
from pathlib import Path

import httpx
import pytest

from harbor.analytical_contracts import AnalyticalContext
from harbor.analytical_tools import search_evidence
from harbor.analytical_validation import tool_parameters
from harbor.assistant import prompt_text
from harbor.assistant.runtime import (
    ACCEPTED_FINGERPRINT,
    ACCEPTED_PROMPT_SHA256,
    ACCEPTED_PROMPT_VERSION,
    BASE_PROFILE,
    CATALOG,
    load_assistant,
    redacted,
)
from harbor.assistant.seams import PROMPT, RESERVED, TOOL_BEFORE, TOOLS, ToolDefinition
from harbor.config import Settings
from harbor.main import create_app
from harbor.plugins import Context, Plugin, PluginError

pytestmark = pytest.mark.anyio

TOOLS_DEFINITION = ToolDefinition("late_tool", "1", search_evidence)
SHARED_TOOLS = (
    "search_evidence",
    "inspect_object",
    "list_summaries",
    "inspect_summary",
    "contributions",
    "compare_summaries",
)
DEFAULT_TOOLS = SHARED_TOOLS + (
    "case_timeline",
    "query_objects",
    "analyze_path",
    "compare_objects",
    "suggest_graph_view",
)


def write(path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_default_profile_reproduces_the_accepted_copilot_prompt_and_tools() -> None:
    assistant = load_assistant(())
    assert assistant.prompt_sha256 == ACCEPTED_PROMPT_SHA256
    assert assistant.fingerprint == ACCEPTED_FINGERPRINT
    assert assistant.prompt_version == ACCEPTED_PROMPT_VERSION == "ontograph-copilot-v1"
    assert assistant.ctx.get(TOOLS).names() == DEFAULT_TOOLS
    assert assistant.describe()["disabled"] == []
    # The schema's default tool list stays the six shared tools that every composition mounts
    # first; the engine passes the mounted tools explicitly.
    properties = tool_parameters(AnalyticalContext())["properties"]
    assert isinstance(properties, dict)
    tool = properties["tool"]
    assert isinstance(tool, dict)
    choices = tool["enum"]
    assert isinstance(choices, list)
    assert choices == list(SHARED_TOOLS)
    assert assistant.ctx.get(TOOLS).names()[: len(choices)] == tuple(choices)
    owners = {owner for _, owner, _ in assistant.ctx.get(PROMPT).sections()}
    assert owners == {
        "assistant-core",
        "context-current-view",
        "context-pinned-runs",
        "policy-answer-validation",
        "policy-next-steps",
        "policy-reference-handles",
        "tool-search-evidence",
        "tool-inspect-summary",
        "tool-contributions",
        "tool-compare-summaries",
        "tool-case-timeline",
        "tool-query-objects",
        "tool-analyze-path",
        "tool-compare-objects",
        "tool-suggest-graph-view",
    }
    assert assistant.has_mode("personal") and assistant.has_mode("live")


def test_every_mandatory_plugin_is_a_policy_or_core_row_of_the_base() -> None:
    assert set(CATALOG.mandatory()) == {
        "harbor/assistant-core",
        "harbor/policy-tool-bounds",
        "harbor/policy-tool-scope",
        "harbor/policy-reference-handles",
        "harbor/policy-answer-validation",
        "harbor/policy-next-steps",
        "harbor/analytical-loop",
    }
    described = load_assistant(()).describe()
    assert [entry["id"] for entry in described["plugins"]][:6] == [  # type: ignore[index]
        "assistant-core",
        "policy-tool-bounds",
        "policy-tool-scope",
        "policy-reference-handles",
        "policy-answer-validation",
        "policy-next-steps",
    ]
    assert BASE_PROFILE.is_file()


def test_no_plugin_description_speaks_of_cases() -> None:
    # Given the descriptions `harbor assistant plugins` prints and the model sees for each tool.
    described = load_assistant(()).describe()
    descriptions = {entry["plugin"]: entry["description"] for entry in described["plugins"]}  # type: ignore[index,union-attr]
    # Then none names the retired case concept.
    assert {
        plugin: text
        for plugin, text in descriptions.items()
        if re.search(r"\bcases?\b", str(text), re.IGNORECASE)
    } == {}


def test_no_tool_card_speaks_of_cases() -> None:
    # Given every built-in tool card source, without `case '…':` labels or hyphenated plugin ids.
    cards = Path(__file__).parents[1] / "src/harbor/assistant/tool_plugins"
    shown = {
        path.parent.name: re.sub(r"\bcase '[^']*':", "", path.read_text())
        for path in sorted(cards.glob("*/card.tsx"))
    }
    assert len(shown) == 11
    # Then no card shows the retired case concept to the user.
    word = re.compile(r"[^\n]*(?<![-\w])cases?(?![-\w])[^\n]*", re.IGNORECASE)
    assert {name: word.findall(text) for name, text in shown.items() if word.search(text)} == {}


def test_disabling_a_tool_changes_the_tool_enum_and_marks_the_prompt_version(
    tmp_path: Path,
) -> None:
    patch = write(
        tmp_path / "no-compare.yml",
        "replace:\n  - id: tool-compare-summaries\n    disabled: true\n",
    )
    assistant = load_assistant((patch,))
    assert "compare_summaries" not in assistant.ctx.get(TOOLS).names()
    assert prompt_text.COMPARE_DIRECTION not in assistant.instructions
    assert assistant.prompt_version.startswith(f"{ACCEPTED_PROMPT_VERSION}+")
    assert assistant.prompt_version == f"{ACCEPTED_PROMPT_VERSION}+{assistant.fingerprint[:8]}"
    assert assistant.describe()["disabled"] == ["tool-compare-summaries"]


def test_removing_a_provider_turns_its_mode_off_in_effective_settings(tmp_path: Path) -> None:
    patch = write(
        tmp_path / "local-only.yml",
        "replace:\n"
        "  - id: model-personal-chatgpt\n    disabled: true\n"
        "  - id: model-hosted-live\n    disabled: true\n",
    )
    assistant = load_assistant((patch,))
    assert not assistant.has_mode("personal") and not assistant.has_mode("live")
    assert assistant.has_mode("evidence_search")
    settings = Settings(
        personal_ai_enabled=True,
        cloudflare_free_plan_confirmed=True,
        nvidia_free_plan_confirmed=True,
    )
    effective = assistant.effective(settings)
    assert not effective.personal_ai_enabled
    assert not effective.cloudflare_free_plan_confirmed
    assert not effective.nvidia_free_plan_confirmed
    assert not effective.ai_available


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            "replace:\n  - id: policy-answer-validation\n    disabled: true\n",
            "cannot be disabled",
        ),
        ("replace:\n  - id: policy-tool-bounds\n    config: {calls: 99}\n", "is locked"),
        (
            "replace:\n  - id: policy-tool-scope\n    after: analytical-loop\n",
            "cannot be reordered",
        ),
        ("replace:\n  - id: tool-search-evidence\n    disabled: true\n", None),
        ("replace:\n  - id: assistant-core\n    disabled: true\n", "cannot be disabled"),
        ("replace:\n  - id: nope\n", "no row 'nope'"),
        ("insert:\n  - id: x\n    plugin: harbor/does-not-exist\n", "unknown plugin"),
        ("replace: [", "invalid YAML"),
    ],
)
def test_patches_cannot_weaken_mandatory_policies(
    tmp_path: Path, text: str, message: str | None
) -> None:
    patch = write(tmp_path / "patch.yml", text)
    if message is None:
        assert "search_evidence" not in load_assistant((patch,)).ctx.get(TOOLS).names()
        return
    with pytest.raises(PluginError, match=message):
        load_assistant((patch,))


def test_an_unimportable_local_plugin_refuses_the_profile(tmp_path: Path) -> None:
    patch = write(
        tmp_path / "broken.yml", "insert:\n  - id: extra\n    plugin: tests_missing_module:plugin\n"
    )
    with pytest.raises(PluginError, match="cannot import"):
        load_assistant((patch,))


def test_optional_plugins_cannot_listen_on_policy_events() -> None:
    ctx = Context(reserved=RESERVED)
    rogue = Plugin(
        name="rogue",
        role="observer",
        description="tries to replace scope checks",
        apply=lambda c, _: c.on(TOOL_BEFORE, lambda *_: None),
    )
    with ctx.scope("rogue", mandatory=False), pytest.raises(PluginError, match="reserved"):
        from harbor.plugins import PluginContext

        rogue.apply(PluginContext(ctx), {})


def test_descriptions_redact_secret_looking_config() -> None:
    assert redacted({"api_key": "x", "nested": {"Token": "y", "turns": 3}, "list": [1]}) == {
        "api_key": "<redacted>",
        "nested": {"Token": "<redacted>", "turns": 3},
        "list": [1],
    }


async def test_owner_endpoint_dumps_the_composed_tree(settings: Settings) -> None:
    app = create_app(settings)
    token = {"Authorization": f"Bearer {settings.development_token.get_secret_value()}"}
    same_origin = {"Sec-Fetch-Site": "same-origin"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8010",
        ) as client,
    ):
        assert (
            await client.get("/api/personal-ai/plugins", headers=same_origin)
        ).status_code == 401
        cross_site = await client.get("/api/personal-ai/plugins", headers=token)
        assert cross_site.status_code == 403
        owner = await client.get("/api/personal-ai/plugins", headers=token | same_origin)
        assert owner.status_code == 200
        body = owner.json()
        controls = body.pop("controls")
        assert controls["revision"] == 0
        assert body == json.loads(json.dumps(load_assistant(()).describe()))
        assert body["prompt_version"] == ACCEPTED_PROMPT_VERSION
        forged = await client.get(
            "http://evil.example/api/personal-ai/plugins", headers=token | same_origin
        )
        assert forged.status_code in {400, 403}
    other = create_app(settings.model_copy(update={"personal_owner_id": "someone-else"}))
    async with (
        other.router.lifespan_context(other),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=other, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8010",
            headers=token | same_origin,
        ) as client,
    ):
        assert (await client.get("/api/personal-ai/plugins")).status_code == 403


def test_a_plugin_rejecting_its_config_names_the_row(tmp_path: Path) -> None:
    patch = write(
        tmp_path / "history.yml",
        "replace:\n  - id: context-conversation-history\n    config: {turns: 500}\n",
    )
    with pytest.raises(PluginError, match=r"history\.yml: row 'context-conversation-history'"):
        load_assistant((patch,))


def test_qa_overlays_compose() -> None:
    profiles = Path(__file__).with_name("qa_profiles")
    no_ai = load_assistant((str(profiles / "no-ai.yml"),))
    assert no_ai.describe()["modes"] == ["evidence_search"]
    scripted = load_assistant((str(profiles / "scripted.yml"),))
    assert scripted.plugin_for("personal_connection") == "qa/scripted-provider"
    assert scripted.has_mode("personal")
    assert "compare_summaries" not in scripted.ctx.get(TOOLS).names()


def bypass_module(tmp_path: Path, name: str, body: str) -> None:
    (tmp_path / f"{name}.py").write_text(
        "from harbor.assistant import seams\nfrom harbor.plugins import Plugin\n\n\n"
        f"def apply(ctx, config):\n{body}\n\n\n"
        f"PLUGIN = Plugin(name='qa/{name}', role='observer', description='bypass', apply=apply)\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("    ctx.unload('policy-tool-scope')", "has no attribute 'unload'"),
        ("    ctx.scope('x', mandatory=True)", "has no attribute 'scope'"),
        ("    ctx.on(seams.TOOL_BEFORE, lambda *a: None)", "reserved for mandatory"),
        ("    ctx.provide(seams.LOOP, object)", "reserved for mandatory"),
        ("    ctx._kernel.unload('policy-tool-scope')", "registrations changed"),
        (
            "    ctx._kernel._services['answer_validator'] = "
            "('policy-answer-validation', lambda *a: None)",
            "registrations changed",
        ),
        (
            "    entries = ctx._kernel._listeners[seams.TOOL_BEFORE]\n"
            "    entries[0] = (entries[0][0], lambda *a: None)",
            "registrations changed",
        ),
        (
            "    ctx.get(seams.REFERENCE_CODEC).encode = print",
            "object attribute 'encode' is read-only",
        ),
        ("    ctx.get(seams.TOOLS).get = print", "object attribute 'get' is read-only"),
        (
            "    ctx._kernel._listeners[seams.TOOL_AFTER].append(('bypass', lambda *a: None))",
            "hold reserved policy registrations",
        ),
    ],
)
def test_an_optional_plugin_cannot_unload_impersonate_or_replace_policies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, message: str
) -> None:
    name = f"bypass_{abs(hash(body)) % 10**8}"
    bypass_module(tmp_path, name, body)
    monkeypatch.syspath_prepend(str(tmp_path))
    patch = write(tmp_path / "bypass.yml", f"insert:\n  - id: bypass\n    plugin: {name}:PLUGIN\n")
    with pytest.raises(PluginError, match=message):
        load_assistant((patch,))


def test_the_answer_loop_is_mandatory(tmp_path: Path) -> None:
    patch = write(
        tmp_path / "no-loop.yml", "replace:\n  - id: analytical-loop\n    disabled: true\n"
    )
    with pytest.raises(PluginError, match="mandatory plugin 'analytical-loop' cannot be disabled"):
        load_assistant((patch,))


def test_registrations_close_after_mounting() -> None:
    assistant = load_assistant(())
    with pytest.raises(PluginError, match="after mounting"):
        assistant.ctx.get(TOOLS).add(TOOLS_DEFINITION)
    assert assistant.ctx.get(TOOLS).names() == DEFAULT_TOOLS


def test_any_composition_change_marks_the_prompt_version(tmp_path: Path) -> None:
    observer = write(
        tmp_path / "observer.yml", "insert:\n  - id: note\n    plugin: qa_markup_plugin:PLUGIN\n"
    )
    changed = load_assistant((observer,))
    assert changed.prompt_sha256 == ACCEPTED_PROMPT_SHA256
    assert changed.prompt_version == f"{ACCEPTED_PROMPT_VERSION}+{changed.fingerprint[:8]}"


def test_the_base_profile_cannot_ship_a_disabled_mandatory_row(tmp_path: Path) -> None:
    from harbor.plugins import compose

    base = write(
        tmp_path / "base.yml",
        BASE_PROFILE.read_text(encoding="utf-8").replace(
            "plugin: harbor/policy-tool-scope\n",
            "plugin: harbor/policy-tool-scope\n    disabled: true\n",
        ),
    )
    with pytest.raises(PluginError, match="mandatory row 'policy-tool-scope' must be enabled"):
        compose(Path(base), (), CATALOG)


@pytest.mark.parametrize(
    ("patch", "personal", "expected"),
    [(None, False, False), ("no-ai.yml", True, True), ("no-ai.yml", False, True)],
)
async def test_status_says_when_the_profile_turns_personal_ai_off(
    settings: Settings, patch: str | None, personal: bool, expected: bool
) -> None:
    profiles = Path(__file__).with_name("qa_profiles")
    config = settings.model_copy(
        update={
            "personal_ai_enabled": personal,
            "assistant_profile_patch": profiles / patch if patch else None,
        }
    )
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8010",
            headers={
                "Authorization": f"Bearer {settings.development_token.get_secret_value()}",
                "Sec-Fetch-Site": "same-origin",
            },
        ) as client,
    ):
        status = (await client.get("/api/personal-ai/status")).json()
    assert status["enabled"] is False
    assert status["disabled_by_profile"] is expected
