"""``/api/v1/events``: the v1 event stream, a WebSocket.

The one v1 route outside :func:`~personalscraper.http_v1.perimeter.v1_perimeter`, which
authorises requests: a socket is refused by a close code, and authorised again at every
delivery (:mod:`personalscraper.http_v1.relay_registry`, ``EVENT_RIGHTS``). The protocol is
v0's: accept, then read the cookie, ``ws.hello``, the replay after ``?last_id=``, then live,
``ws.ping`` and 4401. One addition: the hello names the stream's newest entry (``last_id``), which
a client holding no cursor adopts, so that a reconnection before any event still reads the gap.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from personalscraper.app.build_info import BUILD_INFO
from personalscraper.app.relay import _ReplayGuard, last_entry_id, replay_events
from personalscraper.app.services import AppServices
from personalscraper.http_v1.event_rights import admit
from personalscraper.http_v1.perimeter import is_cross_origin
from personalscraper.http_v1.relay_registry import SESSION_REFUSED_CODE, AddressedRegistry
from personalscraper.http_v1.session_cookie import SESSION_COOKIE

router = APIRouter()

#: The close code of a handshake from another origin (a policy violation).
_CROSS_ORIGIN_CODE = 1008


@router.websocket("/events")
async def events(websocket: WebSocket, last_id: str | None = Query(None)) -> None:
    """Stream the events the signed-in account may read.

    A handshake from another origin is refused before the socket opens: a browser sends the
    cookie from a sibling subdomain. Then the socket is accepted BEFORE the cookie is read,
    so a refusal reaches the browser as a 4401 close and not as an opaque 1006.

    Args:
        websocket: The incoming socket.
        last_id: The last stream id the client saw; what came after it is replayed, under the
            same rights and fields as live delivery.
    """
    if is_cross_origin(websocket):
        await websocket.close(code=_CROSS_ORIGIN_CODE)
        return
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
    hello = {"build_commit": BUILD_INFO.commit} | ({"last_id": head} if head else {})

    # Registered before the replay: what arrives meanwhile is buffered, then flushed once.
    guard = _ReplayGuard(websocket)
    registry.add(websocket, sink=guard, session_id=session_id)
    try:
        # A client with no cursor is replayed from the head it is told, so an entry that landed
        # before the registration is not lost. Read before the hello leaves: what is published
        # once the client has it is delivered live, once.
        after = last_id or head
        replayed = await replay_events(pool, stream_key, after) if after and pool is not None else []
        await websocket.send_json({"type": "ws.hello", "data": hello})
        floor: str | None = None
        for message in replayed:
            admitted = admit(message, actor)
            if admitted is not None:
                await websocket.send_json(admitted)
            floor = str(message["id"])
        await guard.open_live(floor)
        while True:
            # A client's frames are its pongs: read and ignored.
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        # RuntimeError: a send or a read after the registry closed the socket 4401.
        pass
    finally:
        registry.discard(websocket)
