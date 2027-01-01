"""``SharedReading``: requests asked together share a reading, never one begun before they arrived."""

from __future__ import annotations

import threading
import time

import pytest

from personalscraper.app.tunnels.shared_reading import SharedReading


def _until(condition: threading.Event) -> None:
    """Wait for an event, failing rather than hanging.

    Args:
        condition: The event.
    """
    assert condition.wait(5)


def test_requests_arriving_during_a_reading_share_the_next_one() -> None:
    """The one under way began before they asked: they take the one after it, once for all of them."""
    shared: SharedReading[int] = SharedReading()
    first_running, release = threading.Event(), threading.Event()
    runs: list[int] = []
    got: dict[str, int] = {}

    def _compute() -> int:
        """Number each reading; hold the first one.

        Returns:
            Its number.
        """
        runs.append(len(runs) + 1)
        number = runs[-1]
        if number == 1:
            first_running.set()
            _until(release)
        return number

    def _ask(name: str) -> None:
        """Ask and keep the answer.

        Args:
            name: The asker.
        """
        got[name] = shared.read("alice", _compute)

    first = threading.Thread(target=_ask, args=("first",))
    first.start()
    _until(first_running)
    others = [threading.Thread(target=_ask, args=(f"later-{n}",)) for n in range(5)]
    for thread in others:
        thread.start()
    time.sleep(0.2)
    release.set()
    for thread in (first, *others):
        thread.join(5)

    assert got["first"] == 1
    assert {got[f"later-{n}"] for n in range(5)} == {2}
    assert runs == [1, 2]


def test_two_keys_share_nothing() -> None:
    """Another account reads its own."""
    shared: SharedReading[str] = SharedReading()

    assert (shared.read("alice", lambda: "a"), shared.read("bob", lambda: "b")) == ("a", "b")


def test_a_reading_that_failed_is_kept_by_nobody() -> None:
    """The next request reads again."""
    shared: SharedReading[str] = SharedReading()

    def _fail() -> str:
        """Fail.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        shared.read("alice", _fail)

    assert shared.read("alice", lambda: "yes") == "yes"
