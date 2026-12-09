from harbor.assistant.seams import HOSTED_INFERENCE, MODES, PERSONAL_CONNECTION
from harbor.config import Settings
from harbor.inference import Inference
from harbor.personal_auth import PersonalConnection
from harbor.plugins import Config, Plugin, PluginContext


def personal_connection(settings: Settings) -> PersonalConnection:
    return PersonalConnection(settings.data_dir, settings.personal_owner_id)


def apply_evidence_search(ctx: PluginContext, config: Config) -> None:
    ctx.get(MODES).add("evidence_search", "Deterministic evidence search, no AI.")


def apply_hosted(ctx: PluginContext, config: Config) -> None:
    ctx.get(MODES).add("live", "Hosted Live AI through the configured free-plan provider.")
    ctx.provide(HOSTED_INFERENCE, Inference)


def apply_personal(ctx: PluginContext, config: Config) -> None:
    ctx.get(MODES).add(
        "personal", "Organisation AI through the AI administrator's ChatGPT connection."
    )
    ctx.provide(PERSONAL_CONNECTION, personal_connection)


EVIDENCE_SEARCH = Plugin(
    name="harbor/model-evidence-search",
    role="model",
    description="Answers with labeled source excerpts and no model call.",
    apply=apply_evidence_search,
    requires=(MODES.name,),
)
HOSTED_LIVE = Plugin(
    name="harbor/model-hosted-live",
    role="model",
    description="Hosted Cloudflare or NVIDIA free-plan inference; active only when the deployment "
    "confirms a free plan.",
    apply=apply_hosted,
    provides=(HOSTED_INFERENCE.name,),
    requires=(MODES.name,),
)
PERSONAL_CHATGPT = Plugin(
    name="harbor/model-personal-chatgpt",
    role="model",
    description="Organisation AI through the AI administrator’s ChatGPT sign-in, used by every "
    "local identity and available only at the API’s http://127.0.0.1 address on this Mac.",
    apply=apply_personal,
    provides=(PERSONAL_CONNECTION.name,),
    requires=(MODES.name,),
)
