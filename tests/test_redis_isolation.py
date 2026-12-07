"""Guard: no test reaches the machine's Redis through the application's clients.

``web.enabled`` defaults to True and the default ``redis_url`` is the live instance, so a test
that publishes events would write its own into the stream the running interface reads.
"""

from __future__ import annotations

import asyncio

import fakeredis

from personalscraper.app._runner_engine import get_redis
from personalscraper.app.relay import init_redis_pool
from personalscraper.conf.models.web import WebConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.subscribers.redis_stream import RedisEventPublisher


def test_default_config_clients_are_fakes() -> None:
    """The publisher, the runners and the relay all get a fake client from the default config.

    Building a client opens no connection, so this fails without touching a real Redis.
    """
    web_config = WebConfig()
    publisher = RedisEventPublisher(EventBus(), web_config)
    try:
        assert isinstance(publisher._get_redis(), fakeredis.FakeRedis)
    finally:
        publisher.close()
    assert isinstance(get_redis(web_config), fakeredis.FakeRedis)
    assert isinstance(asyncio.run(init_redis_pool(web_config)), fakeredis.FakeAsyncRedis)
