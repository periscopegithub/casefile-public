# PROJECT KNOWLEDGE BASE

## OVERVIEW
Ontograph (Python package `harbor`, CLI `harbor`): one shared, evidence-cited graph workspace where
every value carries one data source and each Team reads only the sources it is granted. FastAPI +
async SQLAlchemy + Postgres 17 (pgvector) backend in `src/harbor`; React 19 + Vite + Tailwind 4 +
zod + react-force-graph-2d web app in `web/`, desktop only and dark only. Every graph write is a
reviewed proposal, except the operator command `harbor seed` on an empty database.
A hosted pre-production profile exists in the code and is off by default (README.md, Hosted mode).

## STRUCTURE
```
casefile-public/
├── src/harbor/        # backend; flat, families by filename prefix (own AGENTS.md)
│   ├── assistant/     # the read-only cited co-pilot, plugin profiles (own AGENTS.md)
│   └── data/ontograph-seed/  # the seed source file (byte-identical, SHA-256 pinned)
├── tests/             # pytest in the ontograph_test database, one schema per test (own AGENTS.md)
├── web/               # SPA (own AGENTS.md; design rules in web/DESIGN.md)
│   ├── src/assistant/ # answer, citation and tool-card renderers (own AGENTS.md)
│   └── scripts/       # build, card and pre-production tooling (own AGENTS.md)
├── scripts/           # macOS pre-production operator kit (own AGENTS.md)
├── ACCESS_MODEL.md    # Teams, sources, approvals, visibility in plain words
└── compose.yaml, Dockerfile  # db + app; Docker build context is the repo root (`.`)
```

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Releases | `CHANGELOG.md` |
| Run, seed, QA server, backup, restore, tests | `README.md` |
| Teams, data sources, approvals, visibility | `ACCESS_MODEL.md` |
| Assistant plugins and profiles | `PLUGINS.md` |
| Web design rules | `web/DESIGN.md` |
| Pre-production operator kit | `scripts/AGENTS.md` |

## COMMANDS
```sh
docker compose up -d db                              # Postgres on 127.0.0.1:55432 (user harbor)
uv run --frozen harbor init --create-database        # database `ontograph`, root Team T0001
uv run --frozen harbor seed                          # empty database only; no review
uv run --frozen harbor admin add <staff id> --name <name> [--email <e-mail>] [--team <Team id>]
uv run --frozen harbor token                         # a development token
pnpm --dir web build -- --outDir <new directory outside web>   # never writes web/dist
HARBOR_WEB_DIR=<that directory> uv run --frozen harbor serve --port <free port>
uv run --frozen harbor worker                        # separate process; offline by default
PYTHONPATH=src:tests uv run --frozen python tests/manual_ontograph_qa_server.py serve --mode seed --org --web-dir <build> 8077
uv run --frozen ruff check src tests scripts && uv run --frozen ruff format --check src tests scripts
uv run --frozen basedpyright                         # src/harbor only
PYTHONPATH=src:tests:scripts uv run --frozen pytest -q -p no:cacheprovider   # tests/ + src/harbor/assistant/tool_plugins; 30-65 min
PYTHONPATH=src:tests:scripts uv run --frozen pytest scripts   # operator-kit tests; testpaths omit them
pnpm --dir web exec tsc --noEmit && pnpm --dir web exec vitest run <files>   # no file argument runs the whole suite
pnpm --dir web exec vitest run -c scripts/preproduction-test.config.mjs   # pre-production web scripts
```
Other CLI commands (`src/harbor/cli.py`): `token`, `admin add`, `seed`, `backup DEST` (new file,
no active jobs), `restore SRC` (empty database only; not after `init`), `assistant plugins|prompt`.
Local auth: `HARBOR_AUTH_MODE=development` plus a `harbor token` value, set by the user in their own
`.env` (never write or read it). The `scripts/` kit runs `init` → `seed` → `admin-add` →
`health`; `grant` is retired.

## CONVENTIONS
- Use `uv run --frozen` against `uv.lock`; `semantica` 0.7.0 comes from PyPI.
- Ruff: py311, line length 100, rules `E,F,I,UP,B,S`; every `noqa` names its code and a reason.
- Schema: one baseline marked in `ontograph_schema` version 1 (`database.MARKER_VERSIONS`), changed
  in place while pre-release (no numbered migrations); tables a later baseline dropped are in
  `database.RETIRED_TABLES`, and a schema still holding one is refused. Backups are an envelope of
  version 2 (`maintenance_contracts.Envelope`).
- New contract fields stay out of dumps while at their default (`exclude_if`), so stored payloads,
  digests and hashes stay byte-identical.
- Every stored value carries exactly one data-source id. An approved user change carries the
  proposer's Team id; seed values carry their seed source. Write causes come from `stamping`.
- Approvals follow `org_rules.approval_decision` (rules H, G, F) on every approval path, through
  `approval.py`; nobody approves her own change.
- The one write without review: operator `harbor seed`, on an empty database only.
- Record each feature as a bullet in `CHANGELOG.md`, under a `## <version> — YYYY-MM-DD` entry.

## ANTI-PATTERNS (THIS PROJECT)
- Never bypass review: no direct graph edits. Only `automatic` task-only action types auto-approve,
  approved by the reserved actor `automatic`. The one exception: operator `harbor seed`.
- Never query objects, links, candidates, evidence or uploads without a `Visibility` from
  `source_policy.visibility_for`; a hidden id must answer byte for byte like an unknown one, and
  every new route needs a `tests/route_inventory.py` row (and a canary probe if `filtered`).
- Never write derived rows (`ontology_violations`, object primaries and the `pinned` column)
  outside their engines; never UPDATE immutable rows (type versions, history, action-type and
  trigger versions and activations).
- Never dispatch real inference in tests or QA; use the scripted providers.
- Never read `.env` files or Keychain items; never `docker compose down -v`; never write
  `web/dist`.
- Never accept an actor id, role, Team id or source id from the client.
- No layout below 1280 px and no light theme.

## NOTES
- `tests/test_ontology_type_guard.py` reads triggers across all schemas: run it alone.
- Performance tests (`tests/test_reader_values_performance.py`, `test_type_change_performance.py`,
  `test_change_feed_performance.py`) are wall-clock bounds: run each alone.

# Visual testing

Screenshot-based visual testing runs only against isolated previews or QA servers, never by
changing a running deployment.
