"""The guard every test ends through catches what a test leaves in the process."""

from __future__ import annotations

import signal

import pytest

from personalscraper.core.event_bus import current_correlation_id
from tests._process_state import process_state_given_back


def test_what_a_test_leaves_is_named_and_put_back() -> None:
    """A supervisor's SIGTERM handler, and the id of a command that is over, each made a later test red."""
    before = signal.getsignal(signal.SIGTERM)

    with pytest.raises(pytest.fail.Exception, match=r"SIGTERM handled by .*; current_correlation_id='left'"):
        with process_state_given_back():
            signal.signal(signal.SIGTERM, lambda *_: None)
            current_correlation_id.set("left")

    assert (signal.getsignal(signal.SIGTERM), current_correlation_id.get()) == (before, None)
