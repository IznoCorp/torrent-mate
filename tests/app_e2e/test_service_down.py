"""The download client cut, then given back: what the page says meanwhile, and that it comes back with no reload."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests.app_e2e.conftest import OfflineProviders, SeededLibrary, running, seed

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

pytestmark = pytest.mark.app_e2e

#: The longest the page waits before it asks again by itself the second time, with the server's own margin.
_BACK_MS: Final = 60_000

_SILENT: Final = "qBittorrent is not answering."
_NOTHING: Final = "Nothing in progress on any tracker."


class _Client:
    """A download client on a local port, that a test cuts and gives back."""

    def __init__(self) -> None:
        """Listen, silent."""
        self.down = True
        client = self

        class Answers(BaseHTTPRequestHandler):
            """The few calls the page's reads make."""

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 — the base class's name
                """Say nothing."""

            def answer(self) -> None:
                """Close the connection while cut; else sign in, and hold no torrent."""
                self.rfile.read(int(self.headers.get("content-length") or 0))
                if client.down:
                    self.close_connection = True
                    return
                text = {"login": b"Ok.", "version": b"v5.0.0", "webapiVersion": b"2.11.2", "info": b"[]"}
                body = text.get(self.path.split("?")[0].rsplit("/", 1)[-1], b"{}")
                self.send_response(200)
                self.send_header("content-type", "application/json" if body[:1] in b"[{" else "text/plain")
                self.send_header("content-length", str(len(body)))
                self.send_header("set-cookie", "SID=invented; path=/")
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = answer

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Answers)
        self._server.daemon_threads = True
        self.port: int = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        """Stop listening."""
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def client() -> Iterator[_Client]:
    """The download client, cut.

    Yields:
        It.
    """
    held = _Client()
    try:
        yield held
    finally:
        held.close()


def test_a_page_opened_while_the_client_is_cut_comes_back_by_itself(
    client: _Client,
    test_config: Config,
    published_client: Path,
    context: BrowserContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It says the client silent and counts nothing; the client back, the list is there with no reload and no tap."""
    monkeypatch.setenv("QBIT_USERNAME", "invented")
    monkeypatch.setenv("QBIT_PASSWORD", "invented")
    entry = TorrentClientEntry(host="127.0.0.1", port=client.port)
    config = test_config.model_copy(
        update={
            "web": test_config.web.model_copy(update={"cookie_secure": False}),
            "torrent": test_config.torrent.model_copy(
                update={"active": "qbittorrent", "clients": {"qbittorrent": entry}}
            ),
        }
    )
    token = seed(config, SeededLibrary())
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
        interface=published_client,
        providers=OfflineProviders(),  # type: ignore[arg-type]
    )
    with running(app) as origin:
        context.add_cookies([{"name": SESSION_COOKIE, "value": token, "url": origin}])
        page = context.new_page()
        page.goto(f"{origin}/trackers")
        page.get_by_text(_SILENT).wait_for()
        assert page.locator("[data-trackers-selector]").inner_text().strip() == "All trackers"

        client.down = False

        page.get_by_text(_NOTHING).wait_for(timeout=_BACK_MS)
        assert page.get_by_text(_SILENT).count() == 0
