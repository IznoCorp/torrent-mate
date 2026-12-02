"""Two processes' breakers for one provider never mask each other in the health projection.

The worker and the web process each run their own breaker for a provider and publish its
transitions on the same stream; the projection reads them through the relay, which carries the
publishing process's origin on each entry.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

from personalscraper.app.relay import _entry_to_message, _relay_entry
from personalscraper.core.circuit import (
    CircuitBreakerClosed,
    CircuitBreakerHalfOpened,
    CircuitBreakerOpened,
)
from personalscraper.core.event_bus import Event, event_to_envelope
from personalscraper.web.registry_projection import RegistryHealthProjection

_T0 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def _opened(second: int) -> CircuitBreakerOpened:
    """Build a ``tmdb`` trip stamped *second* seconds after ``_T0``.

    Args:
        second: Seconds after ``_T0``.

    Returns:
        The event.
    """
    return CircuitBreakerOpened(
        breaker="tmdb",
        failure_count=5,
        last_error_class="ApiError",
        last_error_message="500",
        timestamp=_T0 + timedelta(seconds=second),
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
    _feed(projection, "web", CircuitBreakerHalfOpened(breaker="tmdb", timestamp=_T0 + timedelta(seconds=3)))
    _feed(projection, "web", CircuitBreakerClosed(breaker="tmdb", timestamp=_T0 + timedelta(seconds=4)))

    entry = projection.snapshot()["tmdb"]
    assert entry["circuit_state"] == "open"
    assert entry["failure_count_recent"] == 5


def test_a_worker_breaker_closing_does_not_mask_the_webs_open_one() -> None:
    """The mirror: the worker's breaker closes while the web's stays open."""
    projection = RegistryHealthProjection()
    _feed(projection, "web", _opened(1))
    _feed(projection, "worker", _opened(2))
    _feed(projection, "worker", CircuitBreakerClosed(breaker="tmdb", timestamp=_T0 + timedelta(seconds=3)))

    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"


def test_a_provider_reads_half_open_when_no_origin_is_open_and_one_is_probing() -> None:
    """``half_open`` outranks ``closed`` and yields to ``open``."""
    projection = RegistryHealthProjection()
    _feed(projection, "worker", _opened(1))
    _feed(projection, "worker", CircuitBreakerHalfOpened(breaker="tmdb", timestamp=_T0 + timedelta(seconds=2)))
    _feed(projection, "web", CircuitBreakerClosed(breaker="tmdb", timestamp=_T0 + timedelta(seconds=3)))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "half_open"

    _feed(projection, "worker", CircuitBreakerClosed(breaker="tmdb", timestamp=_T0 + timedelta(seconds=4)))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "closed"


def test_an_entry_without_origin_reads_as_unknown() -> None:
    """A stream entry written before origins existed carries the ``unknown`` origin, and is applied."""
    fields = {"envelope": json.dumps(event_to_envelope(_opened(1)))}
    assert _entry_to_message("1-0", fields)["origin"] == "unknown"

    projection = RegistryHealthProjection()
    _feed(projection, None, _opened(1))
    assert projection.snapshot()["tmdb"]["circuit_state"] == "open"
