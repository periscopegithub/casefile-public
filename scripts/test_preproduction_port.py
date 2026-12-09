import errno
import socket
from types import SimpleNamespace

import preproduction_runtime
import pytest
from preproduction_manifest import PreflightError


def listening_like_uvicorn() -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    return listener


def just_closed_port() -> int:
    """Leave a server-side TIME_WAIT connection on a port whose listener has stopped."""
    listener = listening_like_uvicorn()
    port = listener.getsockname()[1]
    client = socket.create_connection(("127.0.0.1", port))
    accepted, _ = listener.accept()
    accepted.close()
    client.close()
    listener.close()
    return port


@pytest.fixture
def port_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preproduction_runtime, "validate_runtime", lambda manifest: None)


def test_preflight_accepts_a_port_with_only_just_closed_connections(port_only: None) -> None:
    # Given a stopped API whose closed connections still linger on its port.
    port = just_closed_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as plain:
        with pytest.raises(OSError) as refused:
            plain.bind(("127.0.0.1", port))
    assert refused.value.errno == errno.EADDRINUSE
    # When preflight checks the port, as uvicorn would bind it.
    # Then it passes, because the server itself can start there.
    preproduction_runtime.preflight(SimpleNamespace(listener_port=port))


def test_preflight_still_rejects_a_port_with_a_live_listener(port_only: None) -> None:
    # Given another server listening on the port, bound the way uvicorn binds.
    with listening_like_uvicorn() as other:
        port = other.getsockname()[1]
        # When preflight checks the port.
        # Then it fails closed with an operator-facing error.
        with pytest.raises(PreflightError, match="already in use"):
            preproduction_runtime.preflight(SimpleNamespace(listener_port=port))
