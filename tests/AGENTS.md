# tests — Ontograph backend suite

## OVERVIEW
pytest + anyio (no xdist, no pytest-asyncio, no timeouts plugin). Tests run only in the
`ontograph_test` database (`conftest.ontograph_test_url` refuses any other name; the database
and the `vector` extension are created when missing). Each test gets a fresh schema
`test_ontograph_<uuid hex>` (`conftest.settings`), initialized with `harbor init` and dropped at
teardown. Database isolation tests create and drop their own `ontograph_tst<32 hex>` databases
(`test_database_isolation.py`).

```sh
PYTHONPATH=src:tests:scripts uv run --frozen pytest -p no:cacheprovider <files or node ids>
```
`testpaths` are `tests` and `src/harbor/assistant/tool_plugins`; `addopts` holds `-q`.

## WHERE TO LOOK
| Need | Use |
|------|-----|
| HTTP client as `local-developer` (system admin in T0001, development token) | `client` fixture (`ASGITransport(create_app)`) |
| The standard test org (Teams T0001-T0006, users ana, ben, cara, vic, gil, hal, zoe, inactive ida; 15 seed sources) | `org` fixture → `org_fixture.d16(settings)` |
| A client per test-org user | `client_as("<staff id>")` (needs `org`) |
| The helper approver (global approver, so local-developer never approves her own draft) | `approver` fixture, `org_fixture.APPROVER`, `org_fixture.APPROVER_HEADERS` |
| Members for ported tests | `org_fixture.member(settings, staff_id, role)` / `add_member(session, …)`: `reviewer` = root Team, `investigator` = Investigators Team, `approver` = Approvers Team, `viewer` = no Team |
| Data sources and grants | `org_fixture.register_source`, `register_seed_sources` (the 15, idempotent), `grant_source`, `revoke_source`, `move_to_source` |
| Second identity on any settings | `async with object_set_seed.user_client(settings, user_id)` |
| Seed tests | `seed_support.py` (`seeded`, `harbor_cli`, `row_counts`, `SEEDED_LINE`, `TAN`, `SOMCHAI`); `test_seed_*.py` |
| Entities APIs | `entities_support.py`; `test_entities_query.py`, `test_entity_search.py`, `test_compare_many.py`, `test_timeline.py`, `test_dashboard_kpis.py` (each has its own `seeded_org` fixture) |
| Co-pilot | `copilot_support.py`; `test_view_context.py`, `test_next_steps_policy.py`, `test_numeral_rule.py`, `test_suggestions.py`, `test_ui_actions.py` |
| Admin API | `test_admin_routes.py` (gates, refusals, the admin route walk), `test_admin_replicate.py`, `test_admin_events.py` (append-only `admin_events` and the AI administrator log) |
| Schema-change workspace | `type_change_support.py` (`shipping`, `propose_type_change`, `review`) |
| Triggers | `trigger_support.py`: `armed(client)` activates `flag_shipment` + `high_value` and returns its id; `high_value(**update)`, `save_trigger`, `activate_trigger` |
| Dataset workspace | `test_dataset_support.py` (`dataset_lab`, `upload_csv`, `approve`) |
| Seed import batches | `test_import_api.py` fixtures `jade` (an empty workspace with the seed sources) and `approved` (the approved import batch) |
| Source canary data | `source_canary_seed.py` (the crawl), `marking_seed.py` (`plant_canary`, for the `test_marking_*` modules) |
| In-memory backups | `dataset_backup_fixture.py`, `dataset_backup_links.py` |
| Shared fixtures across modules | `pytest_plugins = [...]` or `from test_x import fixture  # noqa: F401` |

## CONVENTIONS
- `pytestmark = pytest.mark.anyio`; bound any wait that could hang with `anyio.fail_after`.
- Sentence-style names (`test_a_queued_test_is_cancelled_when_its_administrator_leaves`);
  Given/When/Then comments; `assert r.status_code == 200, r.text`.
- Seed people and access through `org_fixture` (it writes through `org_store`), never by
  inserting org rows. Seed records through `Database(settings)` +
  `save_workspace_with_ontology(..., Cause(...))`; close the database in `finally`. Bulk
  performance seeds use `generate_series`.
- Count SQL with `event.listen(Engine, "before_cursor_execute", ...)`.
- No `tests/__init__.py`: helpers import as top-level modules (`PYTHONPATH=src:tests:scripts`).
- `org_fixture.py` and other helpers are not test modules: they raise `RuntimeError`, not
  `assert`.
- The `marking` prefix of `marking_seed.py`, `test_marking_*.py` and `test_graph_tools_markings.py`
  is historical: these modules test data-source visibility.

## QUARANTINE
- `tests/quarantine.txt` lists tests left out while a wave rewrites them: a path (never
  collected) or a node id (skipped with "quarantined by task N"), each followed by
  `  # task N: reason`. `conftest.Quarantine` reads it; any other line stops pytest.

## SPECIAL SUITES
- `route_inventory.py`: every `/api` route needs a `(kind, reason)` row in the same change
  (`filtered | exempt-write | exempt-meta | exempt-admin | exempt-stream`);
  `test_route_inventory.py` checks every mounted route, pre-production-only routes included.
- `test_source_canary.py`: vic (T0004) crawls every `filtered` route and finds nothing of the
  `seed-canary` source (granted to T0001, T0005, T0006 only); a hidden id must answer like a
  random id. A new `filtered` route also needs a probe (`test_every_filtered_route_is_crawled`).
- `test_no_case_scope.py`: no case column, table or `case_id`/`caseId` key in the schema or in
  the code files of `src`, `tests` and `web/src`.
- Performance (wall-clock; run each alone with nothing else loading the machine):
  `test_reader_values_performance.py`, `test_type_change_performance.py`,
  `test_change_feed_performance.py`; `test_write_flatness.py` compares statement counts at 50
  and 2000 objects.
- Schema: the marker is `ontograph_schema` version 1 (`database.MARKER_VERSIONS`), changed in
  place while pre-release, so no test pins a migration number. `test_database_baseline.py` and
  `test_database_isolation.py` cover init, the marker and the refusals; `test_change_feed_schema.py`
  re-runs `database.initialize()` twice. Backup tests pin the payload `snapshot.version` (19-27,
  chosen by content); a new archive section moves them.
- Streams: ASGI clients buffer whole responses, so stream tests pass `max_seconds`/`max_events`
  and patch `change_routes.HEARTBEAT`; `trigger_engine.evaluate_triggers` runs the worker's
  trigger step directly. Feed/trigger helpers (`evaluate`, `status`, `firings`, `listen`, `feed`)
  are module-local in `test_trigger_engine.py`, `test_change_stream.py`, `test_change_feed.py`.
- Real Postgres errors: monkeypatch a call to run `DO $$ BEGIN RAISE EXCEPTION 'injected' USING
  ERRCODE = '<sqlstate>'; END $$` (`test_trigger_engine.py`, `raising`).
- Collection uses pytest's default `test_*.py` / `*_test.py`. `manual_*.py` and helpers match
  neither: `manual_ontograph_qa_server.py` is the QA server (`serve --mode empty|seed [--org]
  … <port>`, `drop <root>`, `revoke <root> <team> <source>`), run by hand on a free loopback
  port (QA uses 8077; it refuses the ports in its `REFUSED_PORTS`) with the scripted provider. Its helpers are `qa_graph.py`, `qa_summary_input.py`,
  `qa_scripted_provider.py`, `qa_markup_plugin.py` and `qa_profiles/`.
- No test may depend on another in its file.

## GOTCHAS
- `test_ontology_type_guard.py` reads triggers across all schemas: run it alone, never while QA
  servers or other test runs hold schemas. Drop leftover `test_ontograph_*` schemas from killed
  runs first.
- `Settings` reads `.env` and `.env.development` when present and `conftest` pins only what
  `settings` sets; `dataset_lab` mutates settings (both free-plan flags off).
- Never dispatch real inference: the co-pilot tests use scripted providers or patched
  connections.
