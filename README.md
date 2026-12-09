# Casefile (Ontograph)

Ontograph is a local-first, evidence-cited investigation workspace on one shared graph. It is a
proof of concept on synthetic data, **not a release-ready law-enforcement system**.

- **One shared graph.** Every Team works on the same entities, links and source documents.
- **Value-by-value access.** Every stored value carries one data source. A reader sees a value only
  when her Team reads its source; hidden values are absent everywhere, with no placeholder or count.
  [ACCESS_MODEL.md](ACCESS_MODEL.md) explains Teams, sources, approvals and visibility.
- **Reviewed changes.** Every change to the graph is a proposal that an eligible approver reviews.
  An approved change is stamped with the proposer's Team as its source. The one exception is the
  operator command `harbor seed` on an empty database.
- **A co-pilot in the right pane.** It answers with citations, knows the screen you are on (the view
  context) and offers next steps that run only when you click them.
- **Desktop only, dark theme only.** The window must be at least 1280 × 720 pixels; a smaller window
  shows "Ontograph needs a desktop browser window at least 1280 × 720 pixels. Widen this window to
  continue."

The repository and the Python distribution are named `casefile`; the app calls itself Ontograph.
The Python package and CLI are `harbor`, and settings use the `HARBOR_` prefix.
[CHANGELOG.md](CHANGELOG.md) lists the releases.

## What runs

FastAPI with async SQLAlchemy on Postgres 17 (pgvector), a separate worker process, and a React 19
single-page app. The routes (`web/src/router/routes.ts`):

| Screen | Route |
|---|---|
| Dashboard | `/` |
| Entities, Entity 360, Compare | `/entities`, `/entities/:typeId/:objectId`, `/entities/compare` |
| Graph | `/graph` |
| Review | `/review` |
| Sources, Source document | `/sources`, `/sources/:evidenceId` |
| Data | `/data` |
| Summaries & dashboards | `/insights` |
| Hypotheses | `/hypotheses` |
| Automation | `/automation` |
| Schema | `/schema` |
| Org chart, Users, Team setup (system admins) | `/admin/org`, `/admin/users`, `/admin/teams/:teamId` |
| Organisation AI (AI administrators) | `/settings/ai` |

Cmd/Ctrl+K opens the command palette and Cmd/Ctrl+J opens or closes the co-pilot pane. The web app
is described in [web/AGENTS.md](web/AGENTS.md) and its design rules in [web/DESIGN.md](web/DESIGN.md).

## Requirements

- Docker (for Postgres 17 with pgvector; `compose.yaml`)
- `uv`, with Python 3.11 to 3.13 (`pyproject.toml`)
- Node 22 or later and pnpm 10.32.1 (`web/package.json`)
- Playwright Chromium for the browser tests (`pnpm --dir web exec playwright install chromium`)

`semantica` 0.7.0 comes from PyPI through `uv.lock`.

## Setup

Run every command from the repository root.

```sh
uv sync --frozen
docker compose up -d db          # Postgres on 127.0.0.1:55432, user harbor
```

Settings come from `HARBOR_*` environment variables, or from a `.env` file in this folder that you
keep private (`src/harbor/config.py`). `.env.example` lists the names. The ones you need for a
local workspace:

| Setting | Meaning |
|---|---|
| `HARBOR_DATABASE_URL` | default `postgresql+asyncpg://harbor:harbor@127.0.0.1:55432/ontograph` |
| `HARBOR_AUTH_MODE=development` | local sign-in with tokens (the default, `supabase`, signs in by Supabase) |
| `HARBOR_DEVELOPMENT_TOKEN` | the output of `uv run --frozen harbor token`; it signs in as `local-developer` |
| `HARBOR_DEVELOPMENT_USERS` | optional JSON object of staff id → token, each token at least 32 printable characters |
| `HARBOR_WEB_DIR` | the built web app to serve (default `web/dist`) |

Then create the database and load the seed:

```sh
uv run --frozen harbor init --create-database
uv run --frozen harbor seed
```

- `init --create-database` creates the configured database first, but only when its name matches
  `^ontograph(_[a-z0-9][a-z0-9_]{0,39})?$`; any other name gets "Refusing to create database
  <name>". `init` then creates the schema, the root Team T0001 "Head office Global Global" and, in
  development mode, `local-developer` as an active system admin in T0001.
- `init` refuses a schema it did not make: "This database schema holds tables Ontograph didn't
  create: see README, Setup.", a schema of the earlier Casefile app ("This database schema holds
  Casefile data. Ontograph needs its own database: see README, Setup."), or "This schema was
  created by an earlier overhaul build; drop it and run harbor init again." Point
  `HARBOR_DATABASE_URL` at a new `ontograph` database.
- `seed` loads the synthetic seed graph (`src/harbor/data/ontograph-seed/`) into an empty database
  only. Otherwise it exits 2 with "harbor seed needs an empty database; nothing was written." It
  registers the 15 seed data sources (7 agencies, 7 text categories and "Ontograph seed"), grants
  nothing, and prints `objects 165, links 200, values 407 sourced, evidence 815, sources 15`. The
  seed is the one write that skips review.

Grant access before anyone can read the seed: a Team reads only its own Team source until a system
admin ticks more sources on **Team setup**. "Ontograph seed" reads nothing unless the Team reads
every seed source. On a fresh database, a reviewed seed import (Data → Imports) is visible only to
readers of all 15 seed sources, so grant them before the import is reviewed.

To add a system admin from the shell (for example for Supabase sign-in):

```sh
uv run --frozen harbor admin add <staff id> --name <name> [--email <e-mail>] [--team <Team id>]
```

It creates the user as an active system admin, or updates her, and prints "Created system admin
<id>.", "Updated system admin <id>." or "System admin <id> is already up to date.". It exits 2 with
"Staff ids use letters, digits, dot, underscore or hyphen (up to 40).", with "Run harbor init
first", or with the org rule's own sentence (for example "That Team doesn't exist.").

## Run

Build the web app into a new folder and serve it:

```sh
pnpm --dir web install --frozen-lockfile
pnpm --dir web build -- --outDir <new directory outside web>   # never writes web/dist
HARBOR_WEB_DIR=<that directory> uv run --frozen harbor serve --port <free port>
uv run --frozen harbor worker                                  # in a second terminal
```

- `serve` listens on 127.0.0.1:8010 unless you pass `--host` or `--port`.
- `serve` answers every non-API path with `index.html`, so deep links work after a reload
  (`tests/test_spa_fallback.py`).
- `serve` and `worker` start offline: they turn off the paid-provider confirmations whatever the
  settings say. `--no-offline` keeps them. `--personal-ai` turns on Organisation AI; it needs
  development sign-in and a loopback listener.

`compose.yaml` also defines `api` and `worker` services built from `Dockerfile`. They read a
`.env` file, and the `api` service publishes 127.0.0.1:8010.

### Signing in

- **Development mode:** enter the development token (`local-developer`) or one of the
  `HARBOR_DEVELOPMENT_USERS` tokens. The token lives in browser memory, so a reload or a new tab asks
  again. Development sign-in works on loopback only.
- **Supabase mode:** the user is found by her verified e-mail, matched to the user's sign-in e-mail.
- An unknown or inactive user gets 403 "Your account isn't set up in Ontograph. Ask a system
  admin." An active user without a Team gets 403 "Ask a system admin to assign you to a Team." for
  everything except `/api/session` (and `/api/admin/*` if she is a system admin).

## Using Ontograph

- **Dashboard:** counts per entity type, links and "Awaiting my approval", all as the reader sees
  them.
- **Entities:** one tab per type; sort by a column, search, open the floating card, select
  2 to 10 entities and **Compare** them. Sorting and search use only the values the reader can see.
- **Entity 360:** properties with their source, source date and security level, relationships and
  a timeline. **Propose change** and **Add relationship** open forms that send a proposal; a proof
  (one cited document and quote) is optional.
- **Graph:** open it with `?seed=<ids>`, double-click an entity to expand it, shift-click two
  entities for **Find shortest path** or **Propose link…**, save and load views, and see approved
  changes arrive live.
- **Review:** the tabs Awaiting my approval, My proposals, All visible, Tasks, Notes and Activity
  log. An approve control you can't use is disabled, and its tooltip gives the server's reason.
- **Sources:** source documents the reader can read. `GET /api/sources?q=` lists title matches
  first, then content matches: a title is matched as a substring (an unindexed scan) and content by
  full-text search.
- **Data:** datasets, pipelines, quality policies and imports. Four read-only routes tell the screen
  what the reader may do: `GET /api/datasets/{dataset_id}/revisions/{revision_id}/approval`,
  `GET /api/datasets/{dataset_id}/quality-policies/{version}/approval`,
  `GET /api/imports/{batch_id}/approval` and `GET /api/imports/state`. The Imports tab shows the
  reviewed seed-import flow only while the graph is empty; otherwise it says "The graph already
  holds data; imports need an empty graph."
- **Summaries & dashboards, Automation, Schema:** three read-only routes answer whether the reader
  may activate or publish: `GET /api/triggers/{trigger_id}/versions/{version}/approval`,
  `GET /api/action-types/{action_id}/versions/{version}/approval` and
  `GET /api/summaries/{summary_id}/runs/{run_id}/approval`. A shared dashboard's graph panel has
  **Open in Graph**, which opens `/graph?seed=<the panel's first 10 entity ids>`.
- **Hypotheses:** a read-only list.
- **Admin screens** (system admins): the org chart (add a child Team, edit, move, remove), users
  (add, edit, deactivate) and Team setup (tick sources; **Replicate parent** or **Replicate all
  children**). A replicate shows a was/now dialog and saves only on **Confirm**; when nothing would
  change it says "No changes — the selection already matches."
- **Co-pilot:** choose **Search evidence** (no model) or **Ask AI** (Organisation AI, set up by an
  AI administrator on `/settings/ai`). Each answer cites its sources and shows "Asked from" with the
  view it was asked on. Suggestion chips and next steps come from the server; a next step runs only
  when you click it, and a propose step opens a prefilled form that you submit yourself.
  Assistant plugins and profiles are described in [PLUGINS.md](PLUGINS.md).

### Admin API

Every route of `src/harbor/admin_routes.py` is for system admins only; anyone else gets 403 "System
admins only.":

| Route | Does |
|---|---|
| `GET /api/admin/org` | the Team tree |
| `POST /api/admin/teams`, `PATCH /api/admin/teams/{team_id}`, `DELETE /api/admin/teams/{team_id}` | add, edit or move, and remove (soft) a Team |
| `GET /api/admin/users`, `POST /api/admin/users`, `PATCH /api/admin/users/{staff_id}` | list, add and edit users |
| `GET /api/admin/teams/{team_id}/access`, `PUT /api/admin/teams/{team_id}/access` | read and save a Team's sources |
| `POST /api/admin/teams/{team_id}/access/replicate` | the was/now preview (`{"mode": "parent"}` or `{"mode": "children"}`) |
| `GET /api/admin/teams/{team_id}/warnings` | approval warnings for Team setup |

Edits, removals and access saves carry the version they read. A concurrent change answers 409
"Someone changed this Team; reload.", "Someone changed this user; reload." or "Someone changed this
Team's access; reload.". An unknown or malformed Team id answers 404 "That Team doesn't exist."; an
encoded slash in a path id gets the framework's plain 404. There is no route that reads the admin
events.

## QA server

`tests/manual_ontograph_qa_server.py` runs an isolated workspace on its own throwaway database
`ontograph_qa_<hex>`, with fresh development tokens and the scripted provider (no inference):

```sh
PYTHONPATH=src:tests uv run --frozen python tests/manual_ontograph_qa_server.py serve \
  --mode empty|seed [--org] [--web-dir <isolated build>] [--fixture F] [--summary-input] \
  [--patch P] [--worker/--no-worker] <port>
PYTHONPATH=src:tests uv run --frozen python tests/manual_ontograph_qa_server.py drop <root>
PYTHONPATH=src:tests uv run --frozen python tests/manual_ontograph_qa_server.py revoke <root> <team> <source>
```

- It listens on a loopback port and refuses the ports in its `REFUSED_PORTS` and the `web/dist`
  folder. `--org` builds the standard test org (ACCESS_MODEL.md, "The standard test org"). It
  prints `Tokens: <root>/tokens.json` and `Database: ontograph_qa_<hex>`; `drop <root>` drops that
  database and removes the root.
- It turns on QA mode (the `qa_mode` setting, `HARBOR_QA_MODE`). QA mode is refused outside
  development sign-in on a local deployment ("QA mode needs development sign-in on a local
  deployment"). The graph test hook loads only with `?qa=1` in the URL and `qa: true` from
  `/api/config`.
- `pnpm --dir web dev` proxies `/api` to `127.0.0.1:8077`, the port QA uses.

## Tests

The backend suite needs the database and takes 30 to 60 minutes; vitest needs Playwright Chromium
once (`pnpm --dir web exec playwright install chromium`).

```sh
uv run --frozen ruff check src tests scripts && uv run --frozen ruff format --check src tests scripts
uv run --frozen basedpyright                                   # src/harbor only
PYTHONPATH=src:tests:scripts uv run --frozen pytest -q -p no:cacheprovider   # tests/ + src/harbor/assistant/tool_plugins
PYTHONPATH=src:tests:scripts uv run --frozen pytest scripts    # the operator-kit tests; testpaths omit them
pnpm --dir web exec tsc --noEmit && pnpm --dir web exec vitest run
pnpm --dir web exec vitest run -c scripts/preproduction-test.config.mjs   # the hosted-mode web scripts
pnpm --dir web build -- --outDir <new directory outside web>
```

- Tests run only in the `ontograph_test` database, one schema per test ([tests/AGENTS.md](tests/AGENTS.md)).
- Run these alone, with nothing else loading the machine or holding schemas:
  `tests/test_reader_values_performance.py` (the 2,000-object performance test),
  `tests/test_type_change_performance.py`, `tests/test_change_feed_performance.py` and
  `tests/test_ontology_type_guard.py`.
- Assistant cards drift check: `node web/scripts/assistant-cards.mjs` must leave
  `git status --porcelain` unchanged; `web/scripts/assistant-cards-drift.test.mjs` runs inside vitest.

## Backup and restore

```sh
uv run --frozen harbor backup <new file>
uv run --frozen harbor restore <file>
```

- `backup` refuses an existing file ("Backup destination already exists") and active jobs ("Finish
  or cancel jobs and stop the worker before backup"). The archive is an envelope of version 2 with
  a SHA-256 checksum; it holds the workspace, the original source bytes, and the org: Teams, users,
  grants, admin events and data sources.
- `restore` works only into an empty database ("Restore requires an empty database; existing data
  was not changed"), so do not run `init` first, and use a new `HARBOR_DATA_DIR`.
- It refuses "This archive is not an Ontograph backup." and an archive whose org or sources do not
  hold together: "Backup Teams must form one tree under an active root", "Backup users need
  distinct, well-formed staff ids and e-mails", "Backup grants must name backed-up Teams and data
  sources", "Backup data sources must be distinct and well formed" and "A backed-up value names a
  data source the backup does not hold".
- There is no reset command.

## Hosted mode

The code also holds a hosted pre-production profile: the `preproduction_*` modules in
`src/harbor`, the macOS operator kit in `scripts/` and the `web/scripts/preproduction-*` build
tools. It is off by default (`deployment_profile` is `local`). To use it you need your own
Supabase project, Vercel project and tunnel; this repository holds no deployment of its own.

## More documentation

| Topic | File |
|---|---|
| Teams, sources, approvals, visibility | [ACCESS_MODEL.md](ACCESS_MODEL.md) |
| Assistant plugins and profiles | [PLUGINS.md](PLUGINS.md) |
| Backend layout | [src/harbor/AGENTS.md](src/harbor/AGENTS.md), [src/harbor/assistant/AGENTS.md](src/harbor/assistant/AGENTS.md) |
| Tests | [tests/AGENTS.md](tests/AGENTS.md) |
| Operator kit | [scripts/AGENTS.md](scripts/AGENTS.md) |
| Web app | [web/AGENTS.md](web/AGENTS.md), [web/DESIGN.md](web/DESIGN.md), [web/src/assistant/AGENTS.md](web/src/assistant/AGENTS.md), [web/scripts/AGENTS.md](web/scripts/AGENTS.md) |
| Agent guide | [AGENTS.md](AGENTS.md) |
| Changes | [CHANGELOG.md](CHANGELOG.md) |

## Licence

MIT: see [LICENSE](LICENSE). The seed in `src/harbor/data/ontograph-seed/` has its own MIT licence
(`src/harbor/data/ontograph-seed/LICENSE`).
