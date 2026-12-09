from typing import Final, Literal

Kind = Literal["filtered", "exempt-write", "exempt-meta", "exempt-admin", "exempt-stream"]
C = "/api"

# Every route under /api: "filtered" responses are projected per viewer, the rest carry no
# evidence-derived data. The canary crawl calls every filtered route.
ROUTES: Final[dict[tuple[str, str], tuple[Kind, str]]] = {
    ("GET", f"{C}/workspace"): ("filtered", "evidence, entities, events, proposals, runs, audit"),
    ("GET", f"{C}/changes"): ("filtered", "change sets naming records, proposals and jobs"),
    ("GET", f"{C}/triggers"): ("filtered", "trigger definitions naming linked objects"),
    ("GET", f"{C}/triggers/{{trigger_id}}/versions"): ("filtered", "trigger definitions"),
    ("POST", f"{C}/triggers/{{trigger_id}}/versions"): ("exempt-write", "saves a definition"),
    ("POST", f"{C}/triggers/{{trigger_id}}/activation"): ("exempt-write", "activates a version"),
    ("GET", f"{C}/triggers/{{trigger_id}}/firings"): ("filtered", "firings naming objects"),
    ("GET", f"{C}/triggers/{{trigger_id}}/versions/{{version}}/approval"): (
        "exempt-meta",
        "approval eligibility",
    ),
    ("GET", f"{C}/changes/stream"): (
        "exempt-stream",
        "the feed, live; its own leak test in test_change_stream",
    ),
    ("GET", f"{C}/search"): ("filtered", "evidence content"),
    ("GET", f"{C}/brief"): ("filtered", "findings and the source index"),
    ("GET", f"{C}/evidence/{{evidence_id}}/download"): ("filtered", "original file bytes"),
    ("GET", f"{C}/ontology"): ("filtered", "objects, assertions and links"),
    ("GET", f"{C}/objects"): ("filtered", "object records and totals"),
    ("GET", f"{C}/objects/{{object_id}}"): ("filtered", "object, assertions and links"),
    ("GET", f"{C}/objects/{{object_id}}/history"): ("filtered", "record versions with quotes"),
    ("GET", f"{C}/objects/{{object_id}}/assertions/{{assertion_id}}/lineage"): (
        "filtered",
        "assertion, upload and transformation lineage",
    ),
    ("POST", f"{C}/objects/compare"): ("filtered", "two objects' values, sources and links"),
    ("POST", f"{C}/objects/validate"): ("filtered", "existence and quote checks"),
    ("POST", f"{C}/links/validate"): ("filtered", "existence and quote checks"),
    ("POST", f"{C}/object-sets/query"): ("filtered", "object records, totals and counts"),
    ("POST", f"{C}/object-sets/saved/{{set_id}}/query"): ("filtered", "object records and counts"),
    ("GET", f"{C}/object-sets/fields"): ("exempt-meta", "type and property definitions"),
    ("GET", f"{C}/object-sets/saved"): ("filtered", "saved sets name linked object ids"),
    ("GET", f"{C}/object-sets/saved/{{set_id}}"): ("filtered", "a saved set names linked objects"),
    ("PUT", f"{C}/object-sets/saved/{{set_id}}"): ("exempt-write", "saves a definition"),
    ("DELETE", f"{C}/object-sets/saved/{{set_id}}"): (
        "filtered",
        "returns the deleted set as reading it shows",
    ),
    ("POST", f"{C}/graph"): ("filtered", "graph slice"),
    ("POST", f"{C}/graph/analyze"): ("filtered", "paths over links"),
    ("GET", f"{C}/graph/views"): ("filtered", "saved views name object ids"),
    ("GET", f"{C}/graph/views/{{view_id}}"): ("filtered", "saved view names object ids"),
    ("PUT", f"{C}/graph/views/{{view_id}}"): ("exempt-write", "saves the caller's layout"),
    ("DELETE", f"{C}/graph/views/{{view_id}}"): (
        "filtered",
        "returns the deleted view as reading it shows",
    ),
    ("GET", f"{C}/action-types"): ("exempt-meta", "action type definitions"),
    ("GET", f"{C}/action-types/{{action_id}}/versions"): ("exempt-meta", "definitions"),
    ("GET", f"{C}/action-types/{{action_id}}/log"): ("filtered", "proposals with citations"),
    ("POST", f"{C}/action-types/{{action_id}}/versions"): ("exempt-write", "saves a definition"),
    ("POST", f"{C}/action-types/{{action_id}}/activation"): ("exempt-write", "activation"),
    ("GET", f"{C}/action-types/{{action_id}}/activations"): (
        "exempt-meta",
        "activation history of an action type; staff ids only",
    ),
    ("GET", f"{C}/action-types/{{action_id}}/versions/{{version}}/approval"): (
        "exempt-meta",
        "approval eligibility",
    ),
    ("GET", f"{C}/types"): ("exempt-meta", "type metadata; no evidence-derived data"),
    ("GET", f"{C}/types/{{type_kind}}/{{type_id}}/versions"): (
        "exempt-meta",
        "type metadata; no evidence-derived data",
    ),
    ("POST", f"{C}/types/preview"): ("filtered", "visible record counts and names"),
    ("GET", f"{C}/presentation"): (
        "exempt-meta",
        "type presentation: labels, colours, icons and columns; no records",
    ),
    ("POST", f"{C}/entities/query"): (
        "filtered",
        "entity rows: readable names, values, source labels and totals",
    ),
    ("GET", f"{C}/entities/search"): ("filtered", "readable names per type"),
    ("POST", f"{C}/objects/compare-many"): (
        "filtered",
        "readable values, sources, paths and common neighbours",
    ),
    ("GET", f"{C}/objects/{{object_id}}/timeline"): (
        "filtered",
        "readable links and their far ends' names",
    ),
    ("GET", f"{C}/dashboard/kpis"): (
        "filtered",
        "readable object and link counts, the reader's awaiting count",
    ),
    ("GET", f"{C}/sources"): ("filtered", "readable evidence titles and source labels"),
    ("GET", f"{C}/sources/{{evidence_id}}"): (
        "filtered",
        "readable evidence content and metadata",
    ),
    ("POST", f"{C}/assistant/suggestions"): (
        "filtered",
        "chips named from the reader's visible view objects",
    ),
    ("POST", f"{C}/proposals"): ("filtered", "returns the proposal; evidence checks"),
    ("POST", f"{C}/proposals/{{proposal_id}}/review"): ("filtered", "returns the proposal"),
    ("GET", f"{C}/review/queue"): ("filtered", "pending proposals the reader may see"),
    ("POST", f"{C}/notes"): ("exempt-write", "user-authored note"),
    ("POST", f"{C}/runs"): ("filtered", "evidence availability check"),
    ("POST", f"{C}/runs/{{run_id}}/cancel"): ("filtered", "job the reader may list (D-8)"),
    ("GET", f"{C}/jobs"): ("filtered", "jobs whose subject the reader can see"),
    ("GET", f"{C}/operations"): ("filtered", "dataset revisions and summary consumers"),
    ("GET", f"{C}/conversations"): ("exempt-meta", "the caller's conversation titles"),
    ("POST", f"{C}/conversations"): ("exempt-write", "creates a conversation"),
    ("GET", f"{C}/conversations/search"): ("filtered", "stored findings and excerpts"),
    ("GET", f"{C}/conversations/{{conversation_id}}"): ("filtered", "turns, citations, answers"),
    ("GET", f"{C}/conversations/{{conversation_id}}/turns/{{turn_id}}/trace"): (
        "filtered",
        "tool calls and reference ids",
    ),
    ("POST", f"{C}/conversations/{{conversation_id}}/turns"): (
        "filtered",
        "selected objects and evidence availability check",
    ),
    ("POST", f"{C}/conversations/{{conversation_id}}/turns/{{turn_id}}/cancel"): (
        "filtered",
        "returns the turn with its answer",
    ),
    ("GET", f"{C}/datasets"): ("filtered", "dataset counts"),
    ("POST", f"{C}/datasets"): ("exempt-write", "creates a dataset"),
    ("GET", f"{C}/datasets/{{dataset_id}}/history"): ("filtered", "record values"),
    ("GET", f"{C}/datasets/{{dataset_id}}/mappings"): ("exempt-meta", "mapping definitions"),
    ("POST", f"{C}/datasets/{{dataset_id}}/mappings"): ("exempt-write", "saves a mapping"),
    ("GET", f"{C}/datasets/{{dataset_id}}/quality-policies"): ("exempt-meta", "policies"),
    ("GET", f"{C}/datasets/{{dataset_id}}/quality-policies/{{version}}"): ("exempt-meta", "policy"),
    ("GET", f"{C}/datasets/{{dataset_id}}/quality-policy"): ("exempt-meta", "active policy"),
    ("POST", f"{C}/datasets/{{dataset_id}}/quality-policies"): ("exempt-write", "saves a policy"),
    ("POST", f"{C}/datasets/{{dataset_id}}/quality-policies/{{version}}/activate"): (
        "exempt-write",
        "activates a policy",
    ),
    ("GET", f"{C}/datasets/{{dataset_id}}/quality-policies/{{version}}/approval"): (
        "exempt-meta",
        "approval eligibility",
    ),
    ("GET", f"{C}/datasets/{{dataset_id}}/uploads"): ("filtered", "upload list"),
    ("POST", f"{C}/datasets/{{dataset_id}}/uploads"): ("exempt-write", "the caller's own upload"),
    ("GET", f"{C}/datasets/{{dataset_id}}/uploads/{{upload_id}}/source"): (
        "filtered",
        "original upload bytes",
    ),
    ("POST", f"{C}/datasets/{{dataset_id}}/previews"): ("exempt-write", "queues a preview"),
    ("GET", f"{C}/datasets/{{dataset_id}}/revisions"): ("filtered", "revision changes"),
    ("GET", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}"): ("filtered", "changes"),
    ("POST", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/approve"): (
        "filtered",
        "returns the revision",
    ),
    ("POST", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/reject"): (
        "filtered",
        "returns the revision",
    ),
    ("POST", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/cancel"): (
        "filtered",
        "returns the revision",
    ),
    ("GET", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/approval"): (
        "exempt-meta",
        "approval eligibility",
    ),
    ("GET", f"{C}/imports"): ("filtered", "batches and counts"),
    ("POST", f"{C}/imports/preview"): ("filtered", "preview counts"),
    ("POST", f"{C}/imports/{{batch_id}}/approve"): ("filtered", "returns the batch"),
    ("POST", f"{C}/imports/{{batch_id}}/rollback"): ("filtered", "returns the batch"),
    ("GET", f"{C}/imports/{{batch_id}}/source"): ("filtered", "original import bytes"),
    ("GET", f"{C}/imports/{{batch_id}}/canonical"): ("filtered", "canonical source rows"),
    ("GET", f"{C}/imports/state"): ("exempt-meta", "graph emptiness and the preview right"),
    ("GET", f"{C}/imports/{{batch_id}}/approval"): ("exempt-meta", "approval eligibility"),
    ("GET", f"{C}/join-references"): ("filtered", "reference row counts"),
    ("GET", f"{C}/join-references/{{dataset_id}}/{{revision_id}}"): ("filtered", "rows"),
    ("GET", f"{C}/pipelines"): ("exempt-meta", "pipeline definitions"),
    ("POST", f"{C}/pipelines"): ("exempt-write", "creates a pipeline"),
    ("GET", f"{C}/pipelines/{{pipeline_id}}"): ("exempt-meta", "pipeline definition"),
    ("GET", f"{C}/pipelines/{{pipeline_id}}/versions"): ("exempt-meta", "definitions"),
    ("GET", f"{C}/pipelines/{{pipeline_id}}/versions/{{version}}"): ("exempt-meta", "definition"),
    ("POST", f"{C}/pipelines/{{pipeline_id}}/versions"): ("exempt-write", "saves a definition"),
    ("GET", f"{C}/summaries"): ("filtered", "summaries with their latest runs"),
    ("POST", f"{C}/summaries"): ("exempt-write", "creates a summary"),
    ("GET", f"{C}/summaries/{{summary_id}}"): ("filtered", "summary with its runs"),
    ("GET", f"{C}/summaries/{{summary_id}}/versions"): ("exempt-meta", "definitions"),
    ("GET", f"{C}/summaries/{{summary_id}}/versions/{{version}}"): ("exempt-meta", "definition"),
    ("POST", f"{C}/summaries/{{summary_id}}/versions"): ("exempt-write", "saves a definition"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs"): ("filtered", "runs with source rows"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs"): ("filtered", "returns the run"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}"): ("filtered", "source rows"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/groups/{{group_index}}/contributions"): (
        "filtered",
        "contributing rows",
    ),
    ("POST", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/approve"): ("filtered", "run"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/reject"): ("filtered", "run"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/cancel"): ("filtered", "run"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/approval"): (
        "exempt-meta",
        "approval eligibility",
    ),
    ("GET", f"{C}/dashboards"): ("filtered", "dashboards of Teams the reader reads"),
    ("POST", f"{C}/dashboards"): ("exempt-write", "creates a dashboard"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}"): (
        "filtered",
        "dashboards of Teams the reader reads",
    ),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions"): (
        "filtered",
        "dashboards of Teams the reader reads",
    ),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}"): (
        "filtered",
        "dashboards of Teams the reader reads",
    ),
    ("POST", f"{C}/dashboards/{{dashboard_id}}/versions"): ("exempt-write", "saves a definition"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}/panels/{{panel_id}}"): (
        "filtered",
        "resolved panel values and runs",
    ),
    ("GET", f"{C}/session"): ("exempt-meta", "the caller's own identity and role"),
    ("GET", f"{C}/config"): ("exempt-meta", "public sign-in, AI and deployment settings"),
    ("GET", f"{C}/assistant/cards/{{plugin_id}}"): ("exempt-meta", "an assistant card's script"),
    ("GET", f"{C}/assistant/cards/{{plugin_id}}/{{digest}}"): (
        "exempt-meta",
        "an assistant card's script, by digest",
    ),
    ("GET", f"{C}/personal-ai/status"): ("exempt-meta", "AI connection state and call allowance"),
    ("POST", f"{C}/personal-ai/connect"): (
        "exempt-admin",
        "AI administrators start the provider sign-in",
    ),
    ("GET", f"{C}/personal-ai/callback"): (
        "exempt-admin",
        "loopback only; completes the sign-in an AI administrator started",
    ),
    ("GET", f"{C}/personal-ai/models"): (
        "exempt-admin",
        "AI administrators list the provider's models",
    ),
    ("POST", f"{C}/personal-ai/model"): ("exempt-admin", "AI administrators select the model"),
    ("POST", f"{C}/personal-ai/effort"): (
        "exempt-admin",
        "AI administrators select the reasoning effort",
    ),
    ("POST", f"{C}/personal-ai/test"): ("exempt-admin", "AI administrators test the connection"),
    ("GET", f"{C}/personal-ai/plugins"): (
        "exempt-admin",
        "AI administrators read the plugin switches",
    ),
    ("POST", f"{C}/personal-ai/plugins/switch"): (
        "exempt-admin",
        "AI administrators switch a plugin on or off",
    ),
    ("POST", f"{C}/personal-ai/plugins/clear-old"): (
        "exempt-admin",
        "AI administrators clear old plugin switches",
    ),
    ("POST", f"{C}/personal-ai/disconnect"): (
        "exempt-admin",
        "AI administrators end the provider connection",
    ),
    ("GET", f"{C}/personal-ai/admin/events"): (
        "exempt-admin",
        "AI administrators read connection and plugin events",
    ),
    ("GET", f"{C}/personal-ai/admin/usage"): (
        "exempt-admin",
        "AI administrators read per-user question and token counts",
    ),
    ("GET", f"{C}/admin/org"): (
        "exempt-admin",
        "system admins read the org chart: Team metadata only",
    ),
    ("POST", f"{C}/admin/teams"): ("exempt-admin", "system admins add a Team and its data source"),
    ("PATCH", f"{C}/admin/teams/{{team_id}}"): (
        "exempt-admin",
        "system admins edit or move a Team",
    ),
    ("DELETE", f"{C}/admin/teams/{{team_id}}"): (
        "exempt-admin",
        "system admins remove a Team (soft)",
    ),
    ("GET", f"{C}/admin/users"): ("exempt-admin", "system admins list users: org metadata only"),
    ("POST", f"{C}/admin/users"): ("exempt-admin", "system admins add a user"),
    ("PATCH", f"{C}/admin/users/{{staff_id}}"): (
        "exempt-admin",
        "system admins edit, move or deactivate a user",
    ),
    ("GET", f"{C}/admin/teams/{{team_id}}/access"): (
        "exempt-admin",
        "system admins read a Team's grants: source labels only",
    ),
    ("PUT", f"{C}/admin/teams/{{team_id}}/access"): (
        "exempt-admin",
        "system admins set a Team's grants",
    ),
    ("POST", f"{C}/admin/teams/{{team_id}}/access/replicate"): (
        "exempt-admin",
        "system admins preview a replicate: source labels, no write",
    ),
    ("GET", f"{C}/admin/teams/{{team_id}}/warnings"): (
        "exempt-admin",
        "system admins read approval warnings: Team labels only",
    ),
}

# The /api routes that only the pre-production profiles mount; the tests' local app has none.
PREPRODUCTION_ROUTES: Final[dict[tuple[str, str], tuple[Kind, str]]] = {
    ("POST", f"{C}/personal-ai/tests"): (
        "exempt-admin",
        "AI administrators queue a connection test",
    ),
    ("GET", f"{C}/personal-ai/tests/{{operation_id}}"): (
        "exempt-admin",
        "AI administrators read a connection test's state",
    ),
    ("POST", f"{C}/personal-ai/tests/{{operation_id}}/cancel"): (
        "exempt-admin",
        "AI administrators cancel a connection test",
    ),
}
