"""What several looks at a torrent client that is down write to the log file.

A real qBittorrent client over a real closed port, and the log file as the supervisor writes it: each look used to
write a whole traceback per reader, so tens of megabytes a day for as long as the client stayed down.
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

import personalscraper.logger as logger_module
from personalscraper.acquire._reswitch import record_client_connection
from personalscraper.api.torrent import TorrentUnreachableError, qbittorrent
from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.app.supervisor import watching
from personalscraper.app.tunnels.lifts import _probed
from personalscraper.app.tunnels.probes import EngineLiftProbes
from personalscraper.core.outages import OUTAGES

#: Seconds between two looks: longer than the real cadence, so that a few of them make hours.
_CADENCE_S = 600


class _Clock:
    """The seconds the outage's durations are counted in.

    Attributes:
        now: The instant read.
    """

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """Read the instant.

        Returns:
            It.
        """
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """Count the outages' time by hand.

    Args:
        monkeypatch: The test's own.

    Returns:
        The clock.
    """
    clock = _Clock()
    monkeypatch.setattr(OUTAGES, "_clock", clock)
    return clock


@pytest.fixture
def written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[dict[str, Any]]]:
    """Write the log to a folder of the test's, and the sign-ins' lock too.

    Args:
        tmp_path: The folder.
        monkeypatch: The test's own.

    Returns:
        The reading of every line written.
    """
    monkeypatch.setattr(logger_module, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(qbittorrent, "lockout_path", lambda: tmp_path / "lockout")
    logger_module.configure_logging()
    return lambda: [json.loads(line) for line in (tmp_path / "personalscraper.json").read_text().splitlines()]


class _Server(http.server.HTTPServer):
    """A Web UI that answers one status to everything.

    Attributes:
        status: It.
    """

    status = 200


class _Handler(http.server.BaseHTTPRequestHandler):
    """Answers the server's status, with an empty listing."""

    def do_GET(self) -> None:  # noqa: N802 — the library's name
        """Answer one request."""
        assert isinstance(self.server, _Server)
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        body = b"Ok." if self.path.endswith("login") else b"{}" if self.path.endswith("transfer/info") else b"[]"
        self.send_response(self.server.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET  # noqa: N815 — the library's name

    def log_message(self, format: str, *args: object) -> None:
        """Say nothing on the console.

        Args:
            format: The library's format.
            *args: Its values.
        """


@pytest.fixture
def web_ui() -> Iterator[_Server]:
    """Serve a Web UI on a free port of this machine.

    Yields:
        It.
    """
    server = _Server(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


def _client(port: int) -> QBitClient:
    """Build a client that reaches nothing yet, as the supervisor's.

    Args:
        port: Its port.

    Returns:
        The client.
    """
    return QBitClient("127.0.0.1", port, "someone", "something")


@pytest.fixture
def closed_port() -> int:
    """Name a port nothing listens on.

    Returns:
        It.
    """
    server = _Server(("127.0.0.1", 0), _Handler)
    server.server_close()
    return int(server.server_port)


def _look(client: Any) -> None:
    """Read the client as one watch cycle does: the poll, the lifts, the connection.

    Args:
        client: The client.
    """
    watching._poll_completed(client)
    probes = EngineLiftProbes(MagicMock(), torrent_client=client, registry=None)
    _probed(None, 1, lambda: probes.held(frozenset({"a" * 40})))
    record_client_connection(MagicMock(), client, 0.0, cadence_s=_CADENCE_S)


def test_a_long_outage_is_a_start_a_line_an_hour_and_an_end(
    clock: _Clock, written: Callable[[], list[dict[str, Any]]], closed_port: int, web_ui: _Server
) -> None:
    """Two hours of looks at a client that refuses the connection, then one that answers: four short lines."""
    down = _client(closed_port)
    for look in range(13):
        clock.now = look * _CADENCE_S
        _look(down)
    clock.now += _CADENCE_S
    _look(_client(web_ui.server_port))

    lines = [line for line in written() if line["level"] == "warning"]
    size = len(json.dumps(lines))
    assert size < 4000
    assert [line["event"] for line in lines] == [
        "service_outage_started",
        "service_outage_lasts",
        "service_outage_lasts",
        "service_outage_ended",
    ]
    assert all(line["service"] == "qbittorrent" for line in lines)
    assert [line.get("cause") for line in lines[:3]] == ["connection_refused"] * 3
    assert "Connection refused" in lines[0]["error"]
    assert [line["lasted_s"] for line in lines[1:]] == [3600, 7200, 7800]
    assert lines[3]["failed_reads"] == 3 * 13
    assert "Traceback" not in json.dumps(lines)


@pytest.mark.parametrize(
    "read",
    [watching._poll_completed, lambda client: record_client_connection(MagicMock(), client, 0.0)],
    ids=["poll", "connection"],
)
def test_the_first_read_that_succeeds_ends_the_outage(
    written: Callable[[], list[dict[str, Any]]], closed_port: int, web_ui: _Server, read: Callable[[Any], object]
) -> None:
    """The watcher off, or its poll late: whichever reader the client answers first says it."""
    read(_client(closed_port))
    read(_client(web_ui.server_port))

    said = [line["event"] for line in written() if line["level"] == "warning"]
    assert said == ["service_outage_started", "service_outage_ended"]


def test_a_client_that_answers_unavailable_is_an_outage_and_a_new_cause_is_said(
    clock: _Clock, written: Callable[[], list[dict[str, Any]]], closed_port: int, web_ui: _Server
) -> None:
    """A port refused, then a Web UI answering 503 while it starts: one outage, its new cause said at once."""
    _look(_client(closed_port))
    web_ui.status = 503
    _look(_client(web_ui.server_port))

    said = [(line["event"], line["cause"]) for line in written() if line["level"] == "warning"]
    assert said == [("service_outage_started", "connection_refused"), ("service_outage_lasts", "http_503")]


@pytest.mark.parametrize("status", [404, 500])
def test_an_answer_that_is_no_outage_keeps_its_traceback(
    written: Callable[[], list[dict[str, Any]]], web_ui: _Server, status: int
) -> None:
    """A client that answers, and wrongly, is a fault to look into: every look says where it comes from."""
    web_ui.status = status
    client = _client(web_ui.server_port)
    _look(client)
    _look(client)

    faults = [line for line in written() if line["event"] in ("watcher_poll_error", "tunnel.lift_probe_failed")]
    assert len(faults) == 4
    assert all("Traceback" in line["exception"] and line["error"] for line in faults)
    assert not [line for line in written() if line["event"].startswith("service_outage")]


def test_an_unexpected_error_of_a_probe_keeps_its_traceback(written: Callable[[], list[dict[str, Any]]]) -> None:
    """A fault of the code, met while the client is down, is not taken for the outage."""
    OUTAGES.silent("qbittorrent", ConnectionRefusedError())

    def broken() -> bool:
        """Fail as a fault of the code does.

        Raises:
            KeyError: Always.
        """
        raise KeyError("hash")

    assert _probed(None, 1, broken) is None

    (fault,) = [line for line in written() if line["event"] == "tunnel.lift_probe_failed"]
    assert "KeyError: 'hash'" in fault["exception"]


def test_the_listing_of_the_downloads_under_way_shares_the_outage(
    clock: _Clock, written: Callable[[], list[dict[str, Any]]], closed_port: int
) -> None:
    """The client goes between the poll's two readings: the second one says it, on the same outage."""
    down = _client(closed_port)
    assert watching._poll_pending(down, frozenset()) is None
    assert watching._poll_completed(down) is None

    assert [line["event"] for line in written() if line["level"] == "warning"] == ["service_outage_started"]


def test_the_listing_of_the_downloads_under_way_keeps_a_fault_s_traceback(
    written: Callable[[], list[dict[str, Any]]], web_ui: _Server
) -> None:
    """A wrong answer to the second reading is told whole."""
    web_ui.status = 500
    assert watching._poll_pending(_client(web_ui.server_port), frozenset()) is None

    (fault,) = [line for line in written() if line["event"] == "watcher_active_downloads_poll_error"]
    assert "Traceback" in fault["exception"]


def test_an_outage_s_cause_is_a_timeout_or_a_client_s_own_word() -> None:
    """The causes no closed port gives: a silence past the limit, a refused sign-in, no detail at all."""
    from personalscraper.api.torrent import TorrentAuthError
    from personalscraper.core.outages import outage_cause

    unreachable = TorrentUnreachableError(provider="qbittorrent", http_status=0, message="no answer")
    assert outage_cause(unreachable) == "unreachable"
    unreachable.__cause__ = TimeoutError("timed out")
    assert outage_cause(unreachable) == "timeout"
    assert outage_cause(TorrentAuthError(provider="qbittorrent", http_status=403, message="banned")) == "http_403"
    assert outage_cause(ValueError("not a listing")) is None
