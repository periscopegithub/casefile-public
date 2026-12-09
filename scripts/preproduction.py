#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["pydantic>=2.13.4,<3", "pydantic-settings>=2.8,<3", "typer>=0.15,<1"]
# ///
# Run with the tested backend Python: .venv/bin/python -I scripts/preproduction.py --help
from __future__ import annotations

import os
import pwd
import sys
from pathlib import Path


def isolate() -> None:
    account = pwd.getpwuid(os.getuid())
    environment = {
        "HOME": account.pw_dir,
        "USER": account.pw_name,
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "en_US.UTF-8",
    }
    if not sys.flags.isolated:
        os.execve(  # noqa: S606 -- fixed Python executable, literal flags, and clean environment
            sys.executable,
            [
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                *sys.argv[1:],
            ],
            environment,
        )
    os.environ.clear()
    os.environ.update(environment)
    os.umask(0o077)


if __name__ == "__main__":
    isolate()
sys.path.insert(0, str(Path(__file__).resolve().parent))

import typer  # noqa: E402 -- import only after the process environment is isolated
from preproduction_manifest import PreflightError, load_manifest  # noqa: E402

app = typer.Typer(pretty_exceptions_enable=False, pretty_exceptions_show_locals=False)


@app.command("preflight")
def check(manifest: Path) -> None:
    from preproduction_runtime import preflight

    preflight(load_manifest(manifest))
    typer.echo(
        "Preflight passed. Unlock, database ownership and external rollout remain unverified."
    )


@app.command("serve")
def serve(manifest: Path) -> None:
    from preproduction_runtime import serve as start

    start(load_manifest(manifest))


@app.command("worker")
def worker(manifest: Path, once: bool = False) -> None:
    from preproduction_operations import worker as start

    start(load_manifest(manifest), once)


@app.command("health")
def health(manifest: Path) -> None:
    from preproduction_access import health as inspect

    inspect(load_manifest(manifest))
    typer.echo("Selected API is responding. AI readiness is not tested.")


@app.command(
    "grant",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def grant(ctx: typer.Context) -> None:
    """Retired: case memberships no longer exist in Ontograph."""
    from preproduction_access import GRANT_RETIRED

    raise PreflightError(GRANT_RETIRED)


@app.command("init")
def initialize(manifest: Path) -> None:
    from preproduction_operations import initialize as initialize_backend

    initialize_backend(load_manifest(manifest))
    typer.echo("Isolated database initialization completed.")


@app.command("seed")
def seed(manifest: Path) -> None:
    import preproduction_operations as operations

    typer.echo(operations.seed(load_manifest(manifest)))
    typer.echo("Seed loaded into the empty database; nothing else was changed.")


@app.command("admin-add")
def admin_add(
    manifest: Path,
    staff_id: str,
    name: str = typer.Option(..., "--name", help="Display name."),
    email: str | None = typer.Option(None, "--email", help="Sign-in e-mail (not a secret)."),
    team: str | None = typer.Option(None, "--team", help="Team id, such as T0001."),
) -> None:
    import preproduction_operations as operations

    typer.echo(
        operations.admin_add(load_manifest(manifest), staff_id, name=name, email=email, team=team)
    )


@app.command("backup")
def backup(manifest: Path, destination: Path, quiesced: bool = False) -> None:
    from preproduction_operations import backup as export

    export(load_manifest(manifest), destination, quiesced)
    typer.echo("Quiesced backup completed at the selected new destination.")


@app.command("restore-verify")
def restore_verify(manifest: Path, source: Path, target_manifest: Path) -> None:
    from preproduction_operations import restore_verify as restore

    restore(load_manifest(manifest), load_manifest(target_manifest), source)
    typer.echo(
        "Restore completed in the separate target. Reconnect/test and review restored access."
    )


if __name__ == "__main__":
    try:
        app()
    except Exception as exc:  # noqa: BLE001 -- redact errors at the operator CLI boundary
        typer.echo(
            exc.reason
            if isinstance(exc, PreflightError)
            else "Preproduction command failed; check manifest, release and runtime prerequisites.",
            err=True,
        )
        raise SystemExit(1) from None
