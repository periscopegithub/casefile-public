from __future__ import annotations

import socket
import sys
from typing import TYPE_CHECKING

from preproduction_manifest import Manifest, PreflightError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

if TYPE_CHECKING:
    from harbor.config import Settings


def settings_for(manifest: Manifest) -> Settings:
    from harbor.config import Settings

    required = {
        "deployment_profile",
        "preproduction_user_ids",
        "preproduction_admin_ids",
        "preproduction_origin",
        "preproduction_origin_secret",
        "preproduction_console_origin",
        "preproduction_release_id",
    }
    if not required.issubset(Settings.model_fields) or not hasattr(
        Settings, "preproduction_enabled"
    ):
        raise PreflightError(
            "Backend lacks the preproduction Settings contract; parent integration required"
        )

    class ExplicitSettings(Settings):
        def __init__(self, manifest: Manifest) -> None:
            BaseSettings.__init__(
                self,
                _env_file=None,
                _secrets_dir=None,
                deployment_profile=manifest.deployment_profile,
                preproduction_user_ids=manifest.preproduction_user_ids,
                preproduction_admin_ids=manifest.preproduction_admin_ids,
                preproduction_origin=manifest.preproduction_origin,
                preproduction_origin_secret=manifest.preproduction_origin_secret,
                preproduction_console_origin=manifest.preproduction_console_origin,
                database_url=manifest.database_url.get_secret_value(),
                data_dir=manifest.data_dir,
                web_dir=manifest.web_dir,
                preproduction_release_id=manifest.preproduction_release_id,
                assistant_card_release_manifest=manifest.tested_artifact_manifest,
                auth_mode="supabase",
                supabase_url=manifest.supabase_url,
                supabase_publishable_key=manifest.supabase_publishable_key,
                personal_ai_enabled=True,
                daily_model_calls="unlimited",
            )

        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            return (init_settings,)

    settings = ExplicitSettings(manifest)
    if not settings.preproduction_enabled:
        raise PreflightError("Backend did not enable the explicit preproduction profile")
    return settings


def verify_schema(settings: Settings) -> None:
    """Read-only check that the selected database holds no schema but Ontograph's."""
    import anyio

    from harbor.database import Database, ForeignSchema

    async def verify() -> None:
        database = Database(settings)
        try:
            await database.verify_schema()
        finally:
            await database.close()

    try:
        anyio.run(verify)
    except ForeignSchema as exc:
        raise PreflightError(f"Selected database schema is refused: {exc}") from None


def validate_runtime(manifest: Manifest) -> None:
    from preproduction_release import verify_release

    if sys.platform != "darwin":
        raise PreflightError("Preproduction requires native macOS and its signed-in user Keychain")
    from keyring.backends.macOS import Keyring

    if Keyring.priority <= 0:
        raise PreflightError("Native macOS Keychain backend unavailable")
    settings_for(manifest)
    verify_release(manifest)
    if not (manifest.web_dir / "index.html").is_file():
        raise PreflightError("The explicit tested frontend directory is unavailable")


def preflight(manifest: Manifest) -> None:
    validate_runtime(manifest)
    # Bind as uvicorn does (SO_REUSEADDR): connections lingering after a stop must not fail the
    # check, while a port that another server is still listening on is refused.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("127.0.0.1", manifest.listener_port))
        except OSError as exc:
            raise PreflightError("The listener port is already in use") from exc


def serve(manifest: Manifest) -> None:
    import uvicorn

    from harbor.main import create_app

    preflight(manifest)
    uvicorn.run(
        create_app(settings_for(manifest)),
        host="127.0.0.1",
        port=manifest.listener_port,
        proxy_headers=False,
        access_log=False,
    )
