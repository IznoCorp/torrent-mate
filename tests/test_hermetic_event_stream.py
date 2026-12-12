"""The test session never publishes into a live event stream.

Regression (prod, 2026-12-12): a CLI test that runs ``follow add`` /
``follow remove`` builds the real Redis event publisher from a synthetic
config whose ``web`` block keeps the model defaults — the local Redis and the
stream key ``personalscraper:events``, prod's own. Each run of
``tests/commands/test_follow.py`` put 16 « Breaking Bad » follows and 7
unfollows into prod's live feed (184 between 19:09 and 19:26 Paris time),
follows no prod user ever made; every open tab replayed them and refetched
its acquisition lists for each one.

The guard is the autouse ``_no_real_redis`` fixture of ``tests/conftest.py``. These
tests are its tripwire: a real connection fails them, whatever way a test reaches it.
"""

from __future__ import annotations

from typing import NoReturn

import fakeredis
import pytest
import redis

from personalscraper.acquire.events import TrackerAuthFailed
from personalscraper.conf.models.web import WebConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.subscribers.redis_stream import RedisEventPublisher


def _refuse_real_connection(*_args: object, **_kwargs: object) -> NoReturn:
    """Fail the way a socket opened to the machine's Redis would be caught."""
    raise AssertionError("a real Redis connection was opened by a test")


def test_an_event_published_from_the_default_config_never_opens_a_real_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The publisher built from the defaults writes into an in-memory stream, and no socket opens.

    Any connection a real client would open fails the test; the event is read back from the
    in-memory server the publisher wrote into, so a publish swallowed by the fail-soft
    path fails it too.

    Args:
        monkeypatch: Installs the tripwire on the connection the real client would open.
    """
    monkeypatch.setattr("redis.connection.Connection._connect", _refuse_real_connection)
    config = WebConfig()
    bus = EventBus()
    publisher = RedisEventPublisher(bus, config)
    try:
        bus.emit(TrackerAuthFailed(tracker="c411", http_status=401, media_ref=MediaRef(tvdb_id=1)))
    finally:
        publisher.close()

    reader = redis.Redis.from_url(config.redis_url)
    assert isinstance(reader, fakeredis.FakeRedis)
    assert [fields[b"type"] for _, fields in reader.xrange(config.stream_key)] == [b"TrackerAuthFailed"]


@pytest.mark.real_redis
def test_a_real_redis_test_keeps_the_real_sync_client() -> None:
    """A test marked ``real_redis`` is handed the real constructor: the opt-out holds for sync clients.

    Building a client opens no socket, so this touches no Redis.
    """
    client = redis.Redis.from_url("redis://localhost:1/0")
    try:
        assert not isinstance(client, fakeredis.FakeRedis)
    finally:
        client.close()
