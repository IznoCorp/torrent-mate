"""``/api/v1/events``: the v1 event stream, a WebSocket.

The one v1 route outside :func:`~personalscraper.http_v1.perimeter.v1_perimeter`, which
authorises requests: a socket is refused by a close code, and authorised again at every
delivery (:mod:`personalscraper.http_v1.relay_registry`, ``EVENT_RIGHTS``). The protocol is
v0's: accept, then read the cookie, ``ws.hello``, the replay after ``?last_id=``, then live,
``ws.ping`` and 4401. One addition: the hello names the stream's newest entry (``last_id``), which
a client holding no cursor adopts, so that a reconnection before any event still reads the gap;
and says ``gap`` when the client's cursor is older than what the stream keeps.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from personalscraper.app.build_info import BUILD_INFO
from personalscraper.app.relay import _ReplayGuard, cursor_is_lost, last_entry_id, replay_events
from personalscraper.app.services import AppServices
from personalscraper.http_v1.event_rights import admit
from personalscraper.http_v1.perimeter import is_cross_origin
from personalscraper.http_v1.relay_registry import CLIENT_GONE, SESSION_REFUSED_CODE, AddressedRegistry
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.logger import get_logger

log = get_logger("http_v1.events")

router = APIRouter()

#: The close code of a handshake from another origin (a policy violation).
_CROSS_ORIGIN_CODE = 1008


@contextmanager
def _handshake() -> Iterator[None]:
    """Read the server's ``OSError`` as the client gone, as Starlette does once a socket is accepted.

    Yields:
        Nothing; the body answers the handshake.

    Raises:
        WebSocketDisconnect: The client left before it was answered.
    """
    try:
        yield
    except OSError as exc:
        raise WebSocketDisconnect(code=1006) from exc


@router.websocket("/events")
async def events(websocket: WebSocket, last_id: str | None = Query(None)) -> None:
    """Stream the events the signed-in account may read.

    A handshake from another origin is refused before the socket opens: a browser sends the
    cookie from a sibling subdomain. Then the socket is accepted BEFORE the cookie is read,
    so a refusal reaches the browser as a 4401 close and not as an opaque 1006.

    A page may close at any moment, under the accept, a send or a close: its socket ends there, and
    that is no error. Anything else that fails leaves the route, and the server logs it.

    Args:
        websocket: The incoming socket.
        last_id: The last stream id the client saw; what came after it is replayed, under the
            same rights and fields as live delivery.
    """
    try:
        await _serve(websocket, last_id)
    except CLIENT_GONE:
        log.debug("v1_events_client_gone")


async def _serve(websocket: WebSocket, last_id: str | None) -> None:
    """Answer the handshake, then stream until the socket ends.

    Args:
        websocket: The incoming socket.
        last_id: The last stream id the client saw.

    Raises:
        WebSocketDisconnect: The client left.
    """
    if is_cross_origin(websocket):
        with _handshake():
            await websocket.close(code=_CROSS_ORIGIN_CODE)
        return
    with _handshake():
        await websocket.accept()
    services: AppServices = websocket.app.state.services
    registry: AddressedRegistry = websocket.app.state.relay_registry

    token = websocket.cookies.get(SESSION_COOKIE)
    session_id = await asyncio.to_thread(services.sessions.live_session_id, token) if token else None
    actor = await asyncio.to_thread(services.sessions.actor_of, session_id) if session_id is not None else None
    if session_id is None or actor is None:
        await websocket.close(code=SESSION_REFUSED_CODE)
        return
    pool = websocket.app.state.redis
    stream_key = websocket.app.state.config.web.stream_key
    # Read before the socket is registered: nothing this socket is sent comes before it.
    head = await last_entry_id(pool, stream_key) if pool is not None else None
    hello: dict[str, str | bool] = {"build_commit": BUILD_INFO.commit}
    if head:
        hello["last_id"] = head

    # Registered before the replay: what arrives meanwhile is buffered, then flushed once.
    guard = _ReplayGuard(websocket)
    registry.add(websocket, sink=guard, session_id=session_id)
    try:
        # A client with no cursor is replayed from the head it is told, so an entry that landed
        # before the registration is not lost. Read before the hello leaves: what is published
        # once the client has it is delivered live, once.
        after = last_id or head
        replayed = await replay_events(pool, stream_key, after) if after and pool is not None else []
        # What the replay cannot give back is said, so the client reads everything again instead of
        # keeping screens no event will ever refresh.
        if last_id and pool is not None and await cursor_is_lost(pool, stream_key, last_id):
            hello["gap"] = True
        await websocket.send_json({"type": "ws.hello", "data": hello})
        floor: str | None = None
        for message in replayed:
            admitted = admit(message, actor)
            if admitted is not None:
                await websocket.send_json(admitted)
            floor = str(message["id"])
        await guard.open_live(floor)
        while True:
            # A client's frames are its pongs: read and ignored, text or binary.
            if (await websocket.receive())["type"] == "websocket.disconnect":
                return
    finally:
        registry.discard(websocket)
