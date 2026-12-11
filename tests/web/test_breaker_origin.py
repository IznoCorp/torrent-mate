"""Two processes' breakers for one provider never mask each other in the health projection.

The worker and the web process each run their own breaker for a provider and publish its
transitions on the same stream; the projection reads them through the relay, which carries the
publishing process's origin on each entry.
"""

from __future__ import annotations

import ast
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import fakeredis
import requests
from fastapi.testclient import TestClient

from personalscraper.app.relay import _entry_to_message, _relay_entry
from personalscraper.conf.models.config import Config
from personalscraper.core.circuit import (
    CircuitBreaker,
    CircuitBreakerClosed,
    CircuitBreakerHalfOpened,
    CircuitBreakerOpened,
)
from personalscraper.core.event_bus import Event, EventBus, event_to_envelope
from personalscraper.indexer.breaker import DiskCircuitBreaker
from personalscraper.web.registry_projection import RegistryHealthProjection
from tests.web.test_relay import STREAM_KEY, _build_app, _patch_redis_pool

_COOLDOWN = 300.0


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


def _feed(projection: RegistryHealthProjection, origin: str | None, event: Event) -> None:
    """Read one stream entry, published by *origin*, through the relay into *projection*.

    Args:
        projection: The projection the relay feeds.
        origin: The publishing process, or ``None`` for an entry no publisher stamped.
        event: The event the entry carries.
    """
    fields = {"envelope": json.dumps(event_to_envelope(event)), "type": type(event).__name__}
    if origin is not None:
        fields["origin"] = origin
    asyncio.run(_relay_entry(MagicMock(broadcast=AsyncMock()), projection, "1-0", fields))


def test_a_web_breaker_closing_does_not_mask_the_workers_open_one() -> None:
    """The worker's breaker is open; the web's own breaker trips, half-opens and closes: still ``open``."""
    projection = RegistryHealthProjection()
    _feed(projection, "worker", _opened(1))
    _feed(projection, "web", _opened(2))
    _feed(projection, "web", CircuitBreakerHalfOpened(breaker="tmdb", timestamp=_at(3)))
    _feed(projection, "web", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(4)))

    entry = projection.snapshot()["tmdb"]
    assert entry["circuit_state"] == "open"
    assert entry["failure_count_recent"] == 5


def test_a_worker_breaker_closing_does_not_mask_the_webs_open_one() -> None:
    """The mirror: the worker's breaker closes while the web's stays open."""
    projection = RegistryHealthProjection()
    _feed(projection, "web", _opened(1))
    _feed(projection, "worker", _opened(2))
    _feed(projection, "worker", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(3)))

    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"


def test_a_provider_reads_half_open_when_no_origin_is_open_and_one_is_probing() -> None:
    """``half_open`` outranks ``closed`` and yields to ``open``."""
    projection = RegistryHealthProjection()
    _feed(projection, "worker", _opened(1))
    _feed(projection, "worker", CircuitBreakerHalfOpened(breaker="tmdb", timestamp=_at(2)))
    _feed(projection, "web", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(3)))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "half_open"

    _feed(projection, "worker", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(4)))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "closed"


def test_an_entry_without_origin_reads_as_unknown() -> None:
    """A stream entry written before origins existed carries the ``unknown`` origin, and is applied."""
    fields = {"envelope": json.dumps(event_to_envelope(_opened(1)))}
    assert _entry_to_message("1-0", fields)["origin"] == "unknown"

    projection = RegistryHealthProjection()
    _feed(projection, None, _opened(1))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"


def test_two_processes_of_one_role_keep_their_own_breaker() -> None:
    """Two workers run side by side: one's recovery never hides the other's open breaker."""
    projection = RegistryHealthProjection()
    _feed(projection, "worker:101", _opened(1))
    _feed(projection, "worker:102", _opened(2))
    _feed(projection, "worker:102", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(3)))

    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"


def test_an_event_older_than_another_origins_newest_but_newer_than_its_own_applies() -> None:
    """The ordering guard is per origin: the web's newer event never drops the worker's later word."""
    projection = RegistryHealthProjection()
    _feed(projection, "worker:1", _opened(1))
    _feed(projection, "web:2", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(5)))
    _feed(projection, "worker:1", CircuitBreakerHalfOpened(breaker="tmdb", timestamp=_at(3)))

    assert projection.snapshot()["tmdb"]["circuit_state"] == "half_open"


def _aged(
    event: CircuitBreakerOpened, seconds_ago: float, cooldown_seconds: float | None = None
) -> CircuitBreakerOpened:
    """Re-stamp *event* *seconds_ago* before now.

    Args:
        event: The event to copy.
        seconds_ago: How long ago it happened.
        cooldown_seconds: The cooldown the copy announces for its breaker.

    Returns:
        The copy.
    """
    return CircuitBreakerOpened(
        breaker=event.breaker,
        failure_count=event.failure_count,
        last_error_class=event.last_error_class,
        last_error_message=event.last_error_message,
        cooldown_seconds=cooldown_seconds,
        timestamp=datetime.now(UTC) - timedelta(seconds=seconds_ago),
    )


def test_an_open_silent_for_a_cooldown_no_longer_counts_but_a_fresh_one_does() -> None:
    """A process that exited with its breaker open stops pinning the provider, legacy ``unknown`` slots too."""
    projection = RegistryHealthProjection(cooldown_seconds=_COOLDOWN)
    _feed(projection, "worker:1", _aged(_opened(0), _COOLDOWN + 60))
    _feed(projection, None, _aged(_opened(0), _COOLDOWN + 60))
    _feed(projection, "web:2", CircuitBreakerClosed(breaker="tmdb", timestamp=datetime.now(UTC)))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "closed"
    assert projection.snapshot()["tmdb"]["failure_count_recent"] == 0

    _feed(projection, "worker:3", _aged(_opened(0), _COOLDOWN - 60))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"


def test_an_open_stays_for_its_own_breakers_cooldown_not_the_configured_one() -> None:
    """A breaker with a 3600 s cooldown (trailers_youtube) still reads open 600 s on, closed past 3700 s."""
    projection = RegistryHealthProjection(cooldown_seconds=_COOLDOWN)
    _feed(projection, "worker:1", _aged(_opened(0), 600, cooldown_seconds=3600.0))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"

    stale = RegistryHealthProjection(cooldown_seconds=_COOLDOWN)
    _feed(stale, "worker:1", _aged(_opened(0), 3700, cooldown_seconds=3600.0))
    assert stale.snapshot()["tmdb"]["circuit_state"] == "closed"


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


def test_the_boot_replay_keeps_each_entrys_origin(test_config: Config) -> None:
    """The warm-up reads stamped entries: the web's close never hides the worker's open one.

    Args:
        test_config: The synthetic configuration.
    """
    server = fakeredis.FakeServer()
    stream = fakeredis.FakeRedis(server=server, decode_responses=True)
    for origin, event in (
        ("worker:1", _opened(1)),
        ("web:2", CircuitBreakerClosed(breaker="tmdb", timestamp=_at(2))),
    ):
        envelope = json.dumps(event_to_envelope(event))
        stream.xadd(STREAM_KEY, {"envelope": envelope, "type": type(event).__name__, "origin": origin})
    app, _config = _build_app(test_config)

    with _patch_redis_pool(lambda: fakeredis.FakeAsyncRedis(server=server, decode_responses=True)):
        with TestClient(app, base_url="https://testserver"):
            assert app.state.registry_projection.snapshot()["tmdb"]["circuit_state"] == "open"


# Every production publisher and the role it names: a site left on the default would read ``unknown``.
_PUBLISHER_ORIGINS = {
    ("app/jobs/seed_sweep.py", "cli"),
    ("app/supervisor/execution.py", "pipeline"),
    ("app/supervisor/worker.py", "worker"),
    ("cli_helpers/__init__.py", "cli"),
    ("commands/follow.py", "cli"),
    ("commands/grab.py", "cli"),
    ("commands/search.py", "cli"),
    ("commands/supervise.py", "supervisor"),
    ("commands/watch.py", "watch"),
    ("commands/web.py", "web"),
}


def test_every_production_publisher_names_its_origin() -> None:
    """Each ``build_redis_publisher`` call of the package passes the role its process plays."""
    package = Path(__file__).parents[2] / "personalscraper"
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
