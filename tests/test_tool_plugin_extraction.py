from importlib import import_module
from pathlib import Path

import pytest
import yaml

from harbor.assistant.runtime import CATALOG, load_assistant
from harbor.assistant.seams import TOOLS
from harbor.plugins import Plugin

PLUGIN_ROOT = Path(__file__).parents[1] / "src/harbor/assistant/tool_plugins"
TOOL_NAMES = (
    "search_evidence",
    "inspect_object",
    "list_summaries",
    "inspect_summary",
    "contributions",
    "compare_summaries",
    "case_timeline",
    "query_objects",
    "analyze_path",
    "compare_objects",
    "suggest_graph_view",
)
OWN_VERSIONS = {
    "case_timeline": "case-timeline-v1",
    "query_objects": "query-objects-v1",
    "analyze_path": "analyze-path-v1",
    "compare_objects": "compare-objects-v1",
    "suggest_graph_view": "suggest-graph-view-v1",
}


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_tool_package_can_be_loaded_with_its_card_metadata(name: str) -> None:
    # Given a tool supplied by the default profile.
    folder = PLUGIN_ROOT / name
    version = OWN_VERSIONS.get(name, "analytical-tools-v8")
    plugin_id = f"harbor/tool-{name.replace('_', '-')}"

    # When its release-inventoried package is loaded.
    assert (folder / "tool.py").is_file(), f"{name} has no packaged tool module"
    plugin = import_module(f"harbor.assistant.tool_plugins.{name}.tool").PLUGIN
    manifest = yaml.safe_load((folder / "plugin.yml").read_text(encoding="utf-8"))

    # Then the card describes precisely the same tool identity and version.
    assert isinstance(plugin, Plugin)
    assert (plugin.name, plugin.role, plugin.version) == (plugin_id, "tool", version)
    assert manifest == {
        "id": plugin_id,
        "role": "tool",
        "version": version,
        "card": "card.js",
        "supported_tool_versions": [version],
    }
    # P4 replaces B1's empty placeholder with the versioned, injected-runtime ABI.
    # web/scripts tests additionally compile, import and exercise every exact card.
    source = (folder / "card.tsx").read_text(encoding="utf-8")
    compiled = (folder / manifest["card"]).read_text(encoding="utf-8")
    assert f"export const plugin = '{plugin_id}';" in source
    assert f"export const supportedToolVersions: string[] = ['{version}'];" in source
    assert "export function Card(" in source
    assert "ToolCardProps" in source
    assert "export function Card() { return null; }" not in source
    assert compiled.startswith("// Generated from card.tsx by web/scripts/assistant-cards.mjs.")
    assert plugin_id in compiled and version in compiled
    assert " as Card," in compiled
    assert " as plugin," in compiled
    assert " as supportedToolVersions}" in compiled


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_profile_resolves_the_packaged_plugin(name: str) -> None:
    # Given the shipped profile, which mounts every tool without a patch.
    assistant = load_assistant(())
    row = assistant.profile.row(f"tool-{name.replace('_', '-')}")

    # When the catalog resolves that profile row.
    plugin = CATALOG.resolve(row.plugin, row.origin)

    # Then the registered tool comes from its independently importable package.
    assert (PLUGIN_ROOT / name / "tool.py").is_file()
    packaged = import_module(f"harbor.assistant.tool_plugins.{name}.tool").PLUGIN
    assert plugin is packaged
    definition = assistant.ctx.get(TOOLS).get(name)
    assert definition is not None
    assert definition.plugin == packaged.name
