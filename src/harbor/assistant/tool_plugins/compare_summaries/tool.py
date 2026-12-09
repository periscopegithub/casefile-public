from harbor.assistant import prompt_text
from harbor.assistant.tool_plugins.shared import tool_plugin

PLUGIN = tool_plugin(
    "compare_summaries",
    "Deterministic comparison of two pinned runs in their selected order.",
    pinned_scope=True,
    guidance=((500, prompt_text.COMPARE_DIRECTION),),
)
