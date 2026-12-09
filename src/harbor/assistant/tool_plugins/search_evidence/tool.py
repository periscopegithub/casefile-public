from harbor.assistant import prompt_text
from harbor.assistant.tool_plugins.shared import tool_plugin

PLUGIN = tool_plugin(
    "search_evidence",
    "Ranked word search over the evidence you can read, returning exact quotes with locators.",
    guidance=((1400, prompt_text.EVIDENCE_SEARCH),),
)
