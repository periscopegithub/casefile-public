# src/harbor/assistant — Ontograph co-pilot (cited, read-only)

## OVERVIEW
Plugin-composed analyst behind the co-pilot pane. Profiles mount tool plugins and mandatory
policy rows; answers cite records the tools retrieved; next steps are actions the user clicks.
One admin-connected provider serves every member. The accepted prompt is
`ontograph-copilot-v1`; `harbor assistant prompt` prints it with its SHA-256, and `harbor
assistant plugins` lists the rows (`--dump` for the JSON tree, `--patch FILE`, `--profile NAME`).

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Plugin catalog, prompt/fingerprint acceptance | `runtime.py` (`CATALOG`, `ACCEPTED_PROMPT_VERSION`, `ACCEPTED_PROMPT_SHA256`, `ACCEPTED_FINGERPRINT`) |
| Rows (every tool on by default; no shipped patches) | `profiles/default.yml` (24 rows) |
| Registries, service keys, reserved hooks | `seams.py` (`ToolRegistry`, `ModeRegistry`, `PromptRegistry`, `ContextRegistry`, `NEXT_STEPS`, `RESERVED`) |
| View context (`context-current-view`, context key `untrusted_current_view`) | `context.py` `CURRENT_VIEW`; resolution in `../view_context.py`, contract in `../view_contracts.py` |
| Next steps (mandatory `policy-next-steps`) | `next_steps.py` (`filter_steps`, `kept_step`) |
| UI action catalog v1 | `ui_actions.py` (`CATALOG`, `available_actions`) |
| Suggestion chips (`POST /api/assistant/suggestions`) | `suggestions.py` (`build_suggestions`) |
| Generic plugin kernel and profile loader | `harbor/plugins/` (`kernel.py`, `profile.py`) |
| Providers (modes `evidence_search`, `live`, `personal`) | `models.py` |
| Policies (8 calls, 24 KB output, handles, citations) | `policies.py`; `loop.py` wires `analytical_engine.AnalyticalEngine` |
| Prompt text | `prompt_text.py`; some plugins add `GUIDANCE` in their `tool.py` |
| Tool handlers | shared six: `harbor.analytical_tools.HANDLERS[name]`; `case_timeline`, `query_objects`: own `tool.py` |
| Graph tools (on by default) | `tool_plugins/analyze_path/`, `compare_objects/` (wraps `../object_comparison.py`), `suggest_graph_view/`; own `tool.py` each |
| Per-request assistant (stored switches applied) | `composition.effective_assistant`, not `runtime.assistant_for` |
| Card modules (`GET /api/assistant/cards/{plugin_id}`) | `card_routes.py`, `cards.py`, `card_inventory.py` |

## VIEW CONTEXT AND NEXT STEPS
- A turn (`POST /api/conversations/{id}/turns`) may carry `view`: the screen the user asked from
  (`view_contracts.ViewContext`, one of 17 view kinds). The server resolves it for the asker
  (`view_context.resolve`: hidden ids dropped, names and types added, the view's available
  actions listed); `context-current-view` gives the model the rendered block as untrusted
  context, and the turn records `asked_from` and `view_ids`. Without the row a turn still
  offers `propose_task` to a member with a Team, but no view actions.
- The model answers through one function, `read_graph` (`analytical_engine.MODEL_FUNCTION`);
  its answer may hold at most 3 `next_steps`.
- `policy-next-steps` keeps a step only if its action is in the catalog and available on the
  asker's view (propose actions need a Team), its params pass the action's schema, every id it
  names came from the resolved view or this turn's tool results, and its label follows the
  numeral rule with no `[[` marker. Dropped steps are counted in the trace's
  `dropped_next_steps`; a step never runs on the server.
- Catalog v1 (`ui_actions.CATALOG`, 16 actions): `open_entity`, `open_entities`,
  `open_compare`, `open_graph`, `open_review`, `open_source`, `graph_expand`,
  `graph_find_path`, `graph_filter_types`, `graph_select`, `propose_link`, `propose_entity`,
  `propose_change`, `propose_retire_link`, `propose_task`, `ask`. It is mirrored by
  `tests/fixtures/ui-actions-v1.json` (`tests/test_ui_actions.py`) and by
  `web/src/copilot/uiActions.ts` (its test reads the same fixture); change all three together.
- Suggestions: `POST /api/assistant/suggestions` resolves the view the same way and returns at
  most 4 chips from fixed templates (`MAX_CHIPS`): one view action when the view allows it (find
  a path, compare, expand or show on the graph), then `ask` questions; no model call.
- Numeral rule (`analytical_validation.numerals_allowed`): a numeral in prose or in a step label
  must appear verbatim in the turn's tool outputs or in the resolved view text.

## ADDING A TOOL PLUGIN (`tool_plugins/<name>/`)
- Six files: `__init__.py`, `plugin.yml` (`id: harbor/tool-<name>`, `version`, `role: tool`,
  `card: card.js`, `supported_tool_versions`; unknown keys are rejected), `tool.py`,
  `card.tsx`, generated `card.js`, `test_plugin.py` (exact `ToolDefinition` + prompt sections).
- `tool.py` is `PLUGIN = tool_plugin(...)` from `shared.py` for a shared handler, or a full
  `Plugin(...)` with its own handler and version (see `case_timeline`, `query_objects`).
- Register it: a `CATALOG` entry or a `module:PLUGIN` path in `default.yml`; a new row changes
  the accepted prompt, so update the pins (`tests/fixtures/ontograph-copilot-v1/`:
  `instructions.txt`, `pins.json`, `read_graph.json`).
- Regenerate `card.js` with `node web/scripts/assistant-cards.mjs`; never hand-edit it.
- Add the web entry in `web/src/assistant/toolCards.ts`. A tool-version bump needs both
  `supported_tool_versions` and the card, or the UI falls back to the generic card.
- Handlers return items with `AnalyticalReference`s; refuse with `InferenceUnavailable("reason")`.
  A handler gets the asker's `IngestionSession` and reads with its `scope.visibility` through
  `source_policy`, so a hidden record answers like an unknown one.
- Tests under `tool_plugins/` are collected by the root `pytest` (`testpaths`).

## CONVENTIONS
- Profiles compose base → `HARBOR_ASSISTANT_PROFILE_PATCH` → overlay → stored plugin switches
  (database, `composition.py`). Only non-mandatory `tool`/`context` rows can be switched; in
  pre-production, only files in the release inventory (`plugin_eligibility.py`).
- Mount order follows `requires`, not row order. Only mandatory rows may register `RESERVED`
  hooks (`tool/admit|prepare|before|after`, validator, codec, next steps, loop).
- Any change to a tool's name, version, pinned scope, plugin name/version or row config changes
  the fingerprint, so the prompt version becomes `ontograph-copilot-v1+<first 8 of hash>`.
  Update `ACCEPTED_PROMPT_SHA256` / `ACCEPTED_FINGERPRINT` only as a reviewed change.
- Names `personal`, `/api/personal-ai`, `model-personal-chatgpt` are kept on purpose.
- Chat jobs are private to the asker: `GET /api/jobs` leaves out `chat` and `admin_test` jobs
  (`viewer_workspace.OWNER_ONLY_JOBS`), and they make no change sets.
- Hidden turns: a turn that cites a record, document or run the asker can no longer read shows
  only "This turn is no longer available." (`source_turns.HIDDEN_TURN_NOTICE`,
  `chat_records.conversation_turns`).
- Failure sentences that reach a chat turn map to reason codes in `../chat_failures.py`.
  `tests/test_chat_failures.py` parses each raising module with `ast` and fails when a sentence
  changes, so update the template in the same change.

## ANTI-PATTERNS
- Disabling or reconfiguring mandatory rows (`assistant-core`, `policy-*`, `analytical-loop`):
  start-up refuses; patches cannot insert or reorder them either.
- Tools that write, or a next step that submits: a proposal step only opens a prefilled form,
  and drafting a task or proposal stays the user's own action.
- Real ChatGPT/Cloudflare/NVIDIA calls in tests or QA: use `tests/qa_scripted_provider.py`
  (with `tests/e13_rehearsal_provider.py`) and `tests/qa_profiles/` (`scripted`, `markup`,
  `no-ai`).
- Logging tokens, emails, question or error text; automatic retry of an uncertain turn.
