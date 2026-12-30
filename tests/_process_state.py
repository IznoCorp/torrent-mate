"""What one test may leave in the process that the next one reads: signal handlers and the correlation id."""

from __future__ import annotations

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Final

import pytest

from personalscraper.core.event_bus import current_correlation_id

#: The signals whose handler a command installs. SIGALRM is left out: the test timeout owns it.
_SIGNALS: Final = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

#: Taken at import: a test may patch ``signal.signal`` itself.
_install = signal.signal


def _handlers() -> dict[signal.Signals, Any]:
    """Read the handler of each signal.

    Returns:
        Them by signal; empty outside the main thread, which alone may put one back.
    """
    if threading.current_thread() is not threading.main_thread():
        return {}
    return {one: signal.getsignal(one) for one in _SIGNALS}


@contextmanager
def process_state_given_back() -> Iterator[None]:
    """Put the process's state back as the block found it, and fail the test that left another.

    THE TEST THAT LEAVES IT FAILS, and not the one that comes after it: on a worker the order changes with every
    run, so a leak was seen as a red of a suite that had done nothing, one time in many.

    Yields:
        Nothing.

    Raises:
        pytest.fail.Exception: The block left a handler or a correlation id behind; each is named, and put back.
    """
    handlers, correlation_id = _handlers(), current_correlation_id.get()
    yield
    left = []
    for number, handler in _handlers().items():
        if handler != handlers[number]:
            left.append(f"{number.name} handled by {handler!r}")
            # ``None`` is a handler installed from outside Python, which cannot be put back.
            if handlers[number] is not None:
                _install(number, handlers[number])
    if (now := current_correlation_id.get()) != correlation_id:
        left.append(f"current_correlation_id={now!r}")
        current_correlation_id.set(correlation_id)
    if left:
        pytest.fail(f"the test left this to the next ones of its process: {'; '.join(left)}", pytrace=False)
