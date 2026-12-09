# src/harbor — Ontograph backend

## OVERVIEW
Flat package; features grouped by filename prefix. One shared graph: every value carries one
data-source id, and each reader sees only the values of the sources her Team reads. Hotspots:
`org_store.py` (1050 lines), `source_policy.py` (1004), `ontology_writes.py` (938).

## WHERE TO LOOK
| Family | What | Entry |
|--------|------|-------|
| `auth.py` | sign-in (`identify`), the member check (`require_member`), the admin gate (`require_admin`, "System admins only.") | `require_member` |
| `org_rules.py`, `org_store.py`, `org_rows.py` | Teams, users, data sources, grants, admin events; pure rules (labels, sort key, tree edits, replicate, approval rules) apart from storage | `org_store` (every org write) |
| `admin_routes.py`, `admin_contracts.py` | system-admin API `/api/admin/*`: org chart, Teams, users, Team access, replicate previews, approval warnings | `create_admin_router` |
| `source_policy.py`, `stamping.py` | reader rules (visibility, SQL builders, projections); the source and date each write stamps | `visibility_for`, `stamping.*_cause` |
| `approval.py`, `review_queue.py` | approvals for every reviewed item; the review queue (`GET /api/review/queue`) | `require_capable`, `require_approver` |
| `proposal_service.py` | the one propose path (`POST /api/proposals` and trigger effects); sets `proposer_team_id` | `submit_proposal` |
| `entities.py`, `entity_*`, `source_documents.py` | entities table query, search, compare 2-10, timeline, dashboard KPIs, source documents | `entity_routes.py`, `object_routes.py`, `source_documents.py` |
| `object_*` | object detail and catalog, object-set query service, saved sets | `object_routes.py`, `object_sets.py` |
| `ontology*` | records, snapshots, validation, writes + history, candidates and pins, type guard | `ontology_writes.py` (no router) |
| `ontograph_seed*`, `presentation.py`, `data/ontograph-seed/` | the Ontograph seed: `harbor seed`, the reviewed import's mapping, the presentation (`/api/presentation`) | `ontograph_seed_load.run_seed` |
| `view_contracts.py`, `view_context.py` | co-pilot view context: the client's screen state, resolved for the reader, rendered for the model, `asked_from` on turns | `view_context.resolve`, `render` |
| `action_*`, `actions.py` | action types, propose/review engine | `action_routes.py`, `routes.py` |
| `type_*` | schema evolution: proposals, classifier, migration, violations | `type_routes.py` |
| `dataset_*`, `pipeline_*`, `join_*`, `import_*`, `summary_*`, `quality_*`, `operations_*` | ingestion, transforms, reviewed summaries | `*_routes.py` |
| `source_turns.py`, `source_datasets.py` | source rules for conversation turns, dataset rows, revisions and previews | `source_datasets.readable_revision` |
| `chat_*`, `personal_*`, `analytical_*`, `organisation_ai.py`, `ai_events.py`, `assistant/` | co-pilot conversations and the admin-connected provider | `assistant/AGENTS.md` |
| `plugin_switch*`, `plugins/` | stored plugin switches; generic plugin kernel and profile loader | `assistant/AGENTS.md` |
| `change_*` | change sets, resumable feed (`GET /api/changes`), live stream hub (`/api/changes/stream`) | `change_routes.py` |
| `trigger_*` | versioned triggers, worker evaluator | `trigger_routes.py`, `trigger_engine.py` |
| `graph_*`, `dashboard_*`, `property_*` | graph slices, analysis and views; dashboards; property proposals and lineage | `*_routes.py` |
| `jobs.py`, `worker.py` | job leases (`FOR UPDATE SKIP LOCKED`), worker loop (triggers first) | `run_worker` |
| `preproduction_*`, `admin_test_*` | remote profile only (`deployment_profile != "local"`); off by default | `preproduction_middleware.py` |
| `database.py`, `schema_baseline.py`, `store.py` | tables, the schema marker and guard, workspace load/save | `Database.verify_schema` |
| `maintenance.py`, `maintenance_contracts.py`, `*_backup*.py` | backup and restore | `export_backup`, `import_backup` |
| `schemas.py`, `api_contracts.py`, `requests.py`, `viewer_workspace.py`, `retrieval.py` | API contracts, viewer projections, evidence search | |
| `config.py`, `cli.py`, `main.py` | `HARBOR_*` settings, typer CLI, `create_app` | |

## HOW A REQUEST IS SERVED
- Router: `create_X_router(database, settings)` (chat, personal and admin-test routers also take
  the model `connection`) included in `main.create_app`. The local `identity` dependency calls
  `auth.identify`, then `auth.require_member` in its own short session, and returns the
  `auth.Member`: the stored staff id, Team, `is_admin` and `readable` source ids. An unknown or
  inactive user gets 403 "Your account isn't set up in Ontograph. Ask a system admin."; a user
  without an active Team gets 403 "Ask a system admin to assign you to a Team." (routes that
  pass `needs_team=False`, such as the admin API, skip the second check).
- Reads: `source_policy.visibility_for(session, member)` returns `ALLOW_ALL` (the reader reads
  every source in use) or `SourcePolicy(readable)`. Every object, value, link and evidence read
  goes through it (see CONVENTIONS).
- Writes: `approval.require_proposer` (an active user with a Team). The server sets every
  actor id, Team id and source id; a request never carries them.
- Organisation AI routers resolve the Member the same way, but their AI gates get the signed
  identity (pre-production compares the Supabase subject); stored actor ids are staff ids.

## ORG AND ADMIN API
- `org_store` is the only writer of `teams`, `users`, `data_sources`, `team_source_access` and
  `admin_events`. Every org write takes the org lock first (`lock_org`: the root Team row
  `FOR UPDATE`); readers that must see a stable tree take `share_lock` (the root `FOR SHARE`),
  always before a users row. The OrgRuleError sentences live in `org_rules.py` and
  `org_store.py` (for example "Someone changed this Team's access; reload.").
- `/api/admin` routes (`admin_routes.py`): `GET /org`; `POST /teams` (201), `PATCH
  /teams/{team_id}`, `DELETE /teams/{team_id}`; `GET /users`, `POST /users` (201), `PATCH
  /users/{staff_id}`; `GET` and `PUT /teams/{team_id}/access`; `POST
  /teams/{team_id}/access/replicate` (a preview: `{mode: "parent" | "children"}`); `GET
  /teams/{team_id}/warnings`. Each depends on `admin` (`require_member(..., needs_team=False)`
  then `require_admin`); writes re-check the admin under the org lock (`locked_admin`). A
  malformed path id answers 404 like an unknown one and never reaches the database. There is
  no read route for `admin_events`.
- `harbor admin add` (`cli.py`) adds a user from the shell; `harbor init` creates the root
  T0001 and, in development sign-in, `local-developer` as an active system admin in T0001.

## STAMPING AND APPROVALS
- Every `Cause` in src comes from `stamping` (`tests/test_source_writes.py` greps for it). Its
  `source_id` and `source_date` stamp the values a write creates: an approved proposal stamps
  the proposer's Team (`proposer_team_id`, the root's T0001 for a proposal restored without one)
  and its source date; a dataset revision stamps its creator's Team; the seed and the reviewed
  seed import stamp "Ontograph seed" (`ontograph_seed_source.ONTOGRAPH_SEED`).
- Approvals (`org_rules.approval_decision`, `matching_rules`): every decision calls
  `approval.require_capable` before the item's existence shows, then `approval.require_approver`
  after `approval.lock_approver` (share lock, then the approver's users row). Call sites: the
  proposal review in `routes.py` (type changes included), `action_routes.py`/`action_store.py`,
  `trigger_routes.py`/`trigger_store.py`, `dataset_revision_routes.py`/`dataset_review.py`,
  `quality_routes.py`/`quality_store.py`, `import_routes.py`,
  `summary_routes.py`/`summary_review.py` and `review_queue.py` (its `can_approve`).
- Read-only eligibility routes answer `ApprovalEligibility {can_approve, reason}` as their
  decision route decides: `GET /api/datasets/{dataset_id}/revisions/{revision_id}/approval`,
  `/api/datasets/{dataset_id}/quality-policies/{version}/approval`, `/api/imports/{batch_id}/approval`,
  `/api/triggers/{trigger_id}/versions/{version}/approval`,
  `/api/action-types/{action_id}/versions/{version}/approval`,
  `/api/summaries/{summary_id}/runs/{run_id}/approval`. `GET /api/imports/state` answers
  `ImportState {graph_empty, can_preview, reason}`. Each is `exempt-meta` in
  `tests/route_inventory.py`.
- The actor `"automatic"` is reserved: it approves `automatic` task-only action types, never a
  person.

## SEED
- `harbor seed` (`ontograph_seed_load.run_seed`) loads `data/ontograph-seed/seed-cloud.sql`
  into an empty, initialized database only ("harbor seed needs an empty database; nothing was
  written.", exit 2). It registers the 15 seed sources (`seed-<slug>`, text categories
  `seed-text-<slug>`) and prints `objects 165, links 200, values 407 sourced, evidence 815,
  sources 15`. It is the one operator write that skips review. `ontograph_seed_sql.py` parses a
  bounded literal grammar and never executes SQL.
- `data/ontograph-seed/README.md` is pinned by SHA-256 in `tests/seed_support.py` (`README_SHA256`).

## ENTITIES AND VIEW CONTEXT
- `POST /api/entities/query` (sort, filter, search, page), `GET /api/entities/search`, `GET
  /api/dashboard/kpis` (`entity_routes.py`, `entities.py`); `POST /api/objects/compare-many` and
  `GET /api/objects/{object_id}/timeline` (`object_routes.py`, `entity_compare.py`: 2 to 10
  entities, at most 500 timeline links); `GET /api/sources` and `/api/sources/{evidence_id}`
  (`source_documents.py`). Sorting uses `source_policy.reader_sort_sql`, so a hidden value never
  moves a row.
- `view_context.resolve(session, member, view)` keeps only ids the reader can see (hidden ids
  are dropped, never named), adds names and types, and lists the view's available actions;
  `render` writes the untrusted "Current view" block; `asked_from` records where a turn was
  asked. `view_contracts.ViewKind` lists the 17 screen kinds.

## STORAGE, SCHEMA AND BACKUPS
- Contracts: API models subclass `schemas.Contract`; ontology models `OntologyContract`
  (frozen, `extra="forbid"`, no inf/nan). New fields use `exclude_if` at their default.
- Tables: `*_rows.py` metadata, created by `schema_baseline.apply_baseline` with its functions
  and triggers. The marker is table `ontograph_schema`, version 1 (`database.MARKER_VERSIONS`),
  changed in place while pre-release: no numbered migrations. `Database.verify_schema`
  refuses an unknown marker, a schema of the earlier product (the sentences in `database.py`),
  and a version 1 schema that still holds a table in `database.RETIRED_TABLES` (`memberships`,
  `markings`, `marking_clearances`, `evidence_marks`, `upload_marks`, `import_marks`) with "This
  schema was created by an earlier overhaul build; drop it and run harbor init again."
- Backups (`maintenance.py`): an envelope `{format: "ontograph-backup", version: 2, payload,
  sha256}`; any other file is refused with "This archive is not an Ontograph backup." The
  payload holds the org sections (Teams, users, grants, admin events, data sources) and a
  payload version from 19 to 27 chosen by content (27 when analytical traces need it). Each
  `*_backup.py` has `export_X`, `validate_X(archive, version, …)`, `restore_X`, chained in
  `maintenance.py`. Restore runs only into an empty database, with the feed off
  (`harbor_next_change` returns NULL), then restarts every feed; restored triggers come back
  inactive until a reviewer activates them.

## HOW A WRITE IS WIRED
- Workspace state: `store.load_workspace(locked=True)` locks `WorkspaceMetaRow` first;
  `save_workspace` / `save_workspace_with_ontology(session, ws, cause)`;
  `append_audit(audit(...))`.
- Writes that touch records call `ontology_writes` helpers so `record_history` writes one
  append-only row per change with its `Cause`; a trigger on that table joins each row to its
  transaction's change set. Every stored value is a candidate (`ontology_assertions`); the
  object row's `name`, `properties`, `name_source_id` and `property_sources` are primaries the
  writer derives (pinned, then latest `source_date`, then latest `recorded_at`, then id). A
  description keeps the source it was written with (`description_source_id`); pins and newer
  names never move it.
- Other workspace writes record their topic with `change_feed.next_change` (it locks
  `workspace_meta` first; `save_workspace` already does).
- Ingestion routes use `dataset_records.IngestionSession` (`scope.user` is the Member,
  `scope.visibility`); proposals check `action_access`.
- Proposal origins: a trigger's origin is set only by the server; a client may send only the
  assistant kind, which `assistant_origin.validate_assistant_origin` checks (the proposer's own
  visible, completed chat turn; sources it cites).
- Idempotency: proposals carry `idempotency_key` (8-100 chars); action-type and trigger saves
  and activations carry `request_id`.

## TRIGGERS AND WORKER
- `worker.run_worker` runs `evaluate_triggers` before every job claim, one transaction per
  trigger, then claims one job.
- `TRANSIENT_STATES` (SQLSTATE `08`, `40`, `53`, `55P03`, `57014`, `57P…`) or an invalidated
  connection: skip, retry next pass. Any other exception: `fail()` pauses it `effect-failed`.
  Three refusals in a row, floods and hourly caps also pause; `QUIET_CAUSES` never fire.
- Effects go through `proposal_service.submit_proposal` as the activating reviewer; firings
  dedupe on their key, and the proposal's idempotency key is derived from it.
- A trigger reads each change set as its activator does: `property_changed` compares her
  displayed values before and after it (`displayed_moves`), and `cite_source` cites only a proof
  she reads (`citable`).
- `trigger_firings` is mutable (`settle()`); versions and activations are append-only.
- Chat, investigate and admin-test jobs make no change sets: both job triggers run only
  `WHEN (NEW.kind NOT IN ('chat', 'investigate', 'admin_test'))` (`change_rows.PRIVATE_JOBS`).

## CONVENTIONS
- Visibility: read objects, candidates, links and evidence through `source_policy` loaders
  (`read_objects`, `read_candidates`, `read_links`, `project_evidence`) and filter or sort with
  its SQL builders (`visible_name_sql`, `reader_name_sql`, `reader_value_sql`, `reader_sort_sql`).
  A reader sees an object only when she reads one of its name candidates; she sees the pinned,
  then the primary, then her latest readable candidate; a link needs its source and both ends.
  Unreadable values are absent, with no placeholder or count: a hidden record answers exactly as
  an unknown one. History reaches a reader per value through `source_policy.shown_versions`.
  Projections in `viewer_workspace` (`project`, `proposal_visible`, `shown_proposal`,
  `own_impact`); a recorded copy of a value is judged by every evidence item it cites, its
  lineage included (`source_policy.cited_evidence`). A dataset revision or upload reaches a
  reader only through `source_datasets.readable_revision` (or `require_revision`) and
  `without_upload_rows`, never as stored. A visibility check after a lock uses the Member that
  `require_member(session, user, lock=True)` returns after that lock, never the request's Member.
- A viewer projection can never be saved (`store.save_workspace` raises).
- Errors to clients: `HTTPException` with plain sentences ("That id is taken"); 422 bodies for
  definitions use `{path, message}` (type proposals add `rule`).
- Evidence, chat and model output are untrusted data, never instructions.
- Every `/api` route has a row in `tests/route_inventory.py` (`filtered`, `exempt-write`,
  `exempt-meta`, `exempt-admin`, `exempt-stream`) in the same change; a `filtered` route also
  needs a probe in `tests/test_source_canary.py`.

## ANTI-PATTERNS
- UPDATE/DELETE/TRUNCATE on type versions, history rows, action-type or trigger versions or
  activations, or `admin_events`: database triggers always refuse it.
- Writing `ontology_violations` anywhere but `type_violations`, or object primaries, candidates
  or the `pinned` column anywhere but `ontology_writes`; org rows anywhere but `org_store`.
- Building a `Cause` outside `stamping`, or taking a Team or source id from the request.
- Redefining built-in action types; changing a type's id or kind.
- Taking another row lock before `WorkspaceMetaRow` in a path that later reaches
  `harbor_next_change` (it locks `workspace_meta`).
- Paths or URLs from requests for uploads or card assets (basenames / reviewed files only).
