"""The relay's blocking read: a quiet stream is no failure, and no entry is skipped between two reads."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import fakeredis
import pytest

from personalscraper.app.relay import ConnectionRegistry, init_redis_pool, read_stream_loop
from personalscraper.conf.models.web import WebConfig

STREAM_KEY = "personalscraper:events"


@pytest.mark.real_redis
def test_the_relays_client_waits_longer_than_one_read() -> None:
    """The client's socket timeout outlasts the ``XREAD`` block, else every quiet read times out.

    Building the client and a connection object opens no socket.
    """
    blocks: list[int] = []

    class _OneRead:
        """Fake pool recording the block of the first read, then ending the loop."""

        async def xread(self, *args: Any, **kwargs: Any) -> Any:
            blocks.append(kwargs["block"])
            raise asyncio.CancelledError

    async def _run() -> float | None:
        with pytest.raises(asyncio.CancelledError):
            await read_stream_loop(_OneRead(), ConnectionRegistry(), STREAM_KEY)  # type: ignore[arg-type]
        pool = await init_redis_pool(WebConfig())
        return pool.connection_pool.make_connection().socket_timeout

    socket_timeout = asyncio.run(_run())

    assert socket_timeout is not None
    assert socket_timeout * 1000 > blocks[0]


@pytest.mark.parametrize("fails", [False, True], ids=["read-ends", "read-fails"])
def test_an_entry_added_while_no_read_waits_is_delivered(fails: bool) -> None:
    """Before any entry was heard, one added between two reads still reaches the clients.

    Args:
        fails: Whether the first read raises, as a lost connection does, or returns nothing.
    """

    class _Socket:
        """Collects what the relay broadcasts."""

        def __init__(self) -> None:
            self.heard: list[Any] = []

        async def send_json(self, msg: dict[str, Any]) -> None:
            self.heard.append(msg["data"])

    async def _run() -> list[Any]:
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
        read = redis.xread

        async def _first_read_misses_the_entry(*args: Any, **kwargs: Any) -> Any:
            redis.xread = read  # type: ignore[method-assign]
            await redis.xadd(STREAM_KEY, {"envelope": json.dumps({"_type": "Probe", "data": "unheard"})})
            if fails:
                raise TimeoutError("read lost")
            return None

        redis.xread = _first_read_misses_the_entry  # type: ignore[method-assign]
        registry = ConnectionRegistry()
        socket = _Socket()
        registry.add(socket)
        task = asyncio.create_task(read_stream_loop(redis, registry, STREAM_KEY))
        # The loop pauses 2 s after a failed read.
        for _ in range(250):
            if socket.heard:
                break
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return socket.heard

    assert asyncio.run(_run()) == ["unheard"]
