"""``HttpTransport.post_form_once``: one multipart request, never retried.

A publication cannot be undone: whatever comes back, one request leaves, and the caller learns the
status and the body, or which of two things happened (:class:`NotSent`, :class:`Unanswered`).

Nothing here leaves the machine: the answers are served by ``responses``, and the network failures
by a socket on the loopback or by a patched resolver, so that the exceptions classified are the ones
``requests`` and ``urllib3`` really raise.
"""

from __future__ import annotations

import gzip
import logging
import socket
import struct
import threading
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import requests
import responses
import structlog

from personalscraper.api.transport._auth import ApiKeyAuth, NoAuth
from personalscraper.api.transport._http import FormAnswer, HttpTransport, NotSent, Unanswered
from personalscraper.api.transport._policy import AuthMethod, CircuitPolicy, RetryPolicy, TransportPolicy
from personalscraper.core.event_bus import EventBus

BASE = "https://tracker.example"
PATH = "/api/torrents"
KEY = "SENTINEL-upload-key-4f1c9a"
FIELDS = {"title": "Some.Release.2020.1080p.WEB-DL-GRP", "categoryId": "1"}
FILES = {"torrent": ("release.torrent", b"d4:infod6:lengthi1eee", "application/x-bittorrent")}


def _transport(base_url: str = BASE, auth: AuthMethod | None = None, **overrides: Any) -> HttpTransport:
    """Build a transport with a tracker's own policy shape: key in the query, three attempts.

    Args:
        base_url: Where the transport points.
        auth: Another auth than the query-key one.
        **overrides: Other :class:`TransportPolicy` fields.

    Returns:
        A transport that ignores the environment's proxies.
    """
    kwargs: dict[str, Any] = {
        "provider_name": "t",
        "base_url": base_url,
        "auth": auth or ApiKeyAuth(KEY, param="apikey", location="query"),
        "retry": RetryPolicy(max_attempts=3, initial_wait=0.001, max_wait=0.01),
        "circuit": CircuitPolicy(failure_threshold=1, cooldown_seconds=300.0),
    }
    kwargs.update(overrides)
    transport = HttpTransport(TransportPolicy(**kwargs), event_bus=EventBus())
    transport._session.trust_env = False
    return transport


def _send(transport: HttpTransport, **timeouts: float) -> FormAnswer:
    """Post the form with the key as a Bearer header."""
    return transport.post_form_once(PATH, FIELDS, FILES, header="Authorization", prefix="Bearer ", **timeouts)


#: The four ways a publication's answer goes wrong, as ``responses`` serves them.
_OUTCOMES: dict[str, dict[str, Any]] = {
    "read timeout": {"body": requests.ReadTimeout("read timed out")},
    "502": {"status": 502, "body": "<html>Bad Gateway</html>"},
    "429": {"status": 429, "json": {"message": "slow down"}},
    "connection reset": {"body": requests.ConnectionError("connection reset by peer")},
}


# -- One request, whatever comes back -------------------------------------------


@pytest.mark.parametrize("outcome", list(_OUTCOMES))
def test_one_request_leaves_whatever_comes_back(outcome: str) -> None:
    """A slow, failing, throttling or dropped answer is never a reason to send again."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", **_OUTCOMES[outcome])
        try:
            _send(_transport())
        except Unanswered:
            pass

        assert len(mock.calls) == 1


@pytest.mark.parametrize("outcome", ["read timeout", "502", "429"])
def test_the_engines_other_post_sends_three_times(outcome: str) -> None:
    """``post`` retries these, so a publication may not go through it."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", **_OUTCOMES[outcome])
        with pytest.raises(Exception):  # noqa: B017 — only the count matters here
            _transport().post(PATH, {"title": "x"})

        assert len(mock.calls) == 3


@pytest.mark.parametrize("status", [200, 201, 302, 400, 401, 403, 409, 429, 500, 502, 503])
def test_every_status_is_handed_back(status: int) -> None:
    """The transport judges nothing: the publisher reads the status and the body."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=status, body="words", headers={"Location": f"{BASE}/else"})

        assert _send(_transport()) == FormAnswer(status=status, body="words")
        assert len(mock.calls) == 1, "a redirect is not followed"


def test_the_trackers_error_word_reaches_the_caller() -> None:
    """``{"error": …}`` is what draupnirr and v3x answer; ``post`` loses it."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=409, json={"error": "duplicate_content"})

        answer = _send(_transport())

    assert answer.status == 409
    assert "duplicate_content" in answer.body


def test_neither_a_refusal_nor_a_silence_opens_the_search_circuit() -> None:
    """With a threshold of one, the searches still pass after both."""
    transport = _transport()
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=401)
        mock.add(responses.POST, f"{BASE}{PATH}", body=requests.ReadTimeout())
        mock.add(responses.GET, f"{BASE}/search", json={"ok": True})
        _send(transport)
        with pytest.raises(Unanswered):
            _send(transport)

        assert transport.get("/search") == {"ok": True}


def test_an_open_search_circuit_does_not_hold_the_form_back() -> None:
    """The publication does not go through the searches' breaker either."""
    transport = _transport()
    transport._circuit.record_failure(requests.ConnectionError("down"))
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=201)

        assert _send(transport).status == 201


# -- What leaves -----------------------------------------------------------------


def test_the_form_is_multipart_with_the_key_in_the_header_only() -> None:
    """Fields and file travel as parts; no query parameter carries anything."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=201)
        _send(_transport())
        sent = mock.calls[0].request

    assert sent.url == f"{BASE}{PATH}"
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert sent.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    body = sent.body
    assert isinstance(body, bytes)
    assert b'name="title"\r\n\r\nSome.Release.2020.1080p.WEB-DL-GRP' in body
    assert b'name="torrent"; filename="release.torrent"' in body
    assert b"d4:infod6:lengthi1eee" in body
    assert KEY.encode() not in body


def test_ten_seconds_to_connect_and_two_minutes_to_answer() -> None:
    """The defaults."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", status=201)
        _send(_transport())
        kwargs = mock.calls[0].request.req_kwargs  # type: ignore[attr-defined]

    assert kwargs["timeout"] == (10.0, 120.0)


def test_a_policy_without_an_api_key_is_refused_before_any_request() -> None:
    """There is no key to put in the header: a programming error."""
    with responses.RequestsMock() as mock:
        with pytest.raises(TypeError):
            _send(_transport(auth=NoAuth()))

        assert len(mock.calls) == 0


# -- Not sent, or unanswered -----------------------------------------------------


@contextmanager
def _server(behaviour: str | bytes) -> Iterator[tuple[str, list[bytes]]]:
    """Serve one loopback socket that takes the whole request, then misbehaves.

    Args:
        behaviour: ``"reset"`` drops the connection, ``"silent"`` never answers, and bytes are
            written back as the raw answer.

    Yields:
        The base URL, and the requests received (one entry per connection).
    """
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.05)
    received: list[bytes] = []
    held: list[socket.socket] = []
    stop = threading.Event()

    def _serve() -> None:
        while not stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            connection.settimeout(2.0)
            data = b""
            while not data.rstrip().endswith(b"--"):  # the multipart's closing boundary
                chunk = connection.recv(65536)
                if not chunk:
                    break
                data += chunk
            received.append(data)
            if isinstance(behaviour, bytes):
                connection.sendall(behaviour)
                connection.close()
            elif behaviour == "reset":
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                connection.close()
            else:
                held.append(connection)

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}", received
    finally:
        stop.set()
        thread.join(timeout=5)
        for connection in held:
            connection.close()
        listener.close()


@pytest.mark.parametrize("behaviour", ["reset", "silent"])
def test_a_request_that_left_and_got_nothing_is_unanswered(behaviour: str) -> None:
    """The tracker has the body: it may be online, so this is never « not sent »."""
    with _server(behaviour) as (base, received):
        with pytest.raises(Unanswered):
            _send(_transport(base), read_s=0.5)

    assert len(received) == 1
    assert b"d4:infod6:lengthi1eee" in received[0]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(b"HTTP/1.1 302 Found\r\nLocation: http://[oops/x\r\n", id="unparsable Location"),
        pytest.param(b"HTTP/1.1 302 Found\r\nLocation: /torrents/\xe9t\xe9\r\n", id="latin-1 Location"),
    ],
)
def test_an_answer_that_cannot_be_read_is_unanswered(answer: bytes) -> None:
    """``requests`` raises outside its own exceptions once the form has left: still one outcome."""
    with _server(answer + b"Content-Length: 2\r\nConnection: close\r\n\r\nok") as (base, received):
        with pytest.raises(Unanswered):
            _send(_transport(base))

    assert len(received) == 1


def _raw_answer(status: int, header: str, body: bytes, length: int | None = None) -> bytes:
    """Write one raw HTTP answer.

    Args:
        status: The status of the first line.
        header: One more header line, without its end.
        body: The body's bytes, as they go on the wire.
        length: The announced length, when it is not the body's.

    Returns:
        The bytes a stand-in writes back.
    """
    announced = len(body) if length is None else length
    head = f"HTTP/1.1 {status} X\r\n{header}\r\nContent-Length: {announced}\r\nConnection: close\r\n\r\n"
    return head.encode("latin-1") + body


_BAD_CHARSET = "Content-Type: text/plain; charset=undefined"
_GZIP = "Content-Encoding: gzip"
#: A gzip stream whose checksum is wrong.
_BAD_CRC = gzip.compress(b"ok")[:-8] + bytes(4) + gzip.compress(b"ok")[-4:]


@pytest.mark.parametrize(
    ("status", "header", "body", "words"),
    [
        pytest.param(201, _BAD_CHARSET, b"ok", "ok", id="201 charset"),
        pytest.param(201, "Content-Type: text/plain; charset=idna", b"\xe9t\xe9", "\ufffdt\ufffd", id="201 idna"),
        pytest.param(409, _BAD_CHARSET, b'{"error": "duplicate"}', '{"error": "duplicate"}', id="409 charset"),
        pytest.param(200, _GZIP, b"plain", "", id="200 gzip that is not"),
        pytest.param(201, "Content-Encoding: deflate", b"\xff" * 8, "", id="201 deflate junk"),
        pytest.param(201, _GZIP, _BAD_CRC, "", id="201 gzip bad CRC"),
        pytest.param(401, _GZIP, b"plain", "", id="401 gzip that is not"),
        pytest.param(302, _GZIP, b"plain", "", id="302 gzip that is not"),
        pytest.param(503, _BAD_CHARSET, b"later", "later", id="503 charset"),
    ],
)
def test_a_received_status_is_kept_when_the_body_cannot_be_decoded(
    status: int, header: str, body: bytes, words: str
) -> None:
    """The status says what happened; the body is only details, replaced or left empty."""
    with _server(_raw_answer(status, header, body)) as (base, received):
        answer = _send(_transport(base))

    assert answer == FormAnswer(status=status, body=words)
    assert len(received) == 1


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(_raw_answer(201, "Content-Type: text/plain", b"ok", length=50), id="shorter than announced"),
        pytest.param(_raw_answer(201, _GZIP, gzip.compress(b"ok" * 50)[:12], length=500), id="cut gzip"),
        pytest.param(
            b"HTTP/1.1 201 X\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n10\r\nok",
            id="cut chunk",
        ),
    ],
)
def test_a_body_cut_short_by_the_network_is_unanswered(answer: bytes) -> None:
    """A status followed by a lost connection is not an answer."""
    with _server(answer) as (base, received):
        with pytest.raises(Unanswered) as raised:
            _send(_transport(base))

    _assert_key_free(raised.value)
    assert len(received) == 1


def test_an_error_of_no_known_family_is_unanswered_too() -> None:
    """Whatever the libraries raise: the outcomes are three, and the key stays out of them."""
    transport = _transport()

    def _fail(*_args: Any, **_kwargs: Any) -> None:
        raise Exception(f"Bearer {KEY}")

    transport._session.post = _fail  # type: ignore[assignment]

    with pytest.raises(Unanswered) as raised:
        _send(transport)

    _assert_key_free(raised.value)


def test_a_key_that_cannot_be_written_in_a_header_stays_out_of_what_is_raised() -> None:
    """A pasted zero-width space: ``http.client``'s own error holds the whole header."""
    with _server("silent") as (base, _received):
        transport = _transport(base, auth=ApiKeyAuth(f"{KEY}\u200b", param="apikey", location="query"))
        with pytest.raises(Unanswered) as raised:
            _send(transport, read_s=0.5)

    _assert_key_free(raised.value)


def test_a_refused_connection_is_not_sent() -> None:
    """Nothing listens: nothing left."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    with pytest.raises(NotSent):
        _send(_transport(f"http://127.0.0.1:{port}"))


def test_an_unresolved_host_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """No address, no connection."""

    def _no_address(*_args: Any, **_kwargs: Any) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "unknown host")

    monkeypatch.setattr(socket, "getaddrinfo", _no_address)

    with pytest.raises(NotSent):
        _send(_transport("http://tracker.invalid"))


def test_a_connect_timeout_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """The connection was never made."""

    def _too_slow(*_args: Any, **_kwargs: Any) -> None:
        raise TimeoutError("timed out")

    monkeypatch.setattr("urllib3.util.connection.create_connection", _too_slow)

    with pytest.raises(NotSent):
        _send(_transport("http://127.0.0.1:9"))


@pytest.mark.parametrize(
    "error",
    [
        requests.ReadTimeout(),
        requests.ConnectionError("connection aborted"),
        requests.exceptions.SSLError("eof"),
        requests.exceptions.ProxyError("proxy"),
        requests.exceptions.ChunkedEncodingError("cut"),
        OSError("broken"),
    ],
)
def test_every_other_silence_is_unanswered(error: Exception) -> None:
    """Only a connection that was never made proves that nothing left."""
    with responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", body=error)
        with pytest.raises(Unanswered):
            _send(_transport())


# -- The key stays in the header -------------------------------------------------


def _assert_key_free(raised: BaseException) -> None:
    """Assert that nothing a handler of *raised* can read holds the key.

    Args:
        raised: What ``post_form_once`` raised.
    """
    assert raised.__cause__ is None
    assert raised.__context__ is None, "the original error would still be reachable, key and all"
    assert KEY not in "".join(traceback.format_exception(raised))
    assert KEY not in repr(raised)


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 201, "body": f"echo {KEY}"},
        {"status": 401, "body": f"<html>bad key {KEY}</html>"},
        {"body": requests.ConnectionError(f"failed with header Bearer {KEY}")},
        {"body": requests.exceptions.InvalidHeader(f"invalid header value 'Bearer {KEY}'")},
    ],
)
def test_the_key_is_in_no_url_log_line_or_exception_text(
    answer: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """A sentinel planted as the key is found in the request's header and nowhere else."""
    caplog.set_level(logging.DEBUG)
    shown = ""
    with structlog.testing.capture_logs() as events, responses.RequestsMock() as mock:
        mock.add(responses.POST, f"{BASE}{PATH}", **answer)
        try:
            result = _send(_transport())
        except (NotSent, Unanswered) as exc:
            _assert_key_free(exc)
        else:
            shown = repr(result)
        sent = mock.calls[0].request

    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in str(sent.url)
    logged = f"{events}{caplog.text}"
    assert "api_form_post" in logged, "the log lines were captured, so their silence means something"
    assert BASE not in logged
    assert KEY not in logged
    assert KEY not in shown
