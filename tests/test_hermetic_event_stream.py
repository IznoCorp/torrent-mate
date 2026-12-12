"""The test session never publishes into a live event stream.

Regression (prod, 2026-12-12): a CLI test that runs ``follow add`` /
``follow remove`` builds the real Redis event publisher from a synthetic
config whose ``web`` block keeps the model defaults — the local Redis and the
stream key ``personalscraper:events``, prod's own. Each run of
``tests/commands/test_follow.py`` put 16 « Breaking Bad » follows and 7
unfollows into prod's live feed (184 between 19:09 and 19:26 Paris time),
follows no prod user ever made; every open tab replayed them and refetched
its acquisition lists for each one.
"""

from __future__ import annotations

import fakeredis

from personalscraper.conf.models.web import WebConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.subscribers.redis_stream import RedisEventPublisher


def test_a_publisher_built_from_the_defaults_never_reaches_the_real_redis() -> None:
    """The connection a test publisher opens on its own is an in-memory fake."""
    publisher = RedisEventPublisher(EventBus(), WebConfig())
    try:
        client = publisher._get_redis()  # noqa: SLF001 — the connection IS the subject

        assert isinstance(client, fakeredis.FakeRedis)
    finally:
        publisher.close()


def test_the_runners_redis_client_is_in_memory_too() -> None:
    """Every binding of the runners' ``get_redis`` hands a test an in-memory client.

    The maintenance, decisions and acquisition runners publish their log lines
    through ``get_redis``, bound by name in each runner module.
    """
    import personalscraper.web._runner_engine as engine
    import personalscraper.web.acquisition.runner as acquisition_runner
    import personalscraper.web.decisions.runner as decisions_runner
    import personalscraper.web.maintenance.runner as maintenance_runner

    for factory in (
        engine.get_redis,
        acquisition_runner._get_redis,  # noqa: SLF001 — the binding the runner calls
        decisions_runner._get_redis,  # noqa: SLF001
        maintenance_runner._get_redis,  # noqa: SLF001
    ):
        assert isinstance(factory(WebConfig()), fakeredis.FakeRedis), factory
