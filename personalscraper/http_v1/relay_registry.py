"""The v1 relay's open sockets: each under the session that opened it, re-read before every send.

A socket is held by its session's key, never by its cookie value: a session in use rotates
its value (:mod:`personalscraper.app.accounts.sessions`), and the value the socket was opened
with stops signing in while the session lives on. The session is read again before every
delivery and at every ping, so a sign-out, a revocation or a role change bites at once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ids import SessionId
from personalscraper.app.relay import BROADCAST_SEND_TIMEOUT, PING_INTERVAL
from personalscraper.http_v1.event_rights import admit, requirement_of
from personalscraper.logger import get_logger

log = get_logger("http_v1.relay")

#: The close code of a socket whose session is missing or over: the interface stops reconnecting.
SESSION_REFUSED_CODE: Final = 4401

#: The close code of a socket an event could not be delivered to: the interface reconnects and
#: replays from the last id it read, so nothing is lost silently.
_UNDELIVERED_CODE: Final = 1011

#: What a socket raises once its client left, or once the server closed it: no failure of the server.
CLIENT_GONE: Final = (WebSocketDisconnect, WebSocketDisconnected)

#: Reads a session's actor now, or ``None`` once it ended.
type SessionResolver = Callable[[SessionId], Actor | None]


@dataclass(frozen=True)
class _Connection:
    """One open socket.

    Attributes:
        sink: Where its events are sent: the socket, or the buffer that holds them during its replay.
        session_id: The session that opened it.
    """

    sink: Any
    session_id: SessionId


class AddressedRegistry:
    """The open v1 sockets, and the one rule each event is delivered through."""

    def __init__(self, resolve: SessionResolver) -> None:
        """Start with no socket.

        Args:
            resolve: Reads a session's actor; blocking (it reads ``app.db``), run off the loop.
        """
        self._resolve = resolve
        self._connections: dict[Any, _Connection] = {}

    @property
    def count(self) -> int:
        """How many sockets are open."""
        return len(self._connections)

    def add(self, socket: Any, *, sink: Any, session_id: SessionId) -> None:
        """Register an accepted socket.

        Args:
            socket: The accepted socket, which pings and the refusal go to.
            sink: Where its events go.
            session_id: The session that opened it.
        """
        self._connections[socket] = _Connection(sink=sink, session_id=session_id)

    def discard(self, socket: Any) -> None:
        """Forget a socket; idempotent.

        Args:
            socket: The socket.
        """
        self._connections.pop(socket, None)

    async def broadcast(self, message: dict[str, Any]) -> None:
        """Deliver one stream entry to each socket that may read it; never raises.

        Args:
            message: The entry as ``app.relay.read_stream_loop`` reads it.
        """
        # An unmapped type reaches nobody: no session is read for it.
        if requirement_of(message["type"]) is None:
            return
        for socket, connection in list(self._connections.items()):
            actor = await self._actor(socket, connection)
            if actor is None:
                continue
            admitted = admit(message, actor)
            if admitted is not None:
                await self._send(socket, connection.sink, admitted)

    async def ping(self) -> None:
        """Ping every socket whose session lives, and close the others; never raises."""
        for socket, connection in list(self._connections.items()):
            if await self._actor(socket, connection) is not None:
                await self._send(socket, socket, {"type": "ws.ping"})

    async def ping_forever(self) -> None:
        """Ping every :data:`PING_INTERVAL` seconds, until cancelled."""
        while True:
            await asyncio.sleep(PING_INTERVAL)
            await self.ping()

    async def _actor(self, socket: Any, connection: _Connection) -> Actor | None:
        """The socket's actor now; a socket with none is closed.

        Args:
            socket: The socket.
            connection: Its registration.

        Returns:
            The actor, or ``None``: the session ended (4401), or could not be read (1011).
        """
        try:
            actor = await asyncio.to_thread(self._resolve, connection.session_id)
        except Exception:  # a store that cannot be read refuses this socket, never the fan-out
            log.warning("v1_relay_session_unreadable", exc_info=True)
            await self._drop(socket, _UNDELIVERED_CODE)
            return None
        if actor is None:
            await self._drop(socket, SESSION_REFUSED_CODE)
        return actor

    async def _send(self, socket: Any, sink: Any, message: dict[str, Any]) -> None:
        """Send one message; a socket that stalls or fails is dropped.

        Args:
            socket: The socket, as registered.
            sink: Where the message goes.
            message: The message.
        """
        try:
            await asyncio.wait_for(sink.send_json(message), timeout=BROADCAST_SEND_TIMEOUT)
        except CLIENT_GONE:
            log.info("v1_relay_client_gone")
            await self._drop(socket, _UNDELIVERED_CODE)
        except Exception as exc:  # noqa: BLE001 — any send failure drops that client, which connects again
            log.warning("v1_relay_client_dropped", error=type(exc).__name__, detail=str(exc))
            await self._drop(socket, _UNDELIVERED_CODE)

    async def _drop(self, socket: Any, code: int) -> None:
        """Forget a socket and close it.

        Args:
            socket: The socket.
            code: The close code.
        """
        self.discard(socket)
        try:
            await asyncio.wait_for(socket.close(code=code), timeout=BROADCAST_SEND_TIMEOUT)
        except Exception:
            log.debug("v1_relay_close_failed", exc_info=True)
