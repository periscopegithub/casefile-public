from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from harbor.summary_engine import SummaryError


@contextmanager
def forwarding_context() -> Iterator[None]:
    yield


def test_summary_error_survives_context_manager_traceback_propagation() -> None:
    failure = SummaryError("invalid monetary contribution")
    with pytest.raises(SummaryError) as caught, forwarding_context():
        raise failure
    assert caught.value is failure
    assert str(caught.value) == "invalid monetary contribution"
    assert caught.value.__traceback__ is not None
