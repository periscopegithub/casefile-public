import json
import re
import secrets
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Final, cast

import anyio
import typer
import uvicorn
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from harbor import org_store, stamping
from harbor.assistant.runtime import Assistant, load_assistant, profile_layers
from harbor.assistant.seams import PROMPT
from harbor.config import Settings, connected_database
from harbor.database import WORKSPACE_ID, Database, ForeignSchema, WorkspaceMetaRow
from harbor.main import create_app
from harbor.ontograph_seed_load import SeedRefused, run_seed
from harbor.ontology_contracts import OntologySnapshot
from harbor.org_rows import TeamRow
from harbor.org_rules import STAFF_ID
from harbor.plugins import PluginError
from harbor.schemas import Workspace, WorkspaceMeta
from harbor.store import save_workspace_with_ontology
from harbor.worker import run_worker

app = typer.Typer(
    help="Ontograph: one shared, evidence-cited graph workspace",
    pretty_exceptions_show_locals=False,
)
CREATABLE_DATABASE: Final = re.compile(r"ontograph(_[a-z0-9][a-z0-9_]{0,39})?")


def verified(settings: Settings) -> Settings:
    async def verify() -> None:
        database = Database(settings)
        try:
            await database.verify_schema()
        finally:
            await database.close()

    try:
        anyio.run(verify)
    except ForeignSchema as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    return settings


async def database_names(connection: AsyncConnection) -> list[str]:
    return list(await connection.scalars(text("SELECT datname FROM pg_database ORDER BY 1")))


async def ensure_database(settings: Settings, name: str) -> None:
    engine = create_async_engine(settings.maintenance_database_url)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            before = await database_names(connection)
            typer.echo(f"Databases before: {', '.join(before)}")
            if name in before:
                typer.echo(f"Database {name} already exists and was left as it is.")
            else:
                await connection.execute(text(f'CREATE DATABASE "{name}"'))
                typer.echo(f"Created database {name}.")
            typer.echo(f"Databases after: {', '.join(await database_names(connection))}")
    finally:
        await engine.dispose()


async def initialize(settings: Settings) -> None:
    database = Database(settings)
    try:
        await database.initialize()
        async with database.sessions.begin() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(current_schema()))"))
            await org_store.bootstrap(session)
            if await session.get(WorkspaceMetaRow, WORKSPACE_ID) is None:
                await save_workspace_with_ontology(
                    session,
                    Workspace(
                        meta=WorkspaceMeta(title="Ontograph"),
                        ontology=OntologySnapshot(
                            object_types=[], link_types=[], objects=[], assertions=[], links=[]
                        ),
                    ),
                    stamping.setup_cause(),
                )
            if settings.auth_mode == "development":
                await org_store.ensure_local_developer(session)
    finally:
        await database.close()


assistant_cli = typer.Typer(help="Inspect the assistant's plugin composition.")
app.add_typer(assistant_cli, name="assistant")
PatchOption = Annotated[
    list[Path] | None,
    typer.Option("--patch", help="Profile patch or overlay files, applied in order."),
]


ProfileOption = Annotated[
    str | None, typer.Option("--profile", help="Built-in base profile (default: settings).")
]


def composed(patches: list[Path] | None, profile: str | None = None) -> Assistant:
    settings = Settings()
    layers = tuple(str(path.resolve()) for path in patches) if patches else profile_layers(settings)
    try:
        return load_assistant(layers, profile or settings.assistant_profile)
    except PluginError as exc:
        typer.echo(f"Assistant profile rejected: {exc}", err=True)
        raise typer.Exit(2) from None


@assistant_cli.command("plugins")
def assistant_plugins(
    patch: PatchOption = None,
    profile: ProfileOption = None,
    dump: Annotated[bool, typer.Option("--dump", help="Print the full tree as JSON.")] = False,
) -> None:
    description = composed(patch, profile).describe()
    if dump:
        typer.echo(json.dumps(description, indent=2))
        return
    typer.echo(f"profile {description['profile']} · prompt {description['prompt_version']}")
    typer.echo(f"layers: {', '.join(cast(list[str], description['sources']))}")
    typer.echo(f"modes: {', '.join(cast(list[str], description['modes']))}")
    for index, entry in enumerate(cast(list[dict[str, Any]], description["plugins"]), 1):
        flag = "mandatory" if entry["mandatory"] else "optional"
        typer.echo(
            f"{index:>2}. {entry['id']:<29} {entry['plugin']:<36} {entry['role']:<8} {flag:<9} "
            f"provides: {', '.join(entry['services']) or '-'}; "
            f"needs: {', '.join(entry['requires']) or '-'}"
        )
    disabled = cast(list[str], description["disabled"])
    typer.echo(f"disabled: {', '.join(disabled) or '(none)'}")


@assistant_cli.command("prompt")
def assistant_prompt(
    patch: PatchOption = None, profile: ProfileOption = None, sections: bool = False
) -> None:
    assistant = composed(patch, profile)
    typer.echo(f"prompt_version: {assistant.prompt_version}")
    typer.echo(f"instructions_sha256: {assistant.prompt_sha256}")
    typer.echo(f"instructions_with_schema_sha256: {assistant.system_prompt_sha256}")
    if sections:
        for order, owner, text in assistant.ctx.get(PROMPT).sections():
            typer.echo(f"--- {order} {owner} ({len(text)} chars)")
            typer.echo(text)
        return
    typer.echo(assistant.instructions)


@app.command()
def init(
    create_database: Annotated[
        bool,
        typer.Option(
            "--create-database",
            help="First create the configured database if it is missing (ontograph names only).",
        ),
    ] = False,
) -> None:
    settings = Settings()
    if create_database:
        name = connected_database(settings.database_url)
        if not CREATABLE_DATABASE.fullmatch(name):
            typer.echo(f"Refusing to create database {name}", err=True)
            raise typer.Exit(2)
        anyio.run(ensure_database, settings, name)
    anyio.run(initialize, verified(settings))
    typer.echo("Database initialized.")


@app.command()
def serve(
    host: str = "127.0.0.1", port: int = 8010, offline: bool = True, personal_ai: bool = False
) -> None:
    settings = demo_settings(offline, personal_ai=personal_ai)
    if personal_ai and host != "127.0.0.1":
        raise typer.BadParameter("Organisation AI requires a loopback listener")
    if settings.auth_mode == "development" and host != "127.0.0.1":
        raise typer.BadParameter("Development authentication requires a loopback listener")
    verified(settings)
    composed(None)
    uvicorn.run(create_app(settings), host=host, port=port, proxy_headers=False, access_log=False)


@app.command()
def worker(once: bool = False, offline: bool = True, personal_ai: bool = False) -> None:
    settings = verified(demo_settings(offline, personal_ai=personal_ai))
    composed(None)

    async def execute() -> None:
        await run_worker(settings, once=once)

    anyio.run(execute)


def demo_settings(offline: bool = True, *, personal_ai: bool = False) -> Settings:
    settings = Settings()
    configured = (
        settings.model_copy(
            update={
                "cloudflare_free_plan_confirmed": False,
                "nvidia_free_plan_confirmed": False,
            }
        )
        if offline
        else settings
    )
    if personal_ai:
        if settings.auth_mode != "development":
            raise typer.BadParameter("Organisation AI requires local development authentication")
        configured = configured.model_copy(
            update={
                "cloudflare_free_plan_confirmed": False,
                "nvidia_free_plan_confirmed": False,
            }
        )
    return configured.model_copy(update={"personal_ai_enabled": personal_ai})


@app.command()
def token() -> None:
    typer.echo(secrets.token_urlsafe(32))


admin_cli = typer.Typer(help="Maintain system admins.")
app.add_typer(admin_cli, name="admin")


async def add_admin(
    settings: Settings,
    staff_id: str,
    *,
    name: str,
    email: str | None = None,
    team: str | None = None,
) -> str | None:
    """Create or update one active system admin; None means the database is not initialized."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            if not await session.scalar(text("SELECT to_regclass('teams') IS NOT NULL")):
                return None
            if await session.get(WorkspaceMetaRow, WORKSPACE_ID) is None:
                return None
            if await session.scalar(select(TeamRow.id).where(TeamRow.parent_id.is_(None))) is None:
                return None
            found = await org_store.find_user(session, staff_id)
            if found is None:
                await org_store.create_user(
                    session,
                    "operator",
                    staff_id=staff_id,
                    display_name=name,
                    sign_in_email=email,
                    team_id=team,
                    is_admin=True,
                    active=True,
                )
                return f"Created system admin {staff_id}."
            updated = await org_store.update_user(
                session,
                "operator",
                found.staff_id,
                expected_version=found.version,
                display_name=name,
                sign_in_email=org_store.KEEP if email is None else email,
                team_id=org_store.KEEP if team is None else team,
                is_admin=True,
                active=True,
            )
            if updated.version == found.version:
                return f"System admin {found.staff_id} is already up to date."
            return f"Updated system admin {found.staff_id}."
    finally:
        await database.close()


@admin_cli.command("add")
def admin_add(
    staff_id: Annotated[str, typer.Argument(help="The admin's staff id.")],
    name: Annotated[str, typer.Option("--name", help="Display name.")],
    email: Annotated[str | None, typer.Option("--email", help="Sign-in e-mail.")] = None,
    team: Annotated[str | None, typer.Option("--team", help="Team id, such as T0001.")] = None,
) -> None:
    if not STAFF_ID.fullmatch(staff_id):
        typer.echo(org_store.STAFF_ID_FORMAT, err=True)
        raise typer.Exit(2)
    settings = verified(Settings())
    try:
        message = anyio.run(
            partial(add_admin, settings, staff_id, name=name, email=email, team=team)
        )
    except org_store.OrgError as exc:
        typer.echo(exc.detail, err=True)
        raise typer.Exit(2) from None
    if message is None:
        typer.echo("Run harbor init first", err=True)
        raise typer.Exit(2)
    typer.echo(message)


@app.command()
def seed() -> None:
    """Load old Ontograph's seed graph into an empty database (operator setup, no review)."""
    settings = verified(Settings())
    try:
        counts = anyio.run(run_seed, settings)
    except SeedRefused as exc:
        typer.echo(exc.detail, err=True)
        raise typer.Exit(2) from None
    typer.echo(counts.line())


@app.command()
def backup(destination: Path) -> None:
    from harbor.maintenance import MaintenanceError, export_backup

    settings = verified(Settings())
    try:
        anyio.run(export_backup, settings, destination)
    except MaintenanceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None


@app.command()
def restore(source: Path) -> None:
    from harbor.maintenance import MaintenanceError, import_backup

    settings = verified(Settings())
    try:
        anyio.run(import_backup, settings, source)
    except MaintenanceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None


if __name__ == "__main__":
    app()
