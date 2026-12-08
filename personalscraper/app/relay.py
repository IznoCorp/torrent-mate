"""WebSocket event relay — Redis Streams → WebSocket fan-out (tm-shell feature).

This is the ONLY async module in ``personalscraper.app/`` (DESIGN §4.5).
Redis Streams provide both live transport and the reconnect cursor for replay.

See docs/features/tm-shell/DESIGN.md §4.5 for the full relay protocol.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Protocol, cast

import redis.asyncio as aioredis

from personalscraper.conf.models.web import WebConfig
from personalscraper.logger import get_logger
from personalscraper.subscribers.redis_stream import UNKNOWN_ORIGIN

logger = get_logger(__name__)

#: Interval in seconds between keep-alive pings to each connected client.
PING_INTERVAL = 30.0

#: Per-client send timeout (seconds) applied during broadcast fan-out.  A socket
#: that cannot accept a frame within this window is treated as dead and dropped,
#: so one stalled client never blocks fan-out for every other connection.
BROADCAST_SEND_TIMEOUT = 1.0

#: How long one ``XREAD`` of the live loop waits on a quiet stream, in milliseconds.
READ_BLOCK_MS = 5000

#: Socket read timeout of the relay's client, in seconds.  It outlasts the blocking read: the server
#: answers an expired block up to one timer tick late, and redis-py's own default equals the block.
SOCKET_TIMEOUT = READ_BLOCK_MS / 1000 + 5.0


class ConnectionRegistry:
    """Thread-safe-enough set of active WebSocket connections for asyncio (single loop).

    Methods are synchronous (``add`` / ``discard`` operate on a plain ``set``).
    Broadcasting iterates a snapshot of the current connections so that dead
    sockets are removed without mutating the set during iteration.
    """

    def __init__(self) -> None:
        """Initialize an empty connection registry."""
        self._connections: set[Any] = set()

    def add(self, ws: Any) -> None:
        """Register a WebSocket connection.

        Args:
            ws: An accepted Starlette WebSocket instance.
        """
        self._connections.add(ws)

    def discard(self, ws: Any) -> None:
        """Unregister a WebSocket connection (idempotent).

        Args:
            ws: The WebSocket instance to remove.
        """
        self._connections.discard(ws)

    async def broadcast(self, msg: dict[str, Any]) -> None:
        """Send a JSON message to every registered connection.

        Each send is bounded by :data:`BROADCAST_SEND_TIMEOUT` via
        ``asyncio.wait_for`` so a single stalled client cannot block fan-out for
        the rest.  Connections that time out or raise during ``send_json``
        (disconnected / closed / wedged) are collected and removed after the
        iteration completes.

        Args:
            msg: A JSON-serialisable dict to send to all clients.
        """
        dead: list[Any] = []
        for ws in list(self._connections):
            try:
                await asyncio.wait_for(ws.send_json(msg), timeout=BROADCAST_SEND_TIMEOUT)
            except Exception:  # noqa: BLE001 — any send failure drops that client
                # Timeout (stalled client) or any transport error → drop it.
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)
        if dead:
            logger.warning("relay_clients_dropped", count=len(dead))

    @property
    def count(self) -> int:
        """Return the number of currently registered connections."""
        return len(self._connections)


class Broadcaster(Protocol):
    """What the live loop hands each entry to: v0's registry, or v1's, which filters it per socket."""

    async def broadcast(self, msg: dict[str, Any]) -> None:
        """Fan one message out.

        Args:
            msg: The entry in the WS message shape.
        """
        ...


async def init_redis_pool(web_config: WebConfig) -> aioredis.Redis:
    """Create a ``redis.asyncio`` connection pool from the web config.

    The pool connects lazily — no network I/O occurs until the first command.

    Args:
        web_config: Web configuration carrying ``redis_url``.

    Returns:
        An async Redis client ready for use (pool connects on first command).
    """
    return aioredis.from_url(web_config.redis_url, decode_responses=True, socket_timeout=SOCKET_TIMEOUT)


def _entry_to_message(entry_id: str, fields: dict[str, str]) -> dict[str, Any]:
    """Convert a raw Redis stream entry into the standard WS message shape.

    The event class name is read from the authoritative ``envelope["_type"]``
    (the single source of truth written by ``event_to_envelope``). The publisher
    also mirrors it into a redundant top-level ``type`` field; that field is used
    only as a fallback so a minimal manual ``XADD`` carrying just the ``envelope``
    (the DESIGN §11 manual-test path) still resolves the real type instead of
    degrading to ``"unknown"``.

    Args:
        entry_id: The stream entry id (``<ms>-<seq>``).
        fields: The stream entry field mapping (expects ``envelope``; an optional
            redundant ``type`` field is used only as a fallback).

    Returns:
        A message dict ``{"id", "type", "data", "origin"}``; ``origin`` is the publishing process's
        name, ``"unknown"`` for an entry no publisher stamped.

    Raises:
        ValueError: If ``envelope`` is not valid JSON (``json.JSONDecodeError``
            subclasses ``ValueError``).
        KeyError: If the decoded envelope has no ``data`` key.
        TypeError: If the decoded envelope is not subscriptable (e.g. ``null``).
    """
    envelope = json.loads(fields.get("envelope", "{}"))
    event_type = envelope.get("_type") or fields.get("type") or "unknown"
    return {
        "id": entry_id,
        "type": event_type,
        "data": envelope["data"],
        "origin": fields.get("origin") or UNKNOWN_ORIGIN,
    }


async def _relay_entry(
    registry: Broadcaster,
    projection: Any,
    entry_id: str,
    fields: dict[str, str],
) -> None:
    """Parse one stream entry, feed the health projection and broadcast it.

    A malformed entry (bad JSON, missing data key) is skipped and logged once, in its OWN
    guard, so it is never re-read forever.

    Args:
        registry: The connection registry for broadcasting.
        projection: Optional health projection fed with the parsed event.
        entry_id: The stream entry id.
        fields: The stream entry field mapping.
    """
    try:
        msg = _entry_to_message(entry_id, fields)
    except (KeyError, ValueError, TypeError) as exc:
        logger.warning("relay_entry_skipped", entry_id=entry_id, error=str(exc))
        return
    # Feed the server-side health projection (S6 reg-health).
    if projection is not None:
        try:
            projection.apply(msg["type"], msg["data"], origin=msg["origin"])
        except Exception:  # noqa: BLE001 — fail-soft: never wedge the relay
            logger.warning(
                "projection_apply_failed",
                entry_id=entry_id,
                event_type=msg.get("type"),
            )
    await registry.broadcast(msg)


async def read_stream_loop(
    redis_pool: aioredis.Redis,
    registry: Broadcaster,
    stream_key: str,
    *,
    projection: Any = None,
) -> None:
    """Tail the Redis Stream and broadcast every new entry to all connected WebSockets.

    Starts at the time of the call (live-only — no history).  Blocks on ``XREAD`` with a 5 s
    timeout so the asyncio event loop stays responsive.  Runs forever as a
    background task.  Redis exceptions are logged once and retried after a short
    sleep — this loop **never crashes the app**.

    When *projection* is provided, each successfully parsed entry is reduced
    through ``projection.apply(msg["type"], msg["data"], origin=msg["origin"])`` so the server-side
    health projection stays live (S6 reg-health).  A projection error is
    logged once per entry and never wedges the loop.

    Args:
        redis_pool: An async Redis client from :func:`init_redis_pool`.
        registry: The connection registry for broadcasting.
        stream_key: The Redis Stream key to read from.
        projection: Optional :class:`RegistryHealthProjection` instance to
            feed with every relayed event.
    """
    # A fixed cursor, not ``$``: ``$`` means newer than that very call, so an entry added between two
    # reads, or during the pause after a failed one, was skipped.  Stream ids are the server's
    # milliseconds, on this machine's clock; one earlier keeps an entry of the starting millisecond.
    last_id = str(int(time.time() * 1000) - 1)
    warned_down = False

    while True:
        try:
            result = cast(
                "list[tuple[str, list[tuple[str, dict[str, str]]]]] | None",
                await redis_pool.xread({stream_key: last_id}, block=READ_BLOCK_MS, count=100),
            )
            warned_down = False  # Redis is reachable — reset warning flag.

            if result:
                for _stream_name, entries in result:
                    for entry_id, fields in entries:
                        # last_id ALWAYS advances once an entry is handled — a malformed
                        # one is skipped and logged once — so the loop can never wedge on
                        # a poison entry.
                        await _relay_entry(registry, projection, entry_id, fields)
                        last_id = entry_id
        except asyncio.CancelledError:
            raise
        except Exception:  # transport loss is retried, never fatal
            # Reserved for transport errors (Redis unreachable) — NOT per-entry
            # decode failures, which are handled above without wedging the loop.
            if not warned_down:
                logger.warning("redis_stream_read_failed", stream_key=stream_key, exc_info=True)
                warned_down = True
            await asyncio.sleep(2)


async def last_entry_id(redis_pool: aioredis.Redis, stream_key: str) -> str | None:
    """Read where the stream stands: the id of its newest entry.

    Args:
        redis_pool: An async Redis client.
        stream_key: The Redis Stream key.

    Returns:
        The newest entry's id; ``0-0`` for an empty stream, which a replay after it reads whole;
        ``None`` when Redis cannot be read.
    """
    try:
        newest = cast("list[tuple[str, dict[str, str]]]", await redis_pool.xrevrange(stream_key, count=1))
    except Exception:  # noqa: BLE001 — best-effort, as the replay is
        logger.warning("redis_head_read_failed", stream_key=stream_key)
        return None
    return newest[0][0] if newest else "0-0"


async def replay_events(
    redis_pool: aioredis.Redis,
    stream_key: str,
    last_id: str,
) -> list[dict[str, Any]]:
    """Replay events from the stream after a given ID (**exclusive**).

    Uses ``XRANGE (last_id +`` per Redis Stream exclusive-range semantics.
    Called during the WebSocket handshake when the client passes
    ``?last_id=<stream-id>``.

    Args:
        redis_pool: An async Redis client.
        stream_key: The Redis Stream key.
        last_id: The last stream entry ID the client already saw.  Entries
            **strictly greater** than this ID are returned.

    Returns:
        A list of message dicts in the standard WS shape ``{id, type, data}``,
        ordered by stream position.  Returns an empty list on Redis errors.
    """
    try:
        entries = cast(
            "list[tuple[str, dict[str, str]]]",
            await redis_pool.xrange(stream_key, min=f"({last_id}", max="+"),
        )
    except Exception:  # noqa: BLE001 — replay is best-effort
        logger.warning("redis_replay_failed", stream_key=stream_key, last_id=last_id)
        return []

    messages: list[dict[str, Any]] = []
    for entry_id, fields in entries:
        # Same poison-pill guard as the live loop: a malformed entry in the
        # replay range is skipped (logged once) instead of aborting the replay.
        try:
            messages.append(_entry_to_message(entry_id, fields))
        except (KeyError, ValueError, TypeError) as exc:
            logger.warning("relay_entry_skipped", entry_id=entry_id, error=str(exc))
    return messages


def _stream_id_le(a: str, b: str) -> bool:
    """Return ``True`` if Redis stream id *a* is less than or equal to *b*.

    Stream ids are ``<ms>-<seq>``; both components are compared as integers so
    that lexicographic surprises (e.g. ``"10-0"`` vs ``"9-0"``) never cause a
    mis-dedup during the replay→live handoff.

    Args:
        a: A stream id string.
        b: A stream id string.

    Returns:
        ``True`` when *a* orders at or before *b* in the stream.
    """

    def _parse(sid: str) -> tuple[int, int]:
        ms, _, seq = sid.partition("-")
        return (int(ms), int(seq) if seq else 0)

    return _parse(a) <= _parse(b)


class _ReplayGuard:
    """Per-connection forwarder that bridges the replay→live gap (DESIGN §4.5).

    Registered in the :class:`ConnectionRegistry` **before** the replay runs so
    live events emitted during the replay window are captured instead of lost.
    Until :meth:`open_live` is called, ``send_json`` buffers messages in memory;
    afterwards messages pass straight through to the wrapped socket.

    :meth:`open_live` flushes the buffer, dropping any entry whose stream id is
    ``<=`` the highest id already delivered by the replay (exactly-once dedup),
    then flips to pass-through with no ``await`` between the final empty-buffer
    check and the flip — so no live event can slip past un-forwarded.
    """

    def __init__(self, ws: Any) -> None:
        """Wrap *ws* in a buffering (not-yet-live) forwarder.

        Args:
            ws: The accepted Starlette WebSocket to forward live events to.
        """
        self._ws = ws
        self._live = False
        self._pending: list[dict[str, Any]] = []

    async def send_json(self, msg: dict[str, Any]) -> None:
        """Forward *msg* to the socket if live, otherwise buffer it.

        Called by :meth:`ConnectionRegistry.broadcast` during fan-out.  Buffering
        is a synchronous append (no ``await``), so while replay is streaming no
        concurrent socket write can occur.

        Args:
            msg: The live message to forward or buffer.
        """
        if self._live:
            await self._ws.send_json(msg)
        else:
            self._pending.append(msg)

    async def open_live(self, floor_id: str | None) -> None:
        """Flush buffered live events (deduped) and switch to pass-through.

        Drains ``_pending`` in batches — each ``await`` may let the relay append
        more, so the drain loops until the buffer is empty.  Entries whose id is
        ``<= floor_id`` were already delivered by the replay and are dropped.

        Args:
            floor_id: The highest stream id delivered during replay, or ``None``
                when no replay ran (nothing to dedup against).
        """
        while self._pending:
            batch = self._pending
            self._pending = []
            for msg in batch:
                if floor_id is not None and _stream_id_le(str(msg["id"]), floor_id):
                    continue
                await self._ws.send_json(msg)
        # No await between the empty-buffer check above and this flip: atomic.
        self._live = True
