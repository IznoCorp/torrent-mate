"""Guard: no test reaches the machine's Redis through the application's clients.

``web.enabled`` defaults to True and the default ``redis_url`` is the live instance, so a test
that publishes events would write its own into the stream the running interface reads.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import fakeredis
import pytest
from fakeredis._core._database import Database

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


def test_a_client_two_threads_connect_at_once_reads_what_the_other_wrote(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fake server holds one database, whichever threads open its first connections.

    The writer connects and writes while the reader's first connection is still building a database,
    which is what a publisher thread and the test polling its stream can do.

    Args:
        monkeypatch: Holds the interleaving in place for this test.
    """
    client = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    writer = threading.Thread(target=client.xadd, args=("stream", {"n": "1"}))
    build = Database.__init__

    def build_while_the_writer_connects(self: Database, *args: Any, **kwargs: Any) -> None:
        build(self, *args, **kwargs)
        if threading.current_thread() is threading.main_thread():
            writer.start()
            writer.join(timeout=5)

    monkeypatch.setattr(Database, "__init__", build_while_the_writer_connects)
    client.ping()
    if writer.ident is None:  # the database already existed: nothing was built to interleave with
        writer.start()
        writer.join(timeout=5)

    assert client.xlen("stream") == 1
