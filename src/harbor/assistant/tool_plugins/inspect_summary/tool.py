from harbor.assistant import prompt_text
from harbor.assistant.tool_plugins.shared import tool_plugin

PLUGIN = tool_plugin(
    "inspect_summary",
    "Calculated groups of one published run, with calculation basis and quality context.",
    pinned_scope=True,
    guidance=((1000, prompt_text.SUMMARY_CONTEXT_FACTS),),
)
