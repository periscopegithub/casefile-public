from harbor.assistant import prompt_text
from harbor.assistant.tool_plugins.shared import tool_plugin

PLUGIN = tool_plugin(
    "contributions",
    "Source rows that contributed to one group of a published run.",
    pinned_scope=True,
    guidance=(
        (400, prompt_text.CONTRIBUTIONS_GROUP),
        (600, prompt_text.CONTRIBUTIONS_BEFORE_EXPLAINING),
    ),
)
