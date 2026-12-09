import json
import re
import secrets
import shutil
import socket
import tempfile
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Final
from uuid import uuid4

import anyio
import org_fixture
import typer
import uvicorn
from pydantic import SecretStr
from qa_graph import load_qa_fixtures
from qa_summary_input import prepare_summary_input
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from harbor import ontograph_seed_load, org_store
from harbor.assistant.runtime import assistant_for
from harbor.cli import initialize
from harbor.config import QUERY_DATABASE_KEYS, Settings, connected_database
from harbor.database import Database
from harbor.main import create_app
from harbor.org_rules import UNKNOWN_TEAM
from harbor.worker import run_worker

app = typer.Typer(help="Isolated Ontograph QA server on its own throwaway database.")
TESTS: Final = Path(__file__).resolve().parent
LIVE_WEB: Final = TESTS.parent / "web" / "dist"
SCRIPTED: Final = TESTS / "qa_profiles" / "scripted.yml"
ROOTS: Final = Path(tempfile.gettempdir()) / "ontograph-qa"
MARKER: Final = "ontograph-qa-server.json"
TOKENS: Final = "tokens.json"
DATABASE: Final = re.compile(r"ontograph_qa_[0-9a-f]{32}")
REFUSED_PORTS: Final = frozenset({8010, 8030, 8031, 60206})


class Mode(StrEnum):
    empty = "empty"
    seed = "seed"


def write_private(path: Path, value: object) -> None:
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def env_settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]  # pydantic-settings init option


def maintenance_url() -> str:
    return env_settings().maintenance_database_url


def qa_database_url(name: str) -> str:
    server = make_url(env_settings().database_url)
    url = server.difference_update_query(QUERY_DATABASE_KEYS).set(database=name)
    if connected_database(url) != name:
        raise typer.BadParameter(f"The QA server connects only to {name}")
    return url.render_as_string(hide_password=False)


def qa_settings(
    root: Path, name: str, tokens: dict[str, str], web_dir: Path | None, patch: Path
) -> Settings:
    return env_settings(
        database_url=qa_database_url(name),
        database_schema="public",
        data_dir=root / "data",
        web_dir=web_dir.resolve() if web_dir else root / "no-web",
        auth_mode="development",
        development_token=SecretStr(tokens["local-developer"]),
        development_users={
            sid: SecretStr(token) for sid, token in tokens.items() if sid != "local-developer"
        },
        personal_ai_enabled=True,
        personal_owner_id="local-developer",
        ai_admin_ids="",
        assistant_profile_patch=patch,
        assistant_profile_overlay=None,
        cloudflare_free_plan_confirmed=False,
        nvidia_free_plan_confirmed=False,
        deployment_profile="local",
        qa_mode=True,
    )


async def create_database(name: str) -> None:
    if not DATABASE.fullmatch(name):
        raise typer.BadParameter(f"Refusing to create database {name}")
    engine = create_async_engine(maintenance_url(), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE template0'))
    finally:
        await engine.dispose()


async def prepare(
    settings: Settings, mode: Mode, *, org: bool, fixtures: list[Path], summary_input: bool
) -> None:
    await initialize(settings)
    if org:
        await org_fixture.d16(settings)
    if mode is Mode.seed:
        database = Database(settings)
        try:
            async with database.sessions.begin() as session:
                if not org:
                    await org_fixture.register_seed_sources(session)
                await ontograph_seed_load.seed_database(
                    session, settings.data_dir, actor="operator"
                )
        finally:
            await database.close()
    elif fixtures:
        await load_qa_fixtures(settings, fixtures)
    if summary_input:
        # With --org, gil approves (no extra Team, so the next Team stays T0007).
        await prepare_summary_input(settings, approver="gil" if org else org_fixture.APPROVER)


async def run(
    mode: Mode,
    port: int,
    web_dir: Path | None,
    patch: Path,
    fixtures: list[Path],
    worker: bool,
    summary_input: bool = False,
    org: bool = False,
) -> None:
    created = datetime.now(UTC)
    ROOTS.mkdir(mode=0o700, exist_ok=True)
    root = ROOTS / (created.strftime("run-%Y%m%dT%H%M%SZ-") + uuid4().hex)
    root.mkdir(mode=0o700)
    name = f"ontograph_qa_{root.name.rsplit('-', 1)[-1]}"
    write_private(
        root / MARKER,
        {
            "database": name,
            "mode": mode.value,
            "port": port,
            "fixtures": [str(fixture) for fixture in fixtures],
            "patch": str(patch),
            "web_dir": str(web_dir.resolve()) if web_dir else None,
            "org": org,
            "created_at": created.isoformat(),
        },
    )
    identities = org_fixture.D16_STAFF_IDS if org else ("local-developer",)
    tokens = {sid: secrets.token_urlsafe(32) for sid in identities}
    write_private(root / TOKENS, tokens)
    typer.echo(f"QA root: {root}", err=True)
    typer.echo(f"Tokens: {root / TOKENS}", err=True)
    typer.echo(f"Database: {name}", err=True)
    settings = qa_settings(root, name, tokens, web_dir, patch)
    await create_database(name)
    await prepare(settings, mode, org=org, fixtures=fixtures, summary_input=summary_input)
    assistant = assistant_for(settings)
    typer.echo(f"Profile {assistant.profile.name} · prompt {assistant.prompt_version}", err=True)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        listener.setblocking(False)
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(settings),
                host="127.0.0.1",
                port=port,
                proxy_headers=False,
                access_log=False,
            )
        )
        typer.echo(f"Scripted QA only: http://127.0.0.1:{port}/", err=True)
        async with anyio.create_task_group() as group:
            if worker:
                group.start_soon(run_worker, settings)
            await server.serve(sockets=[listener])
            group.cancel_scope.cancel()


def recorded_database(root: Path) -> str:
    name = f"ontograph_qa_{root.name.rsplit('-', 1)[-1]}"
    try:
        recorded = json.loads((root / MARKER).read_text(encoding="utf-8"))["database"]
    except (OSError, ValueError, KeyError, TypeError):
        recorded = None
    if recorded != name or not DATABASE.fullmatch(name):
        raise typer.BadParameter("Not an Ontograph QA root")
    return name


def root_settings(root: Path) -> Settings:
    return env_settings(
        database_url=qa_database_url(recorded_database(root)),
        database_schema="public",
        data_dir=root / "data",
    )


async def revoke_access(settings: Settings, team_id: str, source_id: str) -> int:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            access = await org_store.team_access(session, team_id)
            if access is None:
                raise org_store.OrgError(404, UNKNOWN_TEAM)
            if source_id not in {source.id for source in await org_store.list_sources(session)}:
                raise org_store.OrgError(422, org_store.UNKNOWN_SOURCE)
            changed = await org_store.set_team_access(
                session,
                org_fixture.ACTOR,
                team_id,
                access.grants - {source_id},
                expected_access_version=access.access_version,
            )
        return changed.access_version
    finally:
        await database.close()


async def remove(root: Path, name: str) -> None:
    engine = create_async_engine(maintenance_url(), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await engine.dispose()
    for attempt in range(10):
        try:
            shutil.rmtree(root)
            break
        except OSError:
            if attempt == 9:
                raise
            await anyio.sleep(0.5)
    typer.echo(f"dropped database {name}; removed {root}")


@app.command()
def serve(
    port: Annotated[int, typer.Argument(help="Loopback port; never 8010, 8030, 8031 or 60206.")],
    mode: Annotated[Mode, typer.Option(help="What the new workspace starts with.")],
    web_dir: Annotated[
        Path | None, typer.Option(help="An isolated, tested web build; never web/dist.")
    ] = None,
    patch: Annotated[
        Path | None, typer.Option(help="Assistant profile patch; default the scripted provider.")
    ] = None,
    fixture: Annotated[
        list[Path] | None,
        typer.Option(help="Graph fixture to load first; repeat to merge several in order."),
    ] = None,
    worker: Annotated[bool, typer.Option("--worker/--no-worker", help="Run the worker.")] = True,
    summary_input: Annotated[
        bool, typer.Option(help="Approve an account dataset revision first; needs --fixture.")
    ] = False,
    org: Annotated[bool, typer.Option("--org/--no-org", help="Build the D16 test org.")] = False,
) -> None:
    if port < 1024 or port > 65535 or port in REFUSED_PORTS:
        raise typer.BadParameter(f"Refusing port {port}; use a free port of 1024 or above")
    if web_dir is not None and (
        web_dir.resolve() == LIVE_WEB.resolve() or not (web_dir / "index.html").is_file()
    ):
        raise typer.BadParameter("Use the isolated tested build, never live web/dist")
    fixtures = fixture or []
    if mode is Mode.seed and fixtures:
        raise typer.BadParameter("--fixture needs --mode empty")
    for option, path in (*(("--fixture", item) for item in fixtures), ("--patch", patch)):
        if path is not None and not path.is_file():
            raise typer.BadParameter(f"{option} {path} is not a file")
    if summary_input and not fixtures:
        raise typer.BadParameter("--summary-input needs --fixture for its account type")
    anyio.run(
        run,
        mode,
        port,
        web_dir,
        (patch or SCRIPTED).resolve(),
        [item.resolve() for item in fixtures],
        worker,
        summary_input,
        org,
    )


@app.command()
def drop(root: Path) -> None:
    resolved = root.resolve()
    anyio.run(remove, resolved, recorded_database(resolved))


@app.command()
def revoke(
    root: Path,
    team: Annotated[str, typer.Argument(help="The Team to narrow, such as T0003.")],
    source: Annotated[str, typer.Argument(help="The data source to remove, such as seed-spf.")],
) -> None:
    settings = root_settings(root.resolve())
    try:
        version = anyio.run(revoke_access, settings, team, source)
    except org_store.OrgError as error:
        typer.echo(error.detail, err=True)
        raise typer.Exit(2) from error
    typer.echo(f"{team} access version {version}")


if __name__ == "__main__":
    app()
