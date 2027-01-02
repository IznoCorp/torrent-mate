"""What the acts played from a panel stand on: a configuration of their own, a restart that happens, a screen read.

The server reads its settings and writes its secrets in the test's own temporary directory, its torrent client is a
fake, and a restart the interface asks for is made: the server is stopped and one started on the files as saved.
Every title and value here is invented.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest
import uvicorn

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app import torrent_session
from personalscraper.app.composition import record_configuration_boot
from personalscraper.app.configuration.restart import BootProcess, ConfigurationRestart
from personalscraper.conf.loader import load_config_dir
from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests.app_e2e import conftest as lane
from tests.unit.app.trackers.read_fixtures import FakeClient

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

_EXAMPLE_CONFIG: Final = Path(__file__).resolve().parents[2] / "config.example"

#: C411 switched on, with the policy its panel draws.
_C411_ON: Final = (
    "enabled: true,\n        economy: "
    '{ target_ratio: 2.0, min_ratio: 1.0, min_seed_time: "72h", alert_threshold: 1.2 },'
)


@pytest.fixture
def own_files(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give the server settings files and an env file of its own, C411 switched on, and a fake torrent client.

    Args:
        tmp_path: The test's directory.
        test_config: The configuration the server is built on.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The settings' directory.
    """
    target = tmp_path / "config"
    shutil.copytree(_EXAMPLE_CONFIG, target)
    trackers = target / "tracker.json5"
    trackers.write_text(trackers.read_text(encoding="utf-8").replace("enabled: false,", _C411_ON, 1), encoding="utf-8")
    env = tmp_path / "secrets.env"
    env.write_text("", encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(target))
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(env))
    monkeypatch.setattr(test_config, "tracker", load_config_dir(target).tracker)
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: FakeClient([]))
    return target


@dataclass
class Service:
    """The served application, which a restart takes down and brings back on the files as they are then.

    Attributes:
        config: The server's configuration, its trackers read again at each start.
        files: The settings' directory.
        interface: The published client.
        session: The Admin's session token.
    """

    config: Config
    files: Path
    interface: Path
    session: str
    asked: threading.Event = field(default_factory=threading.Event)
    origin: str = ""
    _server: uvicorn.Server | None = None
    _thread: threading.Thread | None = None
    _port: int = 0

    def start(self) -> None:
        """Serve the application on the files as they are now, and record what it started with."""
        config = self.config.model_copy(update={"tracker": load_config_dir(self.files).tracker})
        record_configuration_boot(config, BootProcess.WEB, config_dir=self.files, event_bus=EventBus())
        app = build_standalone_v1_app(
            config,
            Settings(_env_file=None),  # type: ignore[call-arg]
            event_bus=EventBus(),
            interface=self.interface,
            providers=lane.OfflineProviders(),  # type: ignore[arg-type]
        )
        # A restart takes the port it had: its former connections still close, which the lane's free-port search
        # would step over.
        self._port = self._port or lane._free_port()  # noqa: SLF001 — the lane's own range
        self._server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self._port, log_level="warning"))
        self._thread = threading.Thread(target=self._server.run, name="app-e2e-server", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            assert self._thread.is_alive() and time.monotonic() < deadline, f"no server on port {self._port}"
            time.sleep(0.05)
        self.origin = f"http://localhost:{self._port}"

    def stop(self) -> None:
        """Stop the server."""
        if self._server is not None and self._thread is not None:
            server, self._server = self._server, None
            # Its sockets are not waited on: a page holds a live connection open for as long as it stands.
            server.should_exit = server.force_exit = True
            self._thread.join(timeout=10)

    def restarted(self) -> None:
        """Make the restart the interface asked for, once it has asked."""
        assert self.asked.wait(10), "no restart was asked"
        self.stop()
        self.start()


@pytest.fixture
def service(
    own_files: Path, test_config: Config, published_client: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Service]:
    """Serve the application over the test's own files, restartable from the interface.

    Args:
        own_files: The settings' directory.
        test_config: The synthetic configuration.
        published_client: The served client.
        monkeypatch: Pytest's monkeypatch fixture.

    Yields:
        The service, started.
    """
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    token = lane.seed(config, lane.SeededLibrary())
    served = Service(config=config, files=own_files, interface=published_client, session=token)

    class _Spawned:
        def poll(self) -> int:
            return 0

    def spawn(_command: list[str]) -> _Spawned:
        # Nothing is run: PM2 is not here. The test makes the restart itself.
        served.asked.set()
        return _Spawned()

    assert ConfigurationRestart.__init__.__kwdefaults__ is not None
    monkeypatch.setitem(ConfigurationRestart.__init__.__kwdefaults__, "spawn", spawn)
    monkeypatch.setenv("PERSONALSCRAPER_PM2_SUPERVISOR", "invented-supervisor")
    monkeypatch.setenv("PERSONALSCRAPER_PM2_NAME", "invented-web")
    served.start()
    try:
        yield served
    finally:
        served.stop()


def observe(config: Config, tracker: str, *, downloaded: int, uploaded: int, at: int) -> None:
    """Write one reading of a tracker account's figures, as the stats poll does.

    Args:
        config: The server's configuration.
        tracker: Its name.
        downloaded: Bytes downloaded.
        uploaded: Bytes uploaded.
        at: When it was read.
    """
    from personalscraper.acquire.domain import TrackerObservation  # noqa: PLC0415 — beside its only use

    store = build_acquire_store(config.acquire)
    try:
        store.tracker_observations.append(
            TrackerObservation(
                tracker=tracker,
                observed_at=at,
                uploaded_bytes=uploaded,
                downloaded_bytes=downloaded,
                ratio=uploaded / downloaded,
            )
        )
    finally:
        store.close()


def _plain(text: str) -> str:
    """One line of what a screen says."""
    return " ".join(text.split())


class Screen:
    """One page of the Admin, read as it stands."""

    def __init__(self, page: Page, served: Any, name: str) -> None:
        """Hold the page.

        Args:
            page: The page.
            served: What holds the server's ``origin``.
            name: What its captures are named after.
        """
        self.page = page
        self.served = served
        self.name = name

    def go(self, address: str) -> None:
        """Open an address."""
        self.page.goto(self.served.origin + address)

    def said(self, part: str = "body") -> str:
        """Read the last of one part of the page, on one line."""
        return _plain(self.page.locator(part).last.inner_text())

    def until(self, *texts: str, part: str = "body", gone: tuple[str, ...] = ()) -> str:
        """Wait for a part of the page to say some texts, and no more some others.

        Args:
            *texts: What it must say.
            part: Its selector.
            gone: What it must not say.

        Returns:
            Its text.
        """
        from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: PLC0415 — the lane only

        try:
            self.page.wait_for_function(
                """([part, texts, gone]) => {
                  const found = [...document.querySelectorAll(part)].at(-1);
                  const said = (found?.innerText ?? "").replace(/\\s+/g, " ");
                  return found !== undefined && texts.every((one) => said.includes(one))
                    && !gone.some((one) => said.includes(one));
                }""",
                arg=[part, [_plain(one) for one in texts], [_plain(one) for one in gone]],
            )
        except PlaywrightTimeout:
            found = self.page.locator(part).count()
            raise AssertionError(
                f"{part} never said {texts} without {gone}: {self.said(part) if found else 'absent'!r}"
            ) from None
        return self.said(part)

    def tap(self, selector: str) -> None:
        """Tap a control, once what was just drawn has had the time to take a tap."""
        self.page.locator(selector).last.wait_for()
        self.page.wait_for_timeout(700)
        self.page.locator(selector).last.click()

    def keep(self, step: str) -> None:
        """Keep a picture where ``APP_E2E_SCREENS`` names a folder."""
        folder = os.environ.get("APP_E2E_SCREENS")
        if folder:
            self.page.wait_for_timeout(700)
            self.page.screenshot(path=f"{folder}/{self.name}-{step}.png")


@contextmanager
def screen(browser: Browser, served: Any, session: str, act: str, width: int = 390) -> Iterator[Screen]:
    """Open the Admin's page, in English, at a width.

    Args:
        browser: The lane's browser.
        served: What holds the server's ``origin``.
        session: The Admin's session token.
        act: What the captures are named after.
        width: The viewport's.

    Yields:
        The screen; a script error fails the test at the end.
    """
    context = browser.new_context(locale="en-US", viewport={"width": width, "height": 844 if width < 600 else 900})
    context.set_default_timeout(lane.PAGE_TIMEOUT_MS)
    context.add_cookies([{"name": SESSION_COOKIE, "value": session, "url": served.origin}])
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        yield Screen(page, served, f"{act}-{width}")
        assert errors == []
    finally:
        context.close()
