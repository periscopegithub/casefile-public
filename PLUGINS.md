# Assistant plugins

Ontograph's co-pilot is assembled from plugins, following the "everything is a plugin" design
of DeepSeek Harness. The model providers, the read-only graph and evidence tools, the prompt
sections, the conversation and view context, the next-step policy and the answer loop are each
a plugin. A YAML profile decides which plugins run; the engine does not choose tools or
providers itself.

What this means in practice:

- **The default profile is the accepted co-pilot.** The built-in `default` profile sends the
  accepted prompt (`ontograph-copilot-v1`) and tool schema byte for byte, and validates answers
  the same way. When runs are pinned, a tool call that names any other run or summary is
  refused.
- **A deployment can narrow or extend the co-pilot without code changes.** For example, it can
  remove the hosted provider, turn a tool off, or add an observer, using a short patch file.
- **Safety rules cannot be switched off.** Citation validation, tool bounds, pinned-run scope,
  reference handles, next-step filtering and the answer loop are *mandatory* plugins. A profile
  that disables, reconfigures or moves them is refused at start-up, before the server binds a
  port. Optional plugins cannot unload, replace or impersonate them (see **Trust**).
- **Every answer records what produced it.** An Organisation AI trace names its provider
  plugin, and each tool step names its tool plugin and version. A tool call refused before it
  runs (a disabled tool, or a run outside the pins) records the reason on its step; other
  refusals end the turn with an error message.
- **A faulty plugin fails only its own turn.** If a plugin raises an unexpected error during a
  turn, that turn stops with "Unexpected assistant error (*type*); no automatic retry", and the
  worker carries on with the next one. The worker log records the job, the error type and the
  innermost plugin or Ontograph code locations, never the error text. Stopping the worker
  (Ctrl-C) still works while such a turn unwinds, unless the plugin itself absorbs the stop
  request, for example in its own task group; then press Ctrl-C again. Not contained: a plugin
  that blocks the event loop, or leaks a cancellation from the main turn, can still stall or
  stop the worker.

## Architecture

| Part | Where | What it does |
| --- | --- | --- |
| Kernel | `src/harbor/plugins/kernel.py` | A `Context` with named services (`ctx.get(KEY)`), events (`emit`, `serial`, `bail`, `waterfall`) and reversible registrations that are undone in reverse order when a plugin unloads. Reserved names can only be used by mandatory plugins. |
| Profiles | `src/harbor/plugins/profile.py` | Composes a profile as base, then patch, then overlay. It checks every row, then mounts plugins in dependency order, as each plugin's required services become available. |
| Seams | `src/harbor/assistant/seams.py` | The assistant's service keys (`modes`, `tools`, `prompt`, `context`, `answer_validator`, `reference_codec`, `next_steps`, `personal_connection`, `hosted_inference`, `analytical_loop`) and events (`tool/admit`, `tool/prepare`, `tool/before`, `tool/after`, `tool/observed`). |
| Built-in plugins | `src/harbor/assistant/` | `core.py`, `policies.py`, `next_steps.py`, `models.py`, `tools.py`, `context.py`, `loop.py`, and one package per tool under `tool_plugins/`. |
| Default profile | `src/harbor/assistant/profiles/default.yml` | The ordered rows of the accepted co-pilot. |

The default profile, in mount order (`harbor assistant plugins` prints the same list):

| Row | Role | Mandatory | Purpose |
| --- | --- | --- | --- |
| `assistant-core` | core | yes | Registries for answer modes, tools, prompt sections and context, plus the read-only analyst rules |
| `policy-tool-bounds` | policy | yes | At most 8 tool calls per turn; at most 24 KB of model-facing output per call |
| `policy-tool-scope` | policy | yes | Calculated-result tools stay inside the pinned runs and the selected comparison direction |
| `policy-reference-handles` | policy | yes | Short per-turn citation handles (R1, R2, …) mapped back to full reference IDs |
| `policy-answer-validation` | policy | yes | Server-validated citations, server-rendered numbers, abstention checks |
| `policy-next-steps` | policy | yes | Keeps only next steps the user can click on the asker's view, with valid params and ids from the view or this turn's tool results; drops and counts the rest |
| `model-evidence-search` | model | no | Answers with labeled source excerpts and no model call |
| `model-hosted-live` | model | no | Hosted Cloudflare or NVIDIA free-plan inference, active only with a confirmed free plan |
| `model-personal-chatgpt` | model | no | Organisation AI: the AI administrator's ChatGPT sign-in, used by every local identity (`--personal-ai`) |
| `tool-search-evidence` … `tool-compare-summaries` | tool | no | Six read-only tools: `search_evidence`, `inspect_object`, `list_summaries`, `inspect_summary`, `contributions`, `compare_summaries` |
| `tool-case-timeline` | tool | no | Events in date order with their evidence (tool `case_timeline`) |
| `tool-query-objects` | tool | no | Objects matching a typed set, with exact counts |
| `tool-analyze-path` | tool | no | One shortest path between two objects (1–6 hops, default 4), each link with its evidence, plus common neighbours |
| `tool-compare-objects` | tool | no | Two objects side by side, each property with the evidence for its value (the comparison of `POST /api/objects/compare`) |
| `tool-suggest-graph-view` | tool | no | One to ten visible objects to show together on the graph |
| `context-pinned-runs` | context | no | Pinned published runs with verified timestamps |
| `context-conversation-history` | context | no | Earlier turns as untrusted context (`turns`: 1–100, default 100) |
| `context-current-view` | context | no | What the asker's screen shows, resolved for the asker (hidden ids dropped), as untrusted context |
| `analytical-loop` | loop | yes | The bounded Organisation AI turn (four model requests, 64 KB context, no retries) |

Every tool row is on by default and no patch files ship. Removing `model-personal-chatgpt`
turns Organisation AI off; removing `model-hosted-live` turns Live AI off. The effective
settings, `/api/config` and `GET /api/personal-ai/status` all reflect this. Without
`context-current-view` a turn still offers `propose_task` to a member with a Team, but no
actions of the view.

Every tool reads as the asker, through the same data-source rules as the screens: a record she
can't read answers like an unknown one.

## Choosing a profile

### Tool packages and runtime cards

Each tool lives under `src/harbor/assistant/tool_plugins/<tool>/` with `plugin.yml`,
`tool.py`, `card.tsx`, generated `card.js` and its tests. `tools.py` and `timeline.py` keep
compatibility exports.

| Package | Row | Version |
| --- | --- | --- |
| `search_evidence`, `inspect_object`, `list_summaries`, `inspect_summary`, `contributions`, `compare_summaries` | `tool-<name>` | `analytical-tools-v8` |
| `case_timeline` | `tool-case-timeline` | `case-timeline-v1` |
| `query_objects` | `tool-query-objects` | `query-objects-v1` |
| `analyze_path` | `tool-analyze-path` | `analyze-path-v1` |
| `compare_objects` | `tool-compare-objects` | `compare-objects-v1` |
| `suggest_graph_view` | `tool-suggest-graph-view` | `suggest-graph-view-v1` |

The graph tools' cards, and a "Suggested graph views" section under the answer, offer to show
the objects on the graph. The graph changes only when the user clicks.

Build cards with `node web/scripts/assistant-cards.mjs`. The compiler emits a deterministic ES
module beside each source, so the backend inventory binds both source and output to the tested
release. JSX uses the caller-provided `runtime.createElement` / `runtime.Fragment`, avoiding a
second React copy or external module imports.

`GET /api/assistant/cards/{plugin_id}` serves only enabled tool modules, with a JavaScript MIME
type, `nosniff`, a SHA-256 ETag and revalidation. Appending that digest to the URL
(`/api/assistant/cards/{plugin_id}/{digest}`) pins the bytes; a mismatch is refused. This
static-code route uses the same-origin transport gate rather than bearer authentication
(native module imports cannot attach a bearer header). It exposes no graph data or
configuration.

Local experiments may opt into `HARBOR_ASSISTANT_ALLOW_INSTALLED_CARDS` and explicit
`HARBOR_ASSISTANT_INSTALLED_CARD_DIRECTORIES`; the setting defaults off and is rejected for both
pre-production profiles. Installed cards must match an enabled tool in the profile. Arbitrary
requested paths are never accepted. The pre-production profile, which rechecks cards against a
tested release inventory, is off by default.

Three settings select the composition. Set them in the environment for both the API and the
worker:

| Setting | Meaning |
| --- | --- |
| `HARBOR_ASSISTANT_PROFILE` | A built-in base profile by name (default `default`) |
| `HARBOR_ASSISTANT_PROFILE_PATCH` | A deployment patch file, applied first |
| `HARBOR_ASSISTANT_PROFILE_OVERLAY` | An optional overlay file, applied last |

A patch or overlay may contain `profile`, `description`, `replace` and `insert`:

```yaml
description: Default co-pilot without the timeline tool.
replace:
  - id: tool-case-timeline        # change an existing row
    disabled: true                # or: config: {...} for non-mandatory rows
insert:
  - id: my-observer               # add a new row
    plugin: my_module:PLUGIN      # a built-in name or a local "module:attribute"
    after: analytical-loop        # optional; appended at the end otherwise
    config: {}
```

Start-up refuses, with the file and row named, any of the following:

- invalid YAML or unknown keys;
- an unknown plugin or row;
- a duplicate row id;
- an inserted mandatory plugin;
- disabling, reconfiguring or moving a mandatory row (for example "mandatory plugin
  'policy-next-steps' cannot be disabled");
- a required service that no enabled plugin provides;
- a plugin rejecting its own config.

The recorded prompt version fingerprints the whole composition: the instructions, the tool list
sent to the model and every mounted plugin with its version and config. The accepted
composition is `ontograph-copilot-v1`. Any other composition is
`ontograph-copilot-v1+<first 8 hex of its fingerprint>`, so traces made under a modified profile
can always be told apart. The API records the version when a question is queued. The worker
refuses the turn, without calling the model, if its own profile has a different version.

## Seeing what runs

- `harbor assistant plugins` lists the ordered rows, with each row's role, mandatory flag and
  the services it provides and needs. `--dump` prints the full JSON tree. `--patch FILE`
  previews a patch without deploying it, and `--profile NAME` selects a built-in base.
- `harbor assistant prompt` prints the prompt version and the SHA-256 of the instructions, with
  and without the answer schema. `--sections` shows each section and the plugin that owns it.
- An AI administrator sees the same tree on the **Organisation AI** screen (`/settings/ai`,
  in the sidebar only for AI administrators), in its **Assistant plugins** section: the profile, prompt version, modes, what is turned off,
  and the plugins with their role, a **Mandatory · always on** badge where it applies, their
  version and description. The tree comes from `GET /api/personal-ai/plugins`, which is
  administrator-only, loopback-only and same-origin. Config values whose keys look secret are
  redacted.

## Switching optional plugins

An AI administrator can enable or disable existing optional **tool** and **context** rows in
the Assistant plugins section. Model providers, mandatory plugins and rows outside the
configured profile cannot be switched. Switching does not install code, change plugin
configuration or edit profile files.

`GET /api/personal-ai/plugins` returns the description tree and `controls`: `scope` (64
lowercase hex characters), `revision` (a nonnegative integer), `choices` (rows with `id` and
`enabled`), the queued and running Organisation AI question counts and
`saved_switches_out_of_scope`. The description and controls are read under one shared switch
lock, so they cannot disagree across a concurrent change.

`POST /api/personal-ai/plugins/switch` accepts exactly `id`, `enabled`, `expected_scope` and
`expected_revision`. It returns the complete description and controls. A stale scope or
revision returns 409; refresh and ask the administrator to confirm again, without automatic
retries. Setting the already-effective value does nothing: no revision change, cancellation or
activity event.

A real switch atomically saves its override (table `assistant_plugin_switches`), stops queued
and running Organisation AI questions and connection tests, and records `plugins.changed` with
only `plugin_id` and `enabled` as its switch detail. The question stop reason is exactly:

> Stopped: the AI administrator changed the assistant plugins. Ask again; no automatic retry.

Queue transactions take a shared switch lock before the workspace lock; switch writes take the
exclusive switch lock. These locks are never held during provider requests. The API, worker,
connection-test queue and connection tests load the current composition from the database,
and workers check it again before every model dispatch. Tool cards also use the fresh
composition: disabling a tool immediately makes its card answer 404 without a restart.

Overrides are keyed by the full baseline profile identity: profile name and description,
ordered rows, plugin identities, versions and roles, configuration and disabled flags, plus the
active fingerprint. Overrides for another baseline stay dormant. The administrator list says
"Saved switches no longer apply to this release" while saved overrides exist for another
scope. They are not copied to the new scope. **Clear old switches**
(`POST /api/personal-ai/plugins/clear-old`, with `expected_scope` and `expected_revision`)
asks for an inline confirmation and removes only other scopes; a concurrent change returns 409
("Assistant plugins changed; refresh before clearing old switches"). It advances the current
revision but does not cancel turns or change the effective composition, and records one
`plugins.changed` event with reason `old_switches_cleared` and the number of removed scopes.
Clearing an already-empty history does nothing. Returning a choice to its baseline value
removes that override; restoring all defaults restores the exact `ontograph-copilot-v1`
instructions and fingerprint. The command-line previews above show the file-based baseline, not
database overrides.

Backups keep the switch state and the `plugins.changed` activity; a backup payload older than
format 19 that holds either is refused.

## Writing a plugin

A plugin is a `harbor.plugins.Plugin` object with a name, a role, a description and an
`apply(ctx, config)` function. Inside `apply`, it provides services, adds tools or prompt
sections, or listens to events. Everything it registers is removed again if the plugin unloads.

1. Create a module outside the repository, for example `~/ontograph-plugins/tool_log.py`:

   ```python
   import logging

   from harbor.assistant.seams import TOOL_OBSERVED
   from harbor.plugins import Plugin

   log = logging.getLogger("harbor.plugins.tool_log")


   def apply(ctx, config):
       def observed(observation):
           log.info(
               "%s returned %d references", observation.call.tool, len(observation.output.references)
           )

       ctx.on(TOOL_OBSERVED, observed)


   PLUGIN = Plugin(
       name="example/tool-log",
       role="observer",
       description="Logs each completed tool call.",
       apply=apply,
   )
   ```

2. Create an overlay, for example `~/ontograph-plugins/overlay.yml`:

   ```yaml
   insert:
     - id: tool-log
       plugin: tool_log:PLUGIN
   ```

3. Preview the composition (from the repository root):

   ```sh
   PYTHONPATH=~/ontograph-plugins uv run --frozen harbor assistant plugins --patch ~/ontograph-plugins/overlay.yml
   ```

   The last row is `tool-log`, plugin `example/tool-log`, role `observer`, `optional`. The
   prompt text is unchanged, but the composition is not, so the prompt version becomes
   `ontograph-copilot-v1+<hash>`.

4. To run it, start the API and the worker with the same `PYTHONPATH` and with
   `HARBOR_ASSISTANT_PROFILE_OVERLAY=~/ontograph-plugins/overlay.yml`.

A new tool registers a `ToolDefinition` with `ctx.get(TOOLS).add(...)` and usually a prompt
section with `ctx.get(PROMPT).add(order, text)`.
`src/harbor/assistant/tool_plugins/case_timeline/tool.py` is a complete example. A tool handler
returns items with `AnalyticalReference`s. The mandatory policies bound it, hash it and
validate every citation, as they do for the built-in tools. When runs are pinned, any call that
names a summary or run outside them is refused, for every tool; such a turn fails closed. A
tool registered with `pinned_scope=True` gets the same pinned-pair check as `inspect_summary`.
Observers receive a frozen `ToolObservation` (the call, the output, the exact text the model
received, and the tool plugin) and cannot change what the model or the validator sees. An
observer that raises fails its turn closed (see **A faulty plugin fails only its own turn**),
so an observer should still handle its own errors. To tell users why a plugin refused, raise
`InferenceUnavailable("reason")`; that message becomes the turn's error. Any other exception is
reported only by its type, so its text never reaches users or logs.

**Trust.** Kernel enforcement:
- A plugin's `apply` receives a restricted `PluginContext` with no way to unload other plugins
  or claim mandatory status.
- Policy events and services (`tool/admit`, `tool/prepare`, `tool/before`, `tool/after`,
  `answer_validator`, `reference_codec`, `next_steps`, `analytical_loop`) accept only mandatory
  plugins.
- Registration closes once mounting finishes.
- The shared service objects (registries and the reference codec) use `__slots__`, so a plugin
  cannot override their methods on the shared instances.
- After mounting, every service and listener on a reserved name must belong to a mandatory row.
- Start-up fails if any mandatory plugin's registered service objects or event listeners are
  not the very objects it registered, compared by identity after mounting.

Plugins are still ordinary local Python running inside Ontograph with Ontograph's permissions,
and Python cannot be sandboxed. Code that deliberately reaches past these interfaces can do
anything Ontograph can. Install only plugin code you have read and trust. Ontograph never
downloads plugins.
