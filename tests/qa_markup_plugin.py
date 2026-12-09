from harbor.plugins import Config, Plugin, PluginContext


def apply(ctx: PluginContext, config: Config) -> None:
    return None


PLUGIN = Plugin(
    name="qa/markup-description",
    role="observer",
    description='QA markup probe <img src=x onerror="window.__pluginXss=1"><b>bold?</b>',
    apply=apply,
)
