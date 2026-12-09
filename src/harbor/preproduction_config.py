from re import fullmatch
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.engine import make_url

if TYPE_CHECKING:
    from harbor.config import Settings


class PreproductionConfigurationError(ValueError):
    """An unsafe or incomplete remote environment must not start."""


def validate_preproduction(settings: "Settings") -> None:
    if settings.assistant_allow_installed_cards:
        raise PreproductionConfigurationError("Pre-production cannot serve installed cards")
    if len(settings.preproduction_release_id) != 64 or any(
        value not in "0123456789abcdef" for value in settings.preproduction_release_id
    ):
        raise PreproductionConfigurationError("Pre-production requires a pinned release identity")
    public = urlsplit(settings.preproduction_origin)
    console = urlsplit(settings.preproduction_console_origin)
    auth = urlsplit(settings.supabase_url)
    if (
        settings.auth_mode != "supabase"
        or public.scheme != "https"
        or not public.hostname
        or public.netloc != public.hostname
        or fullmatch(r"[a-z0-9]+(?:[a-z0-9.-]*[a-z0-9])?", public.netloc) is None
        or "." not in public.netloc
        or public.username is not None
        or public.path
        or public.query
        or public.fragment
        or auth.scheme != "https"
        or not auth.hostname
        or auth.netloc != auth.hostname
        or fullmatch(r"[a-z0-9]+(?:[a-z0-9.-]*[a-z0-9])?", auth.netloc) is None
        or "." not in auth.netloc
        or auth.username is not None
        or auth.path
        or auth.query
        or auth.fragment
        or not settings.supabase_publishable_key
        or console.scheme != "http"
        or console.hostname != "127.0.0.1"
        or console.port is None
        or console.port == 0
        or console.port in {8010, 60206}
        or console.netloc != f"127.0.0.1:{console.port}"
        or console.path
        or console.query
        or console.fragment
        or fullmatch(
            r"[A-Za-z0-9_-]{32,512}", settings.preproduction_origin_secret.get_secret_value()
        )
        is None
    ):
        raise PreproductionConfigurationError(
            "Pre-production requires HTTPS identity, origin and isolated console configuration"
        )
    if (
        not settings.preproduction_admin_ids
        or not set(settings.preproduction_admin_ids) <= set(settings.preproduction_user_ids)
        or len(set(settings.preproduction_user_ids)) != len(settings.preproduction_user_ids)
        or any(str(UUID(subject)) != subject for subject in settings.preproduction_user_ids)
    ):
        raise PreproductionConfigurationError(
            "Pre-production requires explicit admitted subjects and administrators"
        )
    database = make_url(settings.database_url).database or ""
    if (
        not database.startswith("casefile_preproduction")
        or not settings.data_dir.is_absolute()
        or "preproduction" not in settings.data_dir.name
        or settings.data_dir.is_symlink()
        or settings.data_dir.resolve() != settings.data_dir
        or settings.ai_available
        or settings.development_users
        or settings.development_token.get_secret_value()
    ):
        raise PreproductionConfigurationError(
            "Pre-production requires isolated storage without development or hosted AI credentials"
        )
