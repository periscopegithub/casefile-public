from __future__ import annotations

from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from preproduction_manifest import Manifest, PreflightError, checkout_root
from preproduction_runtime import settings_for, validate_runtime, verify_schema

INIT_FIRST = "Run init first"


def worker(manifest: Manifest, once: bool = False) -> None:
    from harbor.worker import run_worker

    validate_runtime(manifest)
    if manifest.deployment_profile != "preproduction":
        raise PreflightError("Workers require the remote preproduction profile")
    anyio.run(partial(run_worker, settings_for(manifest), once=once))


def initialize(manifest: Manifest) -> None:
    from harbor.cli import initialize as initialize_backend

    validate_runtime(manifest)
    if manifest.deployment_profile != "preproduction":
        raise PreflightError("Initialization requires the remote preproduction profile")
    anyio.run(initialize_backend, settings_for(manifest))


def seed(manifest: Manifest) -> str:
    """Load the Ontograph seed into the manifest's empty database, as `harbor seed` does."""
    from harbor import ontograph_seed_load

    validate_runtime(manifest)
    if manifest.deployment_profile != "preproduction":
        raise PreflightError("Seeding requires the remote preproduction profile")
    settings = settings_for(manifest)
    verify_schema(settings)
    try:
        counts = anyio.run(ontograph_seed_load.run_seed, settings)
    except ontograph_seed_load.SeedRefused as exc:
        if exc.detail == ontograph_seed_load.NOT_INITIALIZED:
            raise PreflightError(INIT_FIRST) from None
        raise PreflightError(exc.detail) from None
    return counts.line()


def admin_add(
    manifest: Manifest,
    staff_id: str,
    *,
    name: str,
    email: str | None = None,
    team: str | None = None,
) -> str:
    """Create or update one system admin through the function behind `harbor admin add`."""
    from harbor import cli, org_store
    from harbor.org_rules import STAFF_ID

    if not STAFF_ID.fullmatch(staff_id):
        raise PreflightError(org_store.STAFF_ID_FORMAT)
    validate_runtime(manifest)
    if manifest.deployment_profile != "preproduction":
        raise PreflightError("Adding an admin requires the remote preproduction profile")
    settings = settings_for(manifest)
    verify_schema(settings)
    try:
        message = anyio.run(
            partial(cli.add_admin, settings, staff_id, name=name, email=email, team=team)
        )
    except org_store.OrgError as exc:
        raise PreflightError(exc.detail) from None
    if message is None:
        raise PreflightError(INIT_FIRST)
    return message


def private_file_path(path: Path) -> Path:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or any(part.is_symlink() or part.name.startswith(".env") for part in (path, *path.parents))
    ):
        raise PreflightError("An absolute operator file path without links is required")
    repository = checkout_root(path) or checkout_root(Path(__file__).absolute())
    if repository is not None and (
        path.is_relative_to(repository) or repository.is_relative_to(path)
    ):
        raise PreflightError("Operator files must remain outside the shared checkout")
    return path


def backup(manifest: Manifest, destination: Path, quiesced: bool = False) -> None:
    from harbor.maintenance import export_backup

    if not quiesced:
        raise PreflightError("Backup requires explicit --quiesced confirmation")
    target = private_file_path(destination)
    if (
        target.exists()
        or target.is_relative_to(manifest.data_dir)
        or target.is_relative_to(manifest.web_dir)
    ):
        raise PreflightError(
            "Backup needs a new destination outside evidence and frontend directories"
        )
    validate_runtime(manifest)
    anyio.run(export_backup, settings_for(manifest), target)


def restore_verify(
    source_environment: Manifest, target_environment: Manifest, source: Path
) -> None:
    from harbor.maintenance import import_backup

    original = urlsplit(source_environment.database_url.get_secret_value())
    target = urlsplit(target_environment.database_url.get_secret_value())
    old_data, new_data = source_environment.data_dir, target_environment.data_dir
    if (
        original.path == target.path
        or original.username == target.username
        or new_data.is_relative_to(old_data)
        or old_data.is_relative_to(new_data)
        or new_data.exists()
        or target_environment.deployment_profile != "preproduction"
        or source_environment.preproduction_release_id
        != target_environment.preproduction_release_id
    ):
        raise PreflightError(
            "Restore verification needs a different database/role and fresh disjoint data root"
        )
    archive = private_file_path(source)
    if not archive.is_file() or archive.stat().st_nlink != 1:
        raise PreflightError("Restore source must be an unlinked regular backup file")
    validate_runtime(target_environment)
    anyio.run(import_backup, settings_for(target_environment), archive)
