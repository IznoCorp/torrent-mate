"""The v1 relay, ``/api/v1/events``: who may open it, and which events each account receives (K1 P1-8)."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import AsyncIterator, Iterator, MutableMapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from personalscraper.acquire.events import GrabSucceeded, PreprodPurgeCompleted, RatioMeasured
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.events import AccountRightsChanged, RightsChangeCause
from personalscraper.app.accounts.ids import SessionId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.accounts.sessions import SessionService
from personalscraper.app.build_info import BUILD_INFO
from personalscraper.app.services import AppServices
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, event_to_envelope
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.http_v1 import app as v1_module
from personalscraper.http_v1 import relay_registry
from personalscraper.http_v1.app import V1_PREFIX, create_v1_app, v1_lifespan
from personalscraper.http_v1.relay_registry import AddressedRegistry
from personalscraper.http_v1.routes import events as events_route
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.subscribers.redis_stream import build_redis_publisher

_ADDRESS = f"{V1_PREFIX}/events"
_REFUSED = 4401


def _grab() -> GrabSucceeded:
    """An event every signed-in account receives, naming a torrent it must not carry out."""
    return GrabSucceeded(media_ref=None, info_hash="a" * 40, source_tracker="lacale", category=None, tags=())


def _ratio() -> RatioMeasured:
    """An event only ``trackers.view`` receives."""
    return RatioMeasured(tracker="lacale", observed_ratio=1.5, target_ratio=1.0)


class _Relay:
    """A v1 application serving, its relay reading the test's own stream."""

    def __init__(self, client: TestClient, services: AppServices, config: Config) -> None:
        """Keep what a test drives.

        Args:
            client: The client of the application, its lifespan entered.
            services: The application's services.
            config: The configuration naming the stream.
        """
        self.client = client
        self.services = services
        self.config = config
        self._stream = redis.Redis.from_url(config.web.redis_url, decode_responses=True)
        self._numbers = itertools.count(1)

    def sign_in(self, *rights: Right) -> tuple[str, str]:
        """Open a session on a new account of a new role.

        Args:
            *rights: The rights the role carries.

        Returns:
            The account's id and the session's cookie value.
        """
        number = next(self._numbers)
        self.services.app_store.roles.insert_role(
            Role(id=f"role-{number}", name=f"Role {number}", kind=RoleKind.ORDINARY, rights=frozenset(rights)),
            now=1.0,
        )
        self.services.app_store.accounts.insert_account(
            Account(
                id=f"account-{number}",
                name=f"Account {number}",
                email=f"account-{number}@example.org",
                avatar="",
                role_id=f"role-{number}",
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
            )
        )
        return f"account-{number}", self.services.sessions.open(f"account-{number}", user_agent="pytest")

    def publish(self, event: Event) -> str:
        """Add an event to the stream, as a publisher does.

        Args:
            event: The event.

        Returns:
            Its stream id.
        """
        return str(
            self._stream.xadd(
                self.config.web.stream_key,
                {"envelope": json.dumps(event_to_envelope(event)), "origin": "web:1"},
            )
        )

    def socket(self, token: str | None, *, query: str = "", headers: dict[str, str] | None = None) -> Any:
        """Open the relay with a session cookie.

        Args:
            token: The v1 session value, or ``None`` for no cookie.
            query: A query string, ``?`` included.
            headers: Further handshake headers.

        Returns:
            The test client's websocket context.
        """
        sent = dict(headers or {})
        if token is not None:
            sent["cookie"] = f"{SESSION_COOKIE}={token}"
        return self.client.websocket_connect(f"{_ADDRESS}{query}", headers=sent)


@pytest.fixture
def relay(test_config: Config, make_v1_services: Any) -> Iterator[_Relay]:
    """A served v1 application whose lifespan runs the relay over the fake stream.

    Args:
        test_config: The synthetic configuration.
        make_v1_services: The services factory.

    Yields:
        The harness.
    """
    services = make_v1_services()
    v1_app = create_v1_app(test_config, Settings(_env_file=None), services)  # type: ignore[call-arg]

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Enter v1's lifespan, as a hosting application does."""
        async with v1_lifespan(v1_app):
            yield

    parent = FastAPI(lifespan=lifespan)
    parent.mount(V1_PREFIX, v1_app)
    with TestClient(parent) as client:
        yield _Relay(client, services, test_config)


def _hello(socket: WebSocketTestSession) -> str:
    """Read the hello the server greets with, and answer the stream position it names."""
    message = socket.receive_json()
    position = str(message["data"].pop("last_id"))
    assert message == {"type": "ws.hello", "data": {"build_commit": BUILD_INFO.commit}}
    return position


def _close_code(socket: WebSocketTestSession) -> int:
    """Read until the server closes the socket, past any ping, and answer its code."""
    with pytest.raises(WebSocketDisconnect) as closed:
        while True:
            assert socket.receive_json()["type"] == "ws.ping"
    return closed.value.code


def test_no_cookie_is_accepted_then_closed_4401(relay: _Relay) -> None:
    """Accept, then close: the browser reads 4401 and stops reconnecting."""
    with relay.socket(None) as socket:
        assert _close_code(socket) == _REFUSED


def test_v0s_cookie_alone_is_refused(relay: _Relay) -> None:
    """v1 never reads ``tm_session``."""
    _, token = relay.sign_in()

    with relay.socket(None, headers={"cookie": f"tm_session={token}"}) as socket:
        assert _close_code(socket) == _REFUSED


def test_a_revoked_session_is_refused(relay: _Relay) -> None:
    """A signed-out cookie opens nothing."""
    _, token = relay.sign_in()
    relay.services.sessions.close(token)

    with relay.socket(token) as socket:
        assert _close_code(socket) == _REFUSED


def test_another_origin_is_refused_before_the_socket_opens(relay: _Relay) -> None:
    """A page of another origin (a sibling subdomain sends the cookie) reads nothing."""
    _, token = relay.sign_in()

    with pytest.raises(WebSocketDisconnect), relay.socket(token, headers={"origin": "http://other.example.org"}):
        pass


def test_the_interfaces_own_origin_is_greeted(relay: _Relay) -> None:
    """The same origin is the interface itself."""
    _, token = relay.sign_in()

    with relay.socket(token, headers={"origin": "http://testserver"}) as socket:
        _hello(socket)


def test_an_unmapped_type_is_not_relayed(relay: _Relay) -> None:
    """Deny by default (O-K1-5 = A); the mapped event behind it proves the loop runs."""
    _, token = relay.sign_in(*Right)
    with relay.socket(token) as socket:
        _hello(socket)

        relay.publish(PreprodPurgeCompleted(purged=1, kept=0, dry_run=True))
        relay.publish(_grab())

        assert socket.receive_json()["type"] == "GrabSucceeded"


def test_a_right_not_held_receives_nothing(relay: _Relay) -> None:
    """An event asks the right its page's read asks."""
    _, without = relay.sign_in(Right.LIBRARY_READ)
    _, with_it = relay.sign_in(Right.TRACKERS_VIEW)
    with relay.socket(without) as refused, relay.socket(with_it) as served:
        _hello(refused)
        _hello(served)

        relay.publish(_ratio())
        relay.publish(_grab())

        assert [served.receive_json()["type"] for _ in range(2)] == ["RatioMeasured", "GrabSucceeded"]
        assert refused.receive_json()["type"] == "GrabSucceeded"


def test_no_name_leaves_with_an_event(relay: _Relay) -> None:
    """The stream carries the signal and what a rule reads: no medium, path, hash or account."""
    _, token = relay.sign_in()
    with relay.socket(token) as socket:
        _hello(socket)

        grab_id = relay.publish(_grab())
        dispatch_id = relay.publish(
            ItemDispatched(
                item="Film (2000)",
                target_disk=Path("/disk"),
                category_id="movies",
                action="merged",
                target_path=Path("/disk/Film (2000)"),
            )
        )

        assert socket.receive_json() == {"id": grab_id, "type": "GrabSucceeded", "data": {}}
        assert socket.receive_json() == {"id": dispatch_id, "type": "ItemDispatched", "data": {"action": "merged"}}


def test_e8_reaches_the_accounts_it_lists_alone(relay: _Relay) -> None:
    """No account learns another's rights moved, and the list of accounts stays on the server."""
    listed, listed_token = relay.sign_in()
    _, other_token = relay.sign_in()
    with relay.socket(listed_token) as concerned, relay.socket(other_token) as other:
        _hello(concerned)
        _hello(other)

        relay.publish(
            AccountRightsChanged(account_ids=(listed, "account-nobody"), cause=RightsChangeCause.ROLE_ASSIGNED)
        )
        relay.publish(_grab())

        first = concerned.receive_json()
        assert (first["type"], first["data"]) == ("AccountRightsChanged", {})
        assert other.receive_json()["type"] == "GrabSucceeded"


def test_a_replay_applies_the_same_filter(relay: _Relay) -> None:
    """A reconnect with ``?last_id=`` reads the gap under the same rights and the same fields."""
    _, token = relay.sign_in(Right.LIBRARY_READ)
    cursor = relay.publish(_grab())
    relay.publish(_ratio())
    relay.publish(PreprodPurgeCompleted(purged=1, kept=0, dry_run=True))
    relay.publish(AccountRightsChanged(account_ids=("account-nobody",), cause=RightsChangeCause.ROLE_RENAMED))
    missed = relay.publish(_grab())

    with relay.socket(token, query=f"?last_id={cursor}") as socket:
        _hello(socket)
        assert socket.receive_json() == {"id": missed, "type": "GrabSucceeded", "data": {}}

        after = relay.publish(_grab())

        assert socket.receive_json()["id"] == after


def test_a_right_removed_stops_an_open_sockets_events(relay: _Relay) -> None:
    """The actor is read again at every delivery: a role that lost a right is fed no more of it."""
    account, token = relay.sign_in(Right.TRACKERS_VIEW)
    roles = relay.services.app_store.roles
    with relay.socket(token) as socket:
        _hello(socket)
        relay.publish(_ratio())
        assert socket.receive_json()["type"] == "RatioMeasured"

        roles.update_role(account.replace("account", "role"), name=None, rights=frozenset(), now=2.0)
        relay.publish(_ratio())
        relay.publish(_grab())

        assert socket.receive_json()["type"] == "GrabSucceeded"


def test_what_arrives_during_a_replay_follows_it_exactly_once(relay: _Relay, monkeypatch: pytest.MonkeyPatch) -> None:
    """The socket is registered before the replay: live entries wait for its end, those it sent are dropped."""
    _, token = relay.sign_in()
    cursor = relay.publish(_grab())
    missed = relay.publish(_grab())
    real_replay, real_broadcast = events_route.replay_events, AddressedRegistry.broadcast
    during: list[str] = []
    broadcasted = asyncio.Event()

    async def broadcast(registry: AddressedRegistry, message: dict[str, Any]) -> None:
        """Deliver, and tell once the last entry of the replay's window went through."""
        await real_broadcast(registry, message)
        # The second alone: the first is also broadcast, while the list holds it only.
        if len(during) == 2 and message["id"] == during[1]:
            broadcasted.set()

    async def replay(*args: Any) -> list[dict[str, Any]]:
        """Replay with one entry landing before the read (read twice) and one after (live alone)."""
        during.append(relay.publish(_grab()))
        messages = await real_replay(*args)
        during.append(relay.publish(_grab()))
        await asyncio.wait_for(broadcasted.wait(), timeout=5)
        return messages

    monkeypatch.setattr(AddressedRegistry, "broadcast", broadcast)
    monkeypatch.setattr(events_route, "replay_events", replay)

    with relay.socket(token, query=f"?last_id={cursor}") as socket:
        _hello(socket)
        received = [socket.receive_json()["id"] for _ in range(3)]
        after = relay.publish(_grab())
        received.append(socket.receive_json()["id"])

    assert received == [missed, *during, after]


def test_the_hello_names_where_the_stream_stands(relay: _Relay) -> None:
    """A client with no cursor adopts it, and reconnecting reads what happened while it was gone."""
    _, token = relay.sign_in()
    with relay.socket(token) as socket:
        assert _hello(socket) == "0-0"
    head = relay.publish(_grab())
    with relay.socket(token) as socket:
        assert _hello(socket) == head
    missed = relay.publish(_grab())

    with relay.socket(token, query=f"?last_id={head}") as socket:
        _hello(socket)
        assert socket.receive_json()["id"] == missed


def test_a_cursor_the_stream_no_longer_holds_is_said_a_gap(relay: _Relay) -> None:
    """The entries after it were trimmed: the hello says so, and what is kept is still replayed."""
    _, token = relay.sign_in()
    cursor = relay.publish(_grab())
    relay.publish(_grab())
    kept = [relay.publish(_grab()) for _ in range(2)]
    relay._stream.xtrim(relay.config.web.stream_key, maxlen=2, approximate=False)

    with relay.socket(token, query=f"?last_id={cursor}") as socket:
        assert socket.receive_json()["data"] == {
            "build_commit": BUILD_INFO.commit,
            "last_id": kept[-1],
            "gap": True,
        }
        assert [socket.receive_json()["id"] for _ in kept] == kept


@pytest.mark.parametrize("cursor", ["9999999999999-0", "not-an-id"])
def test_a_cursor_past_the_stream_or_unreadable_is_a_gap(relay: _Relay, cursor: str) -> None:
    """A Redis that lost its stream begins another: the client's cursor is ahead of all it holds."""
    _, token = relay.sign_in()
    relay.publish(_grab())

    with relay.socket(token, query=f"?last_id={cursor}") as socket:
        assert socket.receive_json()["data"]["gap"] is True


def test_a_cursor_over_an_emptied_stream_is_a_gap(relay: _Relay) -> None:
    """Redis restarted with nothing kept."""
    _, token = relay.sign_in()

    with relay.socket(token, query="?last_id=1700000000000-0") as socket:
        assert socket.receive_json()["data"]["gap"] is True


def test_events_dropped_are_said_to_every_account_live_and_replayed(relay: _Relay) -> None:
    """``ws.gap`` names nothing, so no right filters it; an entry a publisher wrote after Redis came back."""
    _, token = relay.sign_in()
    cursor = relay.publish(_grab())
    fields = {"envelope": json.dumps({"_type": "ws.gap", "data": {}}), "type": "ws.gap", "origin": "web:1"}
    with relay.socket(token) as socket:
        _hello(socket)
        said = str(relay._stream.xadd(relay.config.web.stream_key, fields))  # type: ignore[arg-type]
        assert socket.receive_json() == {"id": said, "type": "ws.gap", "data": {}}

    with relay.socket(token, query=f"?last_id={cursor}") as socket:
        _hello(socket)
        assert socket.receive_json() == {"id": said, "type": "ws.gap", "data": {}}


def test_what_lands_before_the_socket_is_registered_still_reaches_it(
    relay: _Relay, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry added after the hello's position was read, and broadcast to no socket yet, is replayed."""
    _, token = relay.sign_in()
    real_head, real_broadcast = events_route.last_entry_id, AddressedRegistry.broadcast
    between: list[str] = []
    broadcasted = asyncio.Event()

    async def broadcast(registry: AddressedRegistry, message: dict[str, Any]) -> None:
        """Deliver, and tell once an entry went through."""
        await real_broadcast(registry, message)
        broadcasted.set()

    async def head(*args: Any) -> str | None:
        """Read the position, then let one entry land and go through the relay."""
        position = await real_head(*args)
        between.append(relay.publish(_grab()))
        await asyncio.wait_for(broadcasted.wait(), timeout=5)
        return position

    monkeypatch.setattr(AddressedRegistry, "broadcast", broadcast)
    monkeypatch.setattr(events_route, "last_entry_id", head)

    with relay.socket(token) as socket:
        _hello(socket)
        assert socket.receive_json()["id"] == between[0]


@pytest.fixture
def quick_ping(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ping every tenth of a second; asked before ``relay``, so its first wait is the short one."""
    monkeypatch.setattr(relay_registry, "PING_INTERVAL", 0.1)


def test_a_ping_reaches_a_live_socket(quick_ping: None, relay: _Relay) -> None:
    """The interface's silence deadline is held off by the server's ping."""
    _, token = relay.sign_in()
    with relay.socket(token) as socket:
        _hello(socket)

        assert socket.receive_json() == {"type": "ws.ping"}


def test_a_sign_out_closes_the_socket_at_the_next_delivery(relay: _Relay) -> None:
    """A session that ended receives no event."""
    _, token = relay.sign_in()
    with relay.socket(token) as socket:
        _hello(socket)

        relay.services.sessions.close(token)
        relay.publish(_grab())

        assert _close_code(socket) == _REFUSED


def test_a_sign_out_closes_the_socket_at_the_next_ping(quick_ping: None, relay: _Relay) -> None:
    """With nothing to deliver, the ping closes it."""
    _, token = relay.sign_in()
    with relay.socket(token) as socket:
        _hello(socket)

        relay.services.sessions.close(token)

        assert _close_code(socket) == _REFUSED


def test_an_expired_session_signs_nobody_in_by_its_key(relay: _Relay) -> None:
    """The socket's read of its session honours the expiry a cookie's read does."""
    _, token = relay.sign_in()
    sessions = relay.services.sessions
    session_id = sessions.live_session_id(token)
    assert session_id is not None and sessions.actor_of(session_id) is not None
    row = relay.services.app_store.sessions.session(session_id)
    assert row is not None

    later = SessionService(relay.services.app_store, idle_days=1, clock=lambda: row.expires_at)

    assert later.actor_of(session_id) is None


def test_a_renewed_session_keeps_its_socket(relay: _Relay) -> None:
    """A session's value rotates while the interface is used: the socket follows the session, not the value."""
    _, token = relay.sign_in()
    session_id = relay.services.sessions.live_session_id(token)
    assert session_id is not None
    with relay.socket(token) as socket:
        _hello(socket)
        row = relay.services.app_store.sessions.session(session_id)
        assert row is not None
        assert relay.services.app_store.sessions.renew_session(
            session_id, seen_at=row.last_seen_at, token_hash="0" * 64, expires_at=row.expires_at, now=row.last_seen_at
        )

        relay.publish(_grab())

        assert socket.receive_json()["type"] == "GrabSucceeded"


def test_the_buss_own_publication_reaches_the_socket(relay: _Relay) -> None:
    """End to end: what the process's bus carries, its publisher streams and the relay delivers."""
    # Signed in before the publisher listens: the sign-in is an event too, and could reach the socket first.
    account, token = relay.sign_in()
    publisher = build_redis_publisher(relay.services.event_bus, relay.config.web, origin="web")
    assert publisher is not None
    try:
        with relay.socket(token) as socket:
            _hello(socket)

            relay.services.event_bus.emit(
                AccountRightsChanged(account_ids=(account,), cause=RightsChangeCause.ROLE_RIGHTS_CHANGED)
            )

            assert socket.receive_json()["type"] == "AccountRightsChanged"
    finally:
        publisher.close()


class _Socket:
    """A socket recording what it is sent, or failing every send."""

    def __init__(self, *, broken: bool = False) -> None:
        """Start empty.

        Args:
            broken: Whether every send raises.
        """
        self.sent: list[dict[str, Any]] = []
        self.closed: int | None = None
        self._broken = broken

    async def send_json(self, message: dict[str, Any]) -> None:
        """Record a message, or raise."""
        if self._broken:
            raise RuntimeError("gone")
        self.sent.append(message)

    async def close(self, code: int) -> None:
        """Record the close."""
        self.closed = code


def test_one_failing_socket_costs_the_others_nothing() -> None:
    """A session that cannot be read, or a socket that cannot be written, never stops the fan-out."""
    actor = Actor(
        account_id="a",
        name="A",
        role_id="r",
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )

    def resolve(session_id: SessionId) -> Actor | None:
        """Fail for session 1, sign the others in."""
        if session_id == 1:
            raise RuntimeError("the store is busy")
        return actor

    registry = AddressedRegistry(resolve)
    unreadable, broken, healthy = _Socket(), _Socket(broken=True), _Socket()
    for number, socket in enumerate((unreadable, broken, healthy), start=1):
        registry.add(socket, sink=socket, session_id=SessionId(number))

    asyncio.run(registry.broadcast({"id": "1-0", "type": "GrabSucceeded", "data": {"info_hash": "x"}}))

    assert (unreadable.sent, unreadable.closed, broken.closed) == ([], 1011, 1011)
    assert healthy.sent == [{"id": "1-0", "type": "GrabSucceeded", "data": {}}]
    assert registry.count == 1


class _StalledSocket(_Socket):
    """A socket that accepts a send and never finishes it."""

    async def send_json(self, message: dict[str, Any]) -> None:
        """Wait for ever."""
        await asyncio.Event().wait()


def test_a_stalled_socket_is_dropped_and_the_others_served(monkeypatch: pytest.MonkeyPatch) -> None:
    """A send is bounded: one client that reads nothing never holds the read loop."""
    monkeypatch.setattr(relay_registry, "BROADCAST_SEND_TIMEOUT", 0.05)
    actor = Actor(
        account_id="a",
        name="A",
        role_id="r",
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    registry = AddressedRegistry(lambda _session_id: actor)
    stalled, healthy = _StalledSocket(), _Socket()
    for number, socket in enumerate((stalled, healthy), start=1):
        registry.add(socket, sink=socket, session_id=SessionId(number))

    async def deliver() -> None:
        """Broadcast, failing rather than hanging if the send is not bounded."""
        await asyncio.wait_for(registry.broadcast({"id": "1-0", "type": "GrabSucceeded", "data": {}}), timeout=5)

    asyncio.run(deliver())

    assert (stalled.closed, registry.count) == (1011, 1)
    assert healthy.sent == [{"id": "1-0", "type": "GrabSucceeded", "data": {}}]


def test_the_relay_stops_with_the_application(
    test_config: Config, make_v1_services: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leaving the lifespan ends the ping and the read loop, and closes the stream's pool."""
    v1_app = create_v1_app(test_config, Settings(_env_file=None), make_v1_services())  # type: ignore[call-arg]
    tasks: dict[str, asyncio.Task[Any]] = {}
    closed: list[bool] = []
    real_pool, real_loop = v1_module.init_redis_pool, v1_module.read_stream_loop
    real_ping = AddressedRegistry.ping_forever

    def keep(name: str) -> None:
        """Keep the task that is running."""
        task = asyncio.current_task()
        assert task is not None
        tasks[name] = task

    async def pool(*args: Any) -> Any:
        """Build the pool, its closing recorded."""
        built = await real_pool(*args)
        real_close = built.aclose

        async def aclose() -> None:
            """Record, then close."""
            closed.append(True)
            await real_close()

        built.aclose = aclose
        return built

    async def read_loop(*args: Any) -> None:
        """The real read loop, its task kept."""
        keep("read")
        await real_loop(*args)

    async def ping_forever(registry: AddressedRegistry) -> None:
        """The real ping loop, its task kept."""
        keep("ping")
        await real_ping(registry)

    monkeypatch.setattr(v1_module, "init_redis_pool", pool)
    monkeypatch.setattr(v1_module, "read_stream_loop", read_loop)
    monkeypatch.setattr(AddressedRegistry, "ping_forever", ping_forever)

    async def serve() -> None:
        """Enter and leave the lifespan, and read what it left behind while the loop still runs."""
        async with v1_lifespan(v1_app):
            await asyncio.sleep(0)
            assert sorted(tasks) == ["ping", "read"]
        assert [task.done() for task in tasks.values()] == [True, True]
        assert (closed, v1_app.state.redis) == ([True], None)

    asyncio.run(serve())


def test_what_a_browser_sends_never_ends_its_socket(relay: _Relay) -> None:
    """A binary frame ended the relay with a ``KeyError``: any frame is a pong, read and ignored."""
    _, token = relay.sign_in(*Right)
    with relay.socket(token) as socket:
        _hello(socket)
        socket.send_bytes(b"\x00\x01")
        socket.send_text("pong")
        socket.send_bytes(b"")
        relay.publish(_grab())
        assert socket.receive_json()["type"] == "GrabSucceeded"


def _serve_a_gone_browser(relay: _Relay, token: str | None, *, gone_at: str, origin: str | None = None) -> list[str]:
    """Serve one socket whose browser leaves before the server's first message of a type.

    uvicorn raises an ``OSError`` for what it cannot hand over; Starlette turns it into a disconnection
    on an open socket only, and lets it through before the socket is accepted.

    Args:
        relay: The served application.
        token: The session's cookie value, or ``None``.
        gone_at: The ASGI message type that finds the browser gone.
        origin: The page's origin, or ``None``.

    Returns:
        The types the browser received before it left.
    """
    received: list[str] = []
    heard = iter([{"type": "websocket.connect"}])

    async def receive() -> dict[str, Any]:
        """The connection, then its end."""
        return next(heard, {"type": "websocket.disconnect", "code": 1006})

    async def send(message: MutableMapping[str, Any]) -> None:
        """Take the message, unless the browser is gone."""
        if message["type"] == gone_at:
            raise OSError("the client disconnected")
        received.append(message["type"])

    headers = [(b"host", b"testserver")]
    if token is not None:
        headers.append((b"cookie", f"{SESSION_COOKIE}={token}".encode()))
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    scope = {
        "type": "websocket",
        "path": _ADDRESS,
        "raw_path": _ADDRESS.encode(),
        "root_path": "",
        "scheme": "ws",
        "query_string": b"",
        "headers": headers,
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "subprotocols": [],
        "state": {},
    }
    assert relay.client.portal is not None
    relay.client.portal.call(relay.client.app, scope, receive, send)
    return received


@pytest.mark.parametrize(
    ("signed_in", "origin", "gone_at", "received"),
    [
        (False, None, "websocket.close", ["websocket.accept"]),
        (False, None, "websocket.accept", []),
        (True, "http://other.example.org", "websocket.close", []),
        (True, None, "websocket.send", ["websocket.accept"]),
    ],
    ids=["refused", "accepted", "cross-origin", "greeted"],
)
def test_a_browser_already_gone_is_no_error(
    relay: _Relay,
    caplog: pytest.LogCaptureFixture,
    signed_in: bool,
    origin: str | None,
    gone_at: str,
    received: list[str],
) -> None:
    """A page closed under the server's accept, send or close ends its socket, and nothing fails."""
    token = relay.sign_in()[1] if signed_in else None
    caplog.set_level("DEBUG")

    assert _serve_a_gone_browser(relay, token, gone_at=gone_at, origin=origin) == received

    assert [record for record in caplog.records if record.levelno > logging.INFO] == []


@pytest.mark.parametrize("failure", [RuntimeError("the store is broken"), OSError("the disk is gone")])
@pytest.mark.parametrize("step", ["session", "replay"])
def test_a_true_failure_still_leaves_the_route(
    relay: _Relay, monkeypatch: pytest.MonkeyPatch, step: str, failure: Exception
) -> None:
    """What is not the browser leaving reaches the server, which logs it as an error."""
    _, token = relay.sign_in()

    def fail(*_args: object, **_kwargs: object) -> None:
        """Fail as the step's own reading would."""
        raise failure

    if step == "session":
        monkeypatch.setattr(relay.services.sessions, "actor_of", fail)
    else:
        monkeypatch.setattr(events_route, "replay_events", fail)

    with pytest.raises(type(failure), match=str(failure)):
        _serve_a_gone_browser(relay, token, gone_at="nothing")


def test_a_socket_the_server_closed_during_the_replay_ends_quietly(
    relay: _Relay, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sign-out during the replay closes the socket: the hello that follows it is no failure."""
    _, token = relay.sign_in()
    opened: list[Any] = []
    add = AddressedRegistry.add

    def keep(registry: AddressedRegistry, socket: Any, *, sink: Any, session_id: SessionId) -> None:
        """Register the socket, and keep it."""
        opened.append(socket)
        add(registry, socket, sink=sink, session_id=session_id)

    async def closing(*_args: object, **_kwargs: object) -> list[dict[str, Any]]:
        """Close the socket as the registry does, and replay nothing."""
        await opened[0].close(code=_REFUSED)
        return []

    monkeypatch.setattr(AddressedRegistry, "add", keep)
    monkeypatch.setattr(events_route, "replay_events", closing)

    assert _serve_a_gone_browser(relay, token, gone_at="nothing") == ["websocket.accept", "websocket.close"]


def test_an_event_for_a_browser_already_gone_warns_of_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """A delivery that finds the page closed forgets the socket; one that fails otherwise still warns."""
    actor = Actor(
        account_id="a",
        name="A",
        role_id="r",
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    caplog.set_level("INFO")

    class _GoneSocket(_Socket):
        """A socket whose browser left."""

        async def send_json(self, message: dict[str, Any]) -> None:
            """Find the browser gone."""
            raise WebSocketDisconnect(code=1006)

    def warnings_of(socket: _Socket) -> int:
        """Deliver one event to the socket alone, and count what was logged above info."""
        caplog.clear()
        registry = AddressedRegistry(lambda _session_id: actor)
        registry.add(socket, sink=socket, session_id=SessionId(1))
        asyncio.run(registry.broadcast({"id": "1-0", "type": "GrabSucceeded", "data": {}}))
        assert registry.count == 0
        return sum(record.levelno > logging.INFO for record in caplog.records)

    assert (warnings_of(_GoneSocket()), warnings_of(_Socket(broken=True))) == (0, 1)


def test_an_entry_whose_type_is_no_name_stops_nothing() -> None:
    """A hand-written entry is unmapped: the read loop that hands it over never sees an error."""
    registry = AddressedRegistry(lambda _session_id: None)
    socket = _Socket()
    registry.add(socket, sink=socket, session_id=SessionId(1))

    asyncio.run(registry.broadcast({"id": "1-0", "type": ["not", "a", "name"], "data": {}}))

    assert (socket.sent, socket.closed, registry.count) == ([], None, 1)
