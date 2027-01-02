"""An address the server fetches because an outside answer named it stays on the public Internet.

Names are resolved by a double: no test here reaches the network.
"""

from __future__ import annotations

import gzip
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import requests
import responses

from personalscraper.api.transport import _outbound
from personalscraper.api.transport._auth import NoAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import CircuitPolicy, RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.core.event_bus import EventBus
from personalscraper.scraper.artwork import ArtworkDownloader

_NAMES = {
    "public.example": "93.184.216.34",
    "inside.example": "192.168.1.20",
    "nas.lan": "192.168.1.30",
    "localhost": "127.0.0.1",
}


@pytest.fixture(autouse=True)
def _names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve the invented names above, and an address written as itself.

    Args:
        monkeypatch: pytest's.
    """

    def resolve(host: str, port: int, *_args: Any, **_kwargs: Any) -> list[tuple[Any, ...]]:
        """Answer as ``socket.getaddrinfo`` does.

        Args:
            host: The name.
            port: The port.
            *_args: Ignored.
            **_kwargs: Ignored.

        Returns:
            The one address of the name.
        """
        address = _NAMES.get(host, host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(_outbound, "_resolve", resolve, raising=False)


def _transport(base_url: str) -> HttpTransport:
    """A tracker's transport on a configured address.

    Args:
        base_url: The address the settings hold.

    Returns:
        The transport, which tries once.
    """
    policy = TransportPolicy(
        provider_name="tracker",
        base_url=base_url,
        auth=NoAuth(),
        retry=RetryPolicy(max_attempts=1, initial_wait=0.0, max_wait=0.0),
        circuit=CircuitPolicy(failure_threshold=5, cooldown_seconds=60),
        rate_limit=RateLimitPolicy(requests_per_second=0),
    )
    return HttpTransport(policy, event_bus=EventBus())


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/x",
        "http://localhost/x",
        "http://10.0.0.1/x",
        "http://169.254.169.254/latest",
        "http://inside.example/x",
        "http://[::1]/x",
        "http://[fd00::1]/x",
        "http://[::ffff:127.0.0.1]/x",
        "http://[64:ff9b::7f00:1]/x",
        "http://0.0.0.0/x",
        "http://100.64.0.1/x",
        "http://[::7f00:1]/x",
        "http://[::ffff:0:7f00:1]/x",
        "http://[fec0::1]/x",
        "http://[2002:7f00:1::]/x",
    ],
)
@responses.activate
def test_a_download_address_inside_the_network_is_refused(url: str) -> None:
    """Nothing is sent to an address of this machine or of its private network."""
    responses.add(responses.GET, url, body=b"secret")

    with pytest.raises(ValueError, match="refused"):
        _transport("https://public.example").get_bytes(url)

    assert len(responses.calls) == 0


@responses.activate
def test_a_redirect_inside_the_network_is_not_followed() -> None:
    """Each hop of a redirect is judged as the first address is."""
    responses.add(
        responses.GET, "https://public.example/t", status=302, headers={"Location": "http://127.0.0.1:8080/admin"}
    )
    responses.add(responses.GET, "http://127.0.0.1:8080/admin", body=b"secret")

    with pytest.raises(ValueError, match="refused"):
        _transport("https://public.example").get_bytes("/t")

    assert [call.request.url for call in responses.calls] == ["https://public.example/t"]


@responses.activate
def test_the_configured_host_may_live_on_the_local_network() -> None:
    """The host the settings name is asked wherever it is, under any port."""
    responses.add(responses.GET, "http://nas.lan:9117/dl/1", body=b"torrent")

    assert _transport("http://nas.lan:9117").get_bytes("http://nas.lan:9117/dl/1") == b"torrent"


@pytest.mark.parametrize("url", ["http://127.0.0.1/p.jpg", "file:///etc/hosts", "http://inside.example/p.jpg"])
@responses.activate
def test_an_artwork_address_inside_the_network_is_refused(url: str, tmp_path: Path) -> None:
    """An image address comes from a provider's answer: only http(s) on the public Internet."""
    if url.startswith("http"):
        responses.add(responses.GET, url, body=b"secret")

    with pytest.raises(requests.RequestException):
        ArtworkDownloader().download_image(url, tmp_path / "poster.jpg")

    assert len(responses.calls) == 0


@responses.activate
def test_an_image_heavier_than_any_poster_is_not_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The body is counted as it comes, and dropped past the ceiling."""
    monkeypatch.setattr("personalscraper.scraper.artwork._MOST_IMAGE_BYTES", 1024, raising=False)
    responses.add(responses.GET, "https://public.example/p.jpg", body=b"\xff\xd8" + b"x" * 4096)

    with pytest.raises(requests.RequestException, match="heavier"):
        ArtworkDownloader().download_image("https://public.example/p.jpg", tmp_path / "poster.jpg")

    assert not (tmp_path / "poster.jpg").exists()


def test_an_unreadable_configured_address_trusts_no_host_and_breaks_nothing() -> None:
    """A mistyped address of the settings fails its own requests, never what builds the client."""
    session = requests.Session()

    _outbound.guard_session(session, trusted_url="http://[not-an-address")

    with pytest.raises(requests.exceptions.RequestException):
        session.get("http://[not-an-address")


@contextmanager
def _a_server(answer: Callable[[socket.socket], None]) -> Iterator[int]:
    """Serve one connection on this machine.

    Args:
        answer: What writes the answer once the request has arrived.

    Yields:
        The port.
    """
    with socket.create_server(("127.0.0.1", 0)) as door:
        door.settimeout(5)

        def serve() -> None:
            """Take the one connection, and answer if something was asked."""
            try:
                taken, _ = door.accept()
                with taken:
                    if taken.recv(4096):
                        answer(taken)
            except OSError:
                return

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        yield door.getsockname()[1]
        thread.join(5)


def test_the_address_connected_to_is_judged_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name that answers otherwise at the connection is sent nothing."""
    asked: list[bool] = []
    with _a_server(lambda _taken: asked.append(True)) as port:
        real = socket.getaddrinfo
        monkeypatch.setattr(socket, "getaddrinfo", lambda _host, *rest, **named: real("127.0.0.1", *rest, **named))
        session = requests.Session()
        _outbound.guard_session(session)

        with pytest.raises(_outbound.OutboundRefused, match="refused"):
            session.get(f"http://public.example:{port}/x", timeout=5)

    assert asked == []


def test_an_answer_sent_drop_by_drop_ends_at_its_deadline() -> None:
    """The time is counted as the bytes come, not once a whole chunk has."""

    def drip(taken: socket.socket) -> None:
        """Send a body one byte at a time.

        Args:
            taken: The connection.
        """
        taken.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\n\r\n")
        for _ in range(40):
            taken.sendall(b"x")
            time.sleep(0.1)

    with _a_server(drip) as port:
        session = requests.Session()
        _outbound.guard_session(session, trusted_url="http://127.0.0.1", max_bytes=1024, deadline_s=0.3)
        began = time.monotonic()

        with pytest.raises(_outbound.OutboundRefused, match="slower"):
            session.get(f"http://127.0.0.1:{port}/x", timeout=5)

        assert time.monotonic() - began < 2


def test_a_compressed_answer_is_read_whole() -> None:
    """A body is handed back decoded, and counted so."""
    body = gzip.compress(b"poster" * 50_000)

    def send(taken: socket.socket) -> None:
        """Send the compressed body.

        Args:
            taken: The connection.
        """
        head = f"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: {len(body)}\r\n\r\n"
        taken.sendall(head.encode() + body)

    with _a_server(send) as port:
        session = requests.Session()
        _outbound.guard_session(session, trusted_url="http://127.0.0.1", max_bytes=1_000_000, deadline_s=5)

        assert session.get(f"http://127.0.0.1:{port}/x", timeout=5).content == b"poster" * 50_000
