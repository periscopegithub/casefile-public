# scripts — pre-production operator kit (macOS)

## OVERVIEW
The macOS pre-production operator kit: Python tools that run the hosted pre-production stack (an
API and a console on fixed loopback ports, one worker, and an outbound cloudflared connector). No
daemon, no auto-restart. The hosted profile is off by default (README.md, Hosted mode); you need
your own manifests, Supabase and Vercel projects and tunnel to use it.

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Operator CLI (`preflight`, `serve`, `worker [--once]`, `health`, `init`, `seed`, `admin-add STAFF_ID --name NAME [--email EMAIL] [--team T0001]`, `backup DEST --quiesced`, `restore-verify SOURCE TARGET_MANIFEST`); first boot is `init` → `seed` → `admin-add` → `health` | `preproduction.py` |
| Supervise the four processes (`start` stays in the foreground / `stop` / `health CONFIG.json`) | `preproduction_control.py` |
| Port and config contract (the fixed API and console ports; the ports manifests refuse) | `preproduction_control_contract.py` |
| Manifests, runtime (Keychain), operations, access, release checks | `preproduction_*.py` |

## CONVENTIONS
- Run with the tested backend's Python, isolated and absolute: `"$BACKEND_PYTHON" -I
  "$OPERATOR_SCRIPTS/preproduction.py" <command> "$BACKEND_MANIFEST"`.
- Both CLIs are PEP 723 `uv run --script` files that re-exec under `-I` with a clean
  environment (`PATH=/usr/bin:/bin:/usr/sbin:/sbin`) and `umask 077`.
- Secrets live only in owner-only (0600), single-link files: the manifest's `database_url` and
  `preproduction_origin_secret`, and `tunnel_token_file` (passed as `--token-file`). Children
  get `stdin=DEVNULL`.
- The controller's `runtime_dir` must be separate from config, inputs, data, release and
  checkout; its socket path is at most 103 bytes.
- `grant` is retired (Ontograph has no case memberships): it exits 1 with "grant is retired:
  add users with admin-add, then set Team access in Admin" and reads nothing.
- `seed` runs `harbor.ontograph_seed_load.run_seed` and `admin-add` runs `harbor.cli.add_admin`
  (the function behind `harbor admin add`), both with the manifest's Settings, after a
  read-only `verify_schema`. `seed` refuses a non-empty graph and writes nothing; both say
  "Run init first" before `init`. The e-mail on `admin-add` is not a secret.
- `health` verifies the database schema (`Database.verify_schema`), then asks the listener.
- Tests are safe (synthetic fixtures, temp dirs, no database) but outside `testpaths`, so name
  the directory: `PYTHONPATH=src:tests:scripts uv run --frozen pytest scripts`.

## ANTI-PATTERNS
- Running `start`, `stop`, `init`, `seed`, `admin-add`, `backup`, `serve` or `worker` against a real
  manifest by accident or from a test: they act on that deployment, its database and Keychain.
  `init` with a new runtime migrates that database.
- Signalling persisted PIDs or process groups (children are matched by argv hash).
- Secrets on argv, in URLs, logs, `VITE_*` or the public build; children get a fixed clean
  environment (`ENVIRONMENT` plus `HOME`), never the caller's.
- Overwriting existing backups or destinations; backups need `--quiesced`.
- Routing a tunnel to a local development app or preview; tunnelling development mode.
