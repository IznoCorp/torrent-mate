"""The app e2e lane: the BUILT client against a seeded v1 server, driven by a real browser.

The app build (``npm run build:app`` in ``webui/design``: no mock layer) is
published as a deploy publishes it (``scripts/publish-interface.py``) and
served by the standalone v1 server itself, behind its session, beside ``/api/v1``, so every
request the client makes is answered by v1 — nothing simulates the server. Each test
gets a fresh ``tmp`` data directory, its own server on a free port above 9000, and the
owner seeded the way the design host's dev seed does it (``accounts create-owner``).

ONE FILE PER SURFACE, and the lane grows with the server: an operation v1 starts serving
gets its surface's file here, against the same fixtures.

The lane runs under the ``app_e2e`` marker only (``pytest -m app_e2e tests/app_e2e``),
because it needs the built client and Playwright's browsers; continuous integration
builds both in its own job.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
import uvicorn
from _pytest.faulthandler import fault_handler_stderr_fd_key
from fastapi import FastAPI

from personalscraper.api.metadata._base import MediaDetails, SearchResult
from personalscraper.app.accounts.credentials import OwnerPlexIdentity
from personalscraper.app.composition import build_app_services
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests._hang_guard import BROWSER_TEST_S, ended_when_stuck
from tests.unit.app.library.world import FakeClient, FixtureIndex

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Playwright

_REPOSITORY: Final = Path(__file__).resolve().parents[2]

#: The built client; ``npm run build:app`` writes it.
DIST: Final = _REPOSITORY / "webui" / "design" / "dist"

#: The ports this lane may take: above 9000, never a port the machine's hosts own.
_PORTS: Final = range(9100, 9400)
_PORTS_PER_WORKER: Final = 30

#: How long the server may take to come up or go down.
_SERVER_TIMEOUT_S: Final = 10.0

#: How long a page may take to show what a test waits for.
PAGE_TIMEOUT_MS: Final = 15_000

OWNER_EMAIL: Final = "owner@example.org"
OWNER_NAME: Final = "Server Owner"
OWNER_PASSWORD: Final = "Lane-owner fallback password 42"


@dataclass(frozen=True)
class SeededLibrary:
    """What the seed put in ``library.db``, for the library surface to find.

    Attributes:
        movie: The movie's title.
        show: The show's title.
    """

    movie: str = "Heat"
    show: str = "Outer Range"


@dataclass(frozen=True)
class AppServer:
    """A running server: the built client and v1, on one origin.

    Attributes:
        origin: ``http://localhost:<port>``.
        owner_session: A session token opened for the owner, for the surfaces that start signed in.
        library: What the seed put in the library.
    """

    origin: str
    owner_session: str
    library: SeededLibrary


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Iterator[None]:
    """Give each test of the lane a limit that ends its process, its fixtures included.

    Args:
        item: The test.

    Yields:
        To the test.

    Returns:
        What the run of the test answers.
    """
    # Past pytest's capture, whose own file goes with the process.
    stacks_to = item.config.stash.get(fault_handler_stderr_fd_key, 2)
    with ended_when_stuck(BROWSER_TEST_S, stacks_to=stacks_to):
        return (yield)


class SearchableClient(FakeClient):
    """The lane's TMDB and TVDB: their table, and the films its title search answers whatever is typed."""

    def search_movie(self, title: str, year: int | None = None) -> list[SearchResult]:
        """Answer every film of the table.

        Args:
            title: What is searched.
            year: The year searched.

        Returns:
            Them.
        """
        return [
            SearchResult(provider="tmdb", provider_id=film.provider_id, title=film.title, year=film.year)
            for film in self.movies.values()
        ]

    def search_tv(self, title: str, year: int | None = None) -> list[SearchResult]:
        """Answer no show.

        Args:
            title: What is searched.
            year: The year searched.

        Returns:
            Nothing.
        """
        return []

    def search_series(self, title: str, year: int | None = None) -> list[SearchResult]:
        """Answer no show, as TVDB's client names its search.

        Args:
            title: What is searched.
            year: The year searched.

        Returns:
            Nothing.
        """
        return []


class OfflineProviders:
    """The metadata providers of the lane: they answer from a table, never from the network.

    The lane holds no provider key, here or in continuous integration, and a medium's sheet is read
    from its provider.
    """

    def __init__(self) -> None:
        """Hold TMDB's answers for the seeded movie and the films it is corrected to, and TVDB's for the seeded show."""
        heat = MediaDetails(
            provider="tmdb",
            provider_id="949",
            title=SeededLibrary().movie,
            year=1995,
            overview="Provider synopsis.",
            external_ids={"imdb": "tt0113277"},
        )
        magnolia = MediaDetails(
            provider="tmdb", provider_id="334", title="Magnolia", year=1999, overview="", external_ids={}
        )
        fargo = MediaDetails(provider="tmdb", provider_id="275", title="Fargo", year=1996, overview="", external_ids={})
        films = {"949": heat, "334": magnolia, "275": fargo}
        outer_range = MediaDetails(
            provider="tvdb",
            provider_id="404040",
            title=SeededLibrary().show,
            year=2022,
            overview="Provider synopsis.",
            external_ids={},
        )
        shows = {"404040": outer_range}
        self._clients = {"tmdb": SearchableClient(movies=films), "tvdb": SearchableClient(shows=shows)}

    def get(self, provider: str) -> FakeClient:
        """Return the client of ``provider``.

        Args:
            provider: ``"tmdb"`` or ``"tvdb"``.

        Returns:
            The table-backed client.
        """
        return self._clients[provider]


def _free_port() -> int:
    """Find a port in the lane's range that nothing listens on.

    Returns:
        The port.

    Raises:
        RuntimeError: When every port of the range is taken.
    """
    # Each xdist worker takes its own slice: two probing at once would be given the same port.
    worker = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
    for port in _PORTS[worker * _PORTS_PER_WORKER : (worker + 1) * _PORTS_PER_WORKER]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"no free port in {_PORTS.start}-{_PORTS.stop - 1}")


def seed(config: Config, library: SeededLibrary) -> str:
    """Seed the owner and the library, and open the owner a session.

    The owner is seeded through the same service call ``accounts create-owner`` makes,
    and the session through the one ``accounts open-session --owner`` makes.

    Args:
        config: The test's configuration, on its fresh data directory.
        library: The titles to write in ``library.db``.

    Returns:
        The owner's session token.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    assert config.indexer.db_path is not None
    index = FixtureIndex(Path(config.indexer.db_path))
    # A title is in the library when a file holds it: the movie one file, the show a season.
    index.movie_file(index.item(library.movie, kind="movie", year=1995, tmdb="949"))
    index.episodes(index.item(library.show, kind="show", year=None, tvdb="404040"), 1, [1, 2])
    index.conn.close()

    services = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    try:
        services.credentials.create_owner(
            email=OWNER_EMAIL,
            name=OWNER_NAME,
            password=OWNER_PASSWORD,
            plex=OwnerPlexIdentity(plex_id=1, plex_uuid="lane-owner", plex_username="lane-owner"),
        )
        owner = services.credentials.owner_account_id()
        assert owner is not None
        return services.credentials.open_proven_session(owner, user_agent="app-e2e").session_token
    finally:
        services.close()


@pytest.fixture(scope="session")
def built_client() -> Path:
    """The app build, refused when it is missing or is a maquette build.

    Returns:
        The ``dist`` directory.
    """
    document = DIST / "index.html"
    if not document.is_file():
        pytest.fail("no built client: run `npm run build:app` in webui/design")
    if any("no mock route" in bundle.read_text(encoding="utf-8") for bundle in (DIST / "vite").glob("*.js")):
        pytest.fail("dist/ is a maquette build: run `npm run build:app` in webui/design")
    return DIST


@pytest.fixture(scope="session")
def published_client(built_client: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The build published into a served folder, as a deploy does it.

    Args:
        built_client: The app build.
        tmp_path_factory: The session's directories.

    Returns:
        The served folder.
    """
    served = tmp_path_factory.mktemp("interface") / "served"
    subprocess.run(
        [sys.executable, str(_REPOSITORY / "scripts" / "publish-interface.py"), str(built_client), str(served)],
        check=True,
        timeout=60,
    )
    return served


@contextmanager
def running(app: FastAPI) -> Iterator[str]:
    """Serve an application on a free port of the lane until the block ends.

    Args:
        app: The application.

    Yields:
        Its origin, ``http://localhost:<port>``.
    """
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, name="app-e2e-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + _SERVER_TIMEOUT_S
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"the lane's server did not start on port {port}")
        time.sleep(0.05)
    try:
        yield f"http://localhost:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=_SERVER_TIMEOUT_S)


@pytest.fixture
def a_recommender(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deck a source to be refilled from: Trakt listed under ``RecommendationProvider``, its id set.

    Without one the deck says it has none (dev audit D25), which is a state of its own; a test about the
    deck's plain empty reserve names this fixture. The configuration is read through the server's own
    reference, so listing the provider here is seen by the server built after or before it.

    Args:
        test_config: The synthetic configuration, shared with ``app_server``.
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.setenv("TRAKT_CLIENT_ID", "an-id")
    test_config.providers.RecommendationProvider["trakt"] = 1


@pytest.fixture
def app_server(test_config: Config, published_client: Path) -> Iterator[AppServer]:
    """A seeded v1 server serving the published client, on a free port, stopped after the test.

    Args:
        test_config: The synthetic configuration on a fresh ``tmp`` data directory.
        published_client: The served folder.

    Yields:
        The running server.
    """
    # The session cookie travels over plain http on localhost: the lane has no proxy.
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    library = SeededLibrary()
    token = seed(config, library)
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),
        event_bus=EventBus(),
        interface=published_client,  # type: ignore[call-arg]
        providers=OfflineProviders(),  # type: ignore[arg-type]
    )
    with running(app) as origin:
        yield AppServer(origin=origin, owner_session=token, library=library)


@pytest.fixture(scope="session")
def playwright_driver() -> Iterator[Playwright]:
    """Playwright itself, started once: a file that plays another engine launches it from here.

    Yields:
        The driver.
    """
    # Imported here: the default suite collects this directory and deselects it, on
    # runners that have no Playwright.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        yield playwright


@pytest.fixture(scope="session")
def browser(playwright_driver: Playwright) -> Iterator[Browser]:
    """One headless Chromium for the whole lane — one browser at a time on this machine.

    Args:
        playwright_driver: Playwright.

    Yields:
        The browser.
    """
    launched = playwright_driver.chromium.launch()
    try:
        yield launched
    finally:
        launched.close()


@pytest.fixture
def context(browser: Browser) -> Iterator[BrowserContext]:
    """A fresh browser context per test, in English, at a phone's size.

    Args:
        browser: The lane's browser.

    Yields:
        The context, closed after the test.
    """
    opened = browser.new_context(locale="en-US", viewport={"width": 390, "height": 844})
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def signed_in_page(app_server: AppServer, context: BrowserContext) -> Page:
    """A page carrying the owner's session, as a browser that signed in earlier would.

    Args:
        app_server: The running server.
        context: The test's browser context.

    Returns:
        A blank page; the test opens the surface it reads.
    """
    context.add_cookies([{"name": SESSION_COOKIE, "value": app_server.owner_session, "url": app_server.origin}])
    return context.new_page()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep one shard of this lane where continuous integration deals it to several machines.

    ``APP_E2E_SHARD=2/3`` keeps the second of every three tests: neighbours are the long parametrized ones, so each
    machine gets its part of them, and a test belongs to one shard whatever is added.

    Args:
        config: Pytest's configuration.
        items: What was collected, cut in place.
    """
    asked = os.environ.get("APP_E2E_SHARD")
    if not asked:
        return
    shard, shards = (int(part) for part in asked.split("/"))
    here = Path(__file__).parent
    lane = [item for item in items if here in item.path.parents]
    left_out = {id(item) for index, item in enumerate(lane) if index % shards != shard - 1}
    config.hook.pytest_deselected(items=[item for item in items if id(item) in left_out])
    items[:] = [item for item in items if id(item) not in left_out]
