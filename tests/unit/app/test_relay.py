"""The relay from the Redis stream to the interface's sockets, and the origin each entry carries.

``read_stream_loop`` fans a new entry out, skips a malformed one without wedging, and logs a failing
read with its cause; ``replay_events`` is exclusive after the last id; ``_entry_to_message`` reads
the type from the envelope and the publishing process's origin. Every production publisher names its
role, and a breaker announces its own cooldown when it trips.
"""

from __future__ import annotations

import ast
import asyncio
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import fakeredis
import pytest
import requests

from personalscraper.app.relay import _entry_to_message, read_stream_loop, replay_events
from personalscraper.core.circuit import CircuitBreaker, CircuitBreakerOpened
from personalscraper.core.event_bus import EventBus, event_to_envelope
from personalscraper.indexer.breaker import DiskCircuitBreaker
from personalscraper.indexer.events import BackfillCompleted

STREAM_KEY = "personalscraper:events"


class _Broadcaster:
    """A broadcaster fanning each message out to the sockets added to it."""

    def __init__(self) -> None:
        """Start with no socket."""
        self._sockets: list[Any] = []

    def add(self, socket: Any) -> None:
        """Add a socket.

        Args:
            socket: Anything with an async ``send_json``.
        """
        self._sockets.append(socket)

    async def broadcast(self, msg: dict[str, Any]) -> None:
        """Send *msg* to every socket.

        Args:
            msg: The message.
        """
        for socket in self._sockets:
            await socket.send_json(msg)


class _MockWebSocket:
    """Minimal async WebSocket stub collecting messages sent via ``send_json``.

    Used by the pure-asyncio relay tests so broadcasts can be observed without
    a real HTTP server.
    """

    def __init__(self) -> None:
        """Initialise an empty message buffer."""
        self.messages: list[dict[str, Any]] = []

    async def send_json(self, msg: dict[str, Any]) -> None:
        """Record *msg* as if it had been sent to a client.

        Args:
            msg: The JSON-serialisable message the relay broadcast.
        """
        self.messages.append(msg)


def _make_event(scope: str = "full", scanned: int = 1) -> BackfillCompleted:
    """Build a minimal :class:`BackfillCompleted` event for test purposes.

    Args:
        scope: Backfill scope label.
        scanned: Number of items scanned.

    Returns:
        A frozen ``BackfillCompleted`` with default-zero metrics.
    """
    return BackfillCompleted(
        scope=scope,
        scanned=scanned,
        updated=0,
        skipped=0,
        failed=0,
        ids_added_count=0,
        ratings_added_count=0,
    )


def _stream_fields(event: BackfillCompleted) -> dict[str, str]:
    """Serialise *event* into the ``{envelope, type}`` fields the relay reads.

    Args:
        event: The event to serialise.

    Returns:
        The stream-entry field mapping (JSON envelope + event class name).
    """
    return {"envelope": json.dumps(event_to_envelope(event)), "type": type(event).__name__}


async def _await_until(predicate: Callable[[], bool], timeout: float = 5.0, interval: float = 0.02) -> bool:
    """Await until *predicate* is truthy or *timeout* elapses.

    Args:
        predicate: A zero-argument callable returning a bool.
        timeout: Maximum seconds to wait.
        interval: Sleep between polls.

    Returns:
        The final value of *predicate*.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return predicate()


def _at(second: int) -> datetime:
    """Return the instant *second* seconds after a point one minute ago, read when called.

    Read at call time, never at import: a long run collects its tests minutes before the late ones
    run, and a timestamp fixed at import would be older than a breaker cooldown by then.

    Args:
        second: Seconds after the base point.

    Returns:
        A UTC-aware instant.
    """
    return datetime.now(UTC) - timedelta(seconds=60) + timedelta(seconds=second)


def _opened(second: int) -> CircuitBreakerOpened:
    """Build a ``tmdb`` trip stamped *second* seconds after the ``_at`` base point.

    Args:
        second: Seconds after the ``_at`` base point.

    Returns:
        The event.
    """
    return CircuitBreakerOpened(
        breaker="tmdb",
        failure_count=5,
        last_error_class="ApiError",
        last_error_message="500",
        timestamp=_at(second),
    )


def test_read_stream_loop_broadcasts_new_entry() -> None:
    """``read_stream_loop`` picks up a freshly XADD'd entry and broadcasts it."""

    async def _run() -> None:
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
        registry = _Broadcaster()
        ws = _MockWebSocket()
        registry.add(ws)

        task = asyncio.create_task(read_stream_loop(redis, registry, STREAM_KEY))
        await asyncio.sleep(0.3)  # let the loop enter its blocking XREAD at the tail
        await redis.xadd(STREAM_KEY, _stream_fields(_make_event(scope="live")))

        assert await _await_until(lambda: len(ws.messages) == 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        msg = ws.messages[0]
        assert msg["type"] == "BackfillCompleted"
        assert "id" in msg
        assert msg["data"]["scope"] == "live"

    asyncio.run(_run())


def test_entry_to_message_resolves_type_from_envelope_only() -> None:
    """An entry carrying only ``envelope`` still resolves the real event type.

    Regression: the relay previously read the class name from a duplicated
    top-level ``type`` field, so a minimal manual ``XADD`` (the DESIGN §11
    manual-test path) that carries just the JSON envelope degraded every event
    to ``"unknown"`` on the client — breaking the feed's severity classification
    (no warning amber, no error red). The envelope is the single source of truth.
    """
    from personalscraper.app.relay import _entry_to_message

    envelope_only = {"envelope": json.dumps(event_to_envelope(_make_event(scope="live")))}
    msg = _entry_to_message("1700000000000-0", envelope_only)
    assert msg["type"] == "BackfillCompleted"
    assert msg["data"]["scope"] == "live"

    # The redundant top-level field, when present, still works as a fallback.
    both_fields = _stream_fields(_make_event(scope="both"))
    assert _entry_to_message("1700000000001-0", both_fields)["type"] == "BackfillCompleted"


def test_replay_events_returns_entries_after_last_id() -> None:
    """``replay_events`` returns only entries strictly after ``last_id`` (exclusive)."""

    async def _run() -> None:
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
        id1 = await redis.xadd(STREAM_KEY, _stream_fields(_make_event(scope="first")))
        await redis.xadd(STREAM_KEY, _stream_fields(_make_event(scope="second")))

        after_first = await replay_events(redis, STREAM_KEY, id1)
        assert len(after_first) == 1
        assert after_first[0]["type"] == "BackfillCompleted"
        assert after_first[0]["data"]["scope"] == "second"

        from_zero = await replay_events(redis, STREAM_KEY, "0-0")
        assert [m["data"]["scope"] for m in from_zero] == ["first", "second"]

    asyncio.run(_run())


def test_read_stream_loop_skips_malformed_entry() -> None:
    """A malformed XADD entry is skipped (last_id advances) and the next good entry delivered.

    Regression for the poison-pill wedge: previously a per-entry JSON/envelope
    failure fell through to the outer ``except``, so ``last_id`` never advanced
    and the SAME bad entry was re-read forever (relay stuck, log spam every 2 s).
    """

    async def _run() -> None:
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
        registry = _Broadcaster()
        ws = _MockWebSocket()
        registry.add(ws)

        task = asyncio.create_task(read_stream_loop(redis, registry, STREAM_KEY))
        await asyncio.sleep(0.3)  # let the loop reach its blocking XREAD at the tail

        # Poison entry: envelope JSON has no "data" key → KeyError on parse.
        await redis.xadd(STREAM_KEY, {"envelope": json.dumps({"nope": 1}), "type": "Bad"})
        # Good entry immediately after — must still be delivered.
        await redis.xadd(STREAM_KEY, _stream_fields(_make_event(scope="after_poison")))

        assert await _await_until(lambda: any(m["data"].get("scope") == "after_poison" for m in ws.messages))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # The poison entry was skipped (never broadcast); only the good one arrived.
        assert len(ws.messages) == 1
        assert ws.messages[0]["data"]["scope"] == "after_poison"

    asyncio.run(_run())


def test_read_stream_loop_logs_the_cause_of_a_read_failure() -> None:
    """A failing ``XREAD`` is logged once WITH its traceback, so the cause is not lost."""

    class _FailingRedis:
        """Fake pool whose every read raises."""

        async def xread(self, *args: Any, **kwargs: Any) -> Any:
            raise ConnectionError("redis went away")

    async def _run() -> None:
        registry = _Broadcaster()
        with patch("personalscraper.app.relay.logger") as fake_logger:
            task = asyncio.create_task(read_stream_loop(_FailingRedis(), registry, STREAM_KEY))  # type: ignore[arg-type]
            assert await _await_until(lambda: fake_logger.warning.called)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        fake_logger.warning.assert_called_once()
        args, kwargs = fake_logger.warning.call_args
        assert args[0] == "redis_stream_read_failed"
        assert kwargs.get("exc_info") is True

    asyncio.run(_run())


def test_replay_events_skips_malformed_entry() -> None:
    """``replay_events`` skips a malformed entry in the range and returns the good ones."""

    async def _run() -> None:
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
        # Poison: envelope is not valid JSON → ValueError on parse.
        await redis.xadd(STREAM_KEY, {"envelope": "this-is-not-json", "type": "Bad"})
        await redis.xadd(STREAM_KEY, _stream_fields(_make_event(scope="good")))

        messages = await replay_events(redis, STREAM_KEY, "0-0")
        assert [m["data"]["scope"] for m in messages] == ["good"]

    asyncio.run(_run())


def test_replay_events_empty_when_none_after() -> None:
    """``replay_events`` returns an empty list when nothing follows ``last_id``."""

    async def _run() -> None:
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
        last_id = await redis.xadd(STREAM_KEY, _stream_fields(_make_event()))

        assert await replay_events(redis, STREAM_KEY, last_id) == []

    asyncio.run(_run())


def test_an_entry_without_origin_reads_as_unknown() -> None:
    """A stream entry written before origins existed carries the ``unknown`` origin."""
    fields = {"envelope": json.dumps(event_to_envelope(_opened(1)))}
    assert _entry_to_message("1-0", fields)["origin"] == "unknown"


def test_the_breakers_announce_their_own_cooldown_when_they_trip() -> None:
    """A provider breaker and a disk breaker put their cooldown on their ``CircuitBreakerOpened``."""
    bus = EventBus()
    opened: list[CircuitBreakerOpened] = []
    bus.subscribe(CircuitBreakerOpened, opened.append)

    CircuitBreaker("trailers_youtube", failure_threshold=1, cooldown_seconds=3600.0, event_bus=bus).record_failure(
        requests.exceptions.ConnectionError("down")
    )
    DiskCircuitBreaker(failure_threshold=1, cooldown_seconds=900.0, event_bus=bus).record_failure("disk-1")

    assert [(event.breaker, event.cooldown_seconds) for event in opened] == [
        ("trailers_youtube", 3600.0),
        ("disk:disk-1", 900.0),
    ]


_PUBLISHER_ORIGINS = {
    ("app/jobs/seed_sweep.py", "cli"),
    # The role its caller gives it: « worker » or « supervisor » (:func:`notices_bus`, its argument required).
    ("app/notifications/wiring.py", None),
    ("app/supervisor/execution.py", "pipeline"),
    ("app/supervisor/ratio_execution.py", "worker"),
    ("app/supervisor/worker.py", "worker"),
    ("cli_helpers/__init__.py", "cli"),
    ("commands/follow.py", "cli"),
    ("commands/grab.py", "cli"),
    ("commands/search.py", "cli"),
    ("commands/supervise.py", "supervisor"),
    ("commands/web.py", "web"),
}


def test_every_production_publisher_names_its_origin() -> None:
    """Each ``build_redis_publisher`` call of the package passes the role its process plays."""
    package = Path(__file__).parents[3] / "personalscraper"
    found: set[tuple[str, str | None]] = set()
    sites = 0
    for path in package.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            callee = getattr(node.func, "attr", getattr(node.func, "id", "")) if isinstance(node, ast.Call) else ""
            if callee != "build_redis_publisher":
                continue
            sites += 1
            origin = next((kw.value for kw in node.keywords if kw.arg == "origin"), None)
            found.add(
                (path.relative_to(package).as_posix(), origin.value if isinstance(origin, ast.Constant) else None)
            )

    assert found == _PUBLISHER_ORIGINS
    assert sites == 14
