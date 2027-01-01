"""A Plex server of the tests' own, on this machine's loopback: it answers what it was told and keeps what it was asked.

Every test of the remote talks to this one, never to a real server. A request it was told nothing of answers 404, as
Plex does.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlsplit

__all__ = ["FakePlex", "Request", "fake_plex"]


@dataclass(frozen=True)
class Request:
    """One request the server received.

    Attributes:
        method: ``GET``, ``POST``, ``PUT`` or ``DELETE``.
        path: The path, without its query.
        query: The query parameters.
        headers: The headers, names lowered.
    """

    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]


@dataclass
class _Answer:
    status: int
    body: bytes
    content_type: str
    delay: float = 0.0


@dataclass
class FakePlex:
    """What the server answers, and what it was asked.

    Attributes:
        url: Its address, ``http://127.0.0.1:<port>``.
        requests: Every request received, in order.
    """

    url: str = ""
    requests: list[Request] = field(default_factory=list)
    _answers: dict[tuple[str, str], _Answer] = field(default_factory=dict)
    _serving: list[Callable[[Request], dict[str, Any] | tuple[int, bytes] | None]] = field(default_factory=list)

    def serve(self, answer: Callable[[Request], dict[str, Any] | tuple[int, bytes] | None]) -> None:
        """Have some requests answered by a function, for what changes as it is written to.

        Args:
            answer: Gives the ``MediaContainer`` of a request, or a status with XML bytes, or ``None`` to leave it
                to what was told.
        """
        self._serving.append(answer)

    def json(self, path: str, container: dict[str, Any], *, method: str = "GET", status: int = 200) -> None:
        """Answer a path with a ``MediaContainer`` in JSON.

        Args:
            path: The path.
            container: What the ``MediaContainer`` holds.
            method: The method answered.
            status: The status.
        """
        body = json.dumps({"MediaContainer": container}).encode()
        self._answers[(method, path)] = _Answer(status, body, "application/json")

    def raw(
        self,
        path: str,
        body: bytes = b"",
        *,
        method: str = "GET",
        status: int = 200,
        content_type: str = "text/xml",
        delay: float = 0.0,
    ) -> None:
        """Answer a path with bytes, late if asked.

        Args:
            path: The path.
            body: What is answered.
            method: The method answered.
            status: The status.
            content_type: The ``Content-Type``.
            delay: Seconds waited before answering.
        """
        self._answers[(method, path)] = _Answer(status, body, content_type, delay)

    def forget(self, path: str, *, method: str = "GET") -> None:
        """Answer 404 to a path again.

        Args:
            path: The path.
            method: The method.
        """
        self._answers.pop((method, path), None)

    def asked(self, path: str | None = None) -> list[Request]:
        """Give the requests received, those of one path when named.

        Args:
            path: The path.

        Returns:
            Them, in order.
        """
        return [one for one in self.requests if path is None or one.path == path]


@contextmanager
def fake_plex() -> Iterator[FakePlex]:
    """Serve a fake Plex for the time of a test.

    Yields:
        It.
    """
    fake = FakePlex()

    class _Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            parts = urlsplit(self.path)
            fake.requests.append(
                Request(
                    self.command,
                    parts.path,
                    dict(parse_qsl(parts.query, keep_blank_values=True)),
                    {name.lower(): value for name, value in self.headers.items()},
                )
            )
            answer = fake._answers.get((self.command, parts.path), _Answer(404, b"", "text/plain"))
            for serving in fake._serving:
                made = serving(fake.requests[-1])
                if isinstance(made, tuple):
                    answer = _Answer(made[0], made[1], "text/xml")
                    break
                if made is not None:
                    answer = _Answer(200, json.dumps({"MediaContainer": made}).encode(), "application/json")
                    break
            if answer.delay:
                time.sleep(answer.delay)
            try:
                self.send_response(answer.status)
                self.send_header("Content-Type", answer.content_type)
                self.send_header("Content-Length", str(len(answer.body)))
                self.end_headers()
                self.wfile.write(answer.body)
            except OSError:  # the caller gave up
                pass

        do_GET = do_POST = do_PUT = do_DELETE = _serve

        def log_message(self, format: str, *args: Any) -> None:
            """Say nothing."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    fake.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def captured_session(*, machine_id: str = "atv-1", state: str = "playing", rating_key: int = 901) -> dict[str, Any]:
    """One running direct play, in the shape captured on an Apple TV on 2027-01-01 (GET only; values invented).

    A direct play carries no ``TranscodeSession``; the codecs are on ``Media``, the decision on ``Part``.

    Args:
        machine_id: The player's identifier.
        state: What the player does.
        rating_key: The item.

    Returns:
        One entry of ``/status/sessions``' ``Metadata``.
    """
    return {
        "type": "episode",
        "ratingKey": str(rating_key),
        "key": f"/library/metadata/{rating_key}",
        "sessionKey": "4",
        "title": "The second",
        "grandparentTitle": "A show",
        "grandparentRatingKey": "900",
        "grandparentKey": "/library/metadata/900",
        "parentRatingKey": "899",
        "parentIndex": 1,
        "index": 2,
        "year": 2001,
        "duration": 1800000,
        "viewOffset": 61000,
        "viewCount": 1,
        "librarySectionID": "2",
        "Media": [
            {
                "id": 11,
                "audioCodec": "ac3",
                "videoCodec": "hevc",
                "bitrate": 2332,
                "container": "mkv",
                "videoResolution": "1080",
                "height": 1080,
                "width": 1920,
                "selected": True,
                "Part": [
                    {
                        "id": 12,
                        "decision": "directplay",
                        "selected": True,
                        "Stream": [
                            {"id": 7, "streamType": 1, "location": "direct", "height": 1080},
                            {"id": 8, "streamType": 2, "location": "direct", "selected": True, "displayTitle": "VF"},
                        ],
                    }
                ],
            }
        ],
        "User": {"id": "7", "title": "someone"},
        "Player": {
            "machineIdentifier": machine_id,
            "title": "Living room",
            "product": "Plex for Apple TV",
            "platform": "tvOS",
            "platformVersion": "27.2.1",
            "version": "2026.24.1",
            "state": state,
            "local": True,
            "relayed": False,
            "secure": True,
            "userID": 7,
            "playbackSessionId": "playback-1",
        },
        "Session": {"id": "session-1", "bandwidth": 2492, "location": "lan"},
    }
