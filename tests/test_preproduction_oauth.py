from pathlib import Path

import pytest

from harbor.preproduction_oauth import OAuthInitiators


def test_initiator_survives_restart_and_is_consumed_once(tmp_path: Path) -> None:
    first = OAuthInitiators(tmp_path)
    first.bind("private-oauth-state", "administrator", "subject")
    restarted = OAuthInitiators(tmp_path)
    bound = restarted.consume("private-oauth-state")
    assert bound is not None
    assert (bound.actor, bound.signed) == ("administrator", "subject")
    assert restarted.consume("private-oauth-state") is None
    assert restarted.consume("wrong-state") is None


def test_expired_attempt_cannot_authorize(tmp_path: Path) -> None:
    attempts = OAuthInitiators(tmp_path, clock=lambda: 100)
    attempts.bind("private-oauth-state", "administrator")
    expired = OAuthInitiators(tmp_path, clock=lambda: 701)
    assert expired.consume("private-oauth-state") is None


def test_binding_never_persists_raw_state(tmp_path: Path) -> None:
    attempts = OAuthInitiators(tmp_path)
    attempts.bind("private-oauth-state", "administrator")
    saved = tuple((tmp_path / "preproduction-oauth").iterdir())
    assert len(saved) == 1
    assert "private-oauth-state" not in saved[0].read_text()
    assert saved[0].stat().st_mode & 0o777 == 0o600


def test_same_state_cannot_overwrite_actor(tmp_path: Path) -> None:
    attempts = OAuthInitiators(tmp_path)
    attempts.bind("same-state", "original")
    with pytest.raises(FileExistsError):
        attempts.bind("same-state", "replacement")
    bound = attempts.consume("same-state")
    assert bound is not None
    assert bound.actor == "original"
