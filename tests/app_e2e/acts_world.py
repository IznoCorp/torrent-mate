"""What the acts played whole stand on: two shows held in part, and the worker run for a request a tap queued.

A tap queues a request in ``app.db``; no supervisor runs in this lane, so the play admits it, runs the supervisor
worker's own body on it (:func:`~personalscraper.app.supervisor.worker.acquisition_body`) and settles it, telling
each on the stream. The engine under that body is the one of ``tests/integration/acquire/test_check_now.py``: the
real detection, search and grab over the server's stores, the catalogue, the tracker and the torrent client faked.

Every title and hash below is invented.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, FollowRequester, SeriesCatalog
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.metadata._base import MediaDetails
from personalscraper.api.torrent._base import TorrentSource
from personalscraper.app import torrent_session
from personalscraper.app.composition import build_ownership_checker
from personalscraper.app.supervisor.events import RunAdmitted, RunProgressed, RunSettled
from personalscraper.app.supervisor.model import Lane, Settlement
from personalscraper.app.supervisor.worker import acquisition_body
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.conf.models.api_config import TorrentClientEntry, TrackerConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests._aired import seed_aired, seed_status
from tests._torrent_payloads import payload
from tests.app_e2e import conftest as lane
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, Several
from tests.integration.acquire import test_check_now as check_now

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

#: The two shows of the integration world, whose releases are built under these names.
HARBOUR: Final = MediaRef(tvdb_id=9_300_001)
LANTERNS: Final = MediaRef(tvdb_id=9_300_002)
TITLES: Final = {HARBOUR: "Quiet Harbour", LANTERNS: "Paper Lanterns"}


def airing(show: MediaRef, count: int) -> list[AiredEpisode]:
    """A first season still running: *count* episodes out since yesterday, one to come next week.

    Args:
        show: The show.
        count: How many are out.

    Returns:
        The episodes.
    """
    today = date.today()
    out = [check_now._episode(show, number, today - timedelta(days=1)) for number in range(1, count + 1)]
    return [*out, check_now._episode(show, count + 1, today + timedelta(days=7))]


@dataclass
class Tracker:
    """What the catalogue and the tracker answer to the worker, and what stands in its way.

    Attributes:
        catalogue: What the metadata provider lists.
        releases: The episodes the tracker offers a release of, by show.
        down: Whether the tracker does not answer.
        limits: The cost limits of the configuration; none by default.
        client: Whether a torrent client is set.
        releases_built: The releases, as a tracker client builds them.
        moved: Told each time a check says its figures moved, after the stream was told.
    """

    catalogue: list[AiredEpisode] = field(default_factory=list)
    releases: list[tuple[MediaRef, int]] = field(default_factory=list)
    down: bool = False
    limits: Any = check_now.NO_COST_LIMITS
    client: bool = True
    moved: Callable[[], None] = lambda: None


def _polled(tracker: Tracker) -> Callable[..., list[SeriesCatalog]]:
    """Answer the catalogue of the shows asked, as the metadata provider does.

    Args:
        tracker: The play's answers.

    Returns:
        What stands in for ``poll_catalog``.
    """

    def polled(shows: list[Any], *_: object, **__: object) -> list[SeriesCatalog]:
        return [
            SeriesCatalog(
                followed_id=None,
                media_ref=ref,
                series_status=None,
                episodes=[one for one in tracker.catalogue if one.media_ref == ref],
            )
            for ref in sorted({one.media_ref for one in shows}, key=str)
        ]

    return polled


def _resolved(result: Any, *_: object, **__: object) -> TorrentSource:
    """Fetch a release's torrent file.

    Args:
        result: The release.
        *_: The transport.
        **__: The rest.

    Returns:
        The file.
    """
    source = payload(f"hash-{result.tracker_id}")
    assert source.info_hash == result.info_hash
    return source


def scanned(play: Several) -> None:
    """Say a full scan of every disk ran to its end: without one the library answers that it cannot say what it holds.

    Args:
        play: The stores.
    """
    with play.library() as index:
        index.conn.execute(
            "INSERT INTO scan_run (mode, status, started_at, finished_at, generation, stats_json)"
            " VALUES ('full', 'ok', 1, 2, 1, '{\"disks_unfinished\": []}')"
        )


def work(play: Several, tracker: Tracker) -> list[int]:
    """Run every queued acquisition request as the supervisor and its worker do.

    Args:
        play: The stores and the stream.
        tracker: What the engine is answered.

    Returns:
        Each request's exit code.
    """

    @contextmanager
    def opener(config: Config, _settings: Any, _job: Any) -> Iterator[Any]:
        """Open the integration test's engine over the server's stores."""
        with closing(build_acquire_store(config.acquire)) as store:
            world = check_now._World(store=store, db=Path(config.acquire.db_path))
            world.releases = [check_now._release(show, number) for show, number in tracker.releases]
            world.down, world.limits, world.client = tracker.down, tracker.limits, tracker.client
            with (
                patch.object(check_now, "EventBus", lambda: play.bus),
                patch("personalscraper.acquire.detect.poll_catalog", side_effect=_polled(tracker)),
                patch("personalscraper.acquire._resolve_walk.resolve_source", side_effect=_resolved),
            ):
                engine = world.engine()
                detect = DetectService(
                    store=store,
                    ownership=build_ownership_checker(config),
                    registry=MagicMock(),
                    event_bus=play.bus,
                    config=SimpleNamespace(  # type: ignore[arg-type]
                        acquire=AcquireConfig(cadence=CadenceConfig()), tracker=TrackerConfig()
                    ),
                )

                def progressed(uid: Any) -> None:
                    """Put what was taken in the client, then say the figures moved."""
                    for (info_hash,) in store._conn.execute(  # noqa: SLF001
                        "SELECT grabbed_hash FROM wanted WHERE status = 'grabbed' AND grabbed_hash IS NOT NULL"
                    ).fetchall():
                        play.downloads.progress.setdefault(info_hash.lower(), 0.4)
                    play.tell(RunProgressed(uid=uid, kind=request.kind))
                    tracker.moved()

                yield replace(engine, detect=detect, progressed=progressed)

    codes = []
    with play.app() as app:
        # THE TAP'S ASK IS ON ITS WAY: the play waits for the request it queues.
        until = time.monotonic() + 10
        while not app.runs.queued(Lane.ACQUISITION) and time.monotonic() < until:
            time.sleep(0.05)
        for request in app.runs.queued(Lane.ACQUISITION):
            request.admit(os.getpid(), time.time())
            app.runs.save(request)
            play.tell(RunAdmitted(uid=request.uid, kind=request.kind))
            code = acquisition_body(opener)(play.config, Settings(_env_file=None), request)  # type: ignore[call-arg]
            ended = app.runs.get(request.uid)
            assert ended is not None
            settlement = Settlement.SUCCESS if code == 0 else Settlement.ERROR
            ended.settle(settlement, time.time())
            app.runs.save(ended)
            play.tell(RunSettled(uid=ended.uid, kind=ended.kind, settlement=settlement))
            codes.append(code)
    return codes


def follow(play: Several, show: MediaRef, out: int) -> int:
    """Have the Admin follow a show since yesterday, its catalogue read an hour ago.

    Args:
        play: The stores.
        show: The show.
        out: How many episodes are out.

    Returns:
        The follow's row.
    """
    now = int(time.time())
    with play.acquire() as store:
        followed = store.follow.add(
            FollowedSeries(media_ref=show, title=TITLES[show], added_at=now - 86_400, kind="show", year=2024)
        )
        asks = FollowRequester(
            followed_id=followed,
            account_id=play.accounts["admin"],
            via="follow",
            floor=None,
            paused=False,
            since=now - 86_400,
        )
        store.requesters.upsert(asks)
        seed_status(store, followed, "Continuing")
        rows = [(one.season, one.episode, one.title, str(one.air_date)) for one in airing(show, out)]
        seed_aired(store, followed, rows, now=now - 3_600)
    return followed


def hold(play: Several, show: MediaRef, numbers: list[int]) -> None:
    """Put some episodes of a show's first season in the library, which a full scan has read.

    Args:
        play: The stores.
        show: The show.
        numbers: The episodes.
    """
    with play.library() as index:
        item = index.item(TITLES[show], kind="show", year=2024, tvdb=str(show.tvdb_id))
        index.episodes(item, 1, numbers)
    scanned(play)


@pytest.fixture(name="downloads")
def downloads_fixture(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Downloads:
    """Give the server a download client this test holds, and a provider that knows the two shows.

    Args:
        test_config: The configuration the server is built on.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The client.
    """
    client = Downloads()
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: client)
    empty = lane.OfflineProviders.__init__

    def knowing(self: lane.OfflineProviders) -> None:
        """Build the lane's providers, and teach them the two shows."""
        empty(self)
        for ref, title in TITLES.items():
            self._clients["tvdb"].shows[str(ref.tvdb_id)] = MediaDetails(
                provider="tvdb",
                provider_id=str(ref.tvdb_id),
                title=title,
                year=2024,
                overview="Invented.",
                external_ids={},
            )

    monkeypatch.setattr(lane.OfflineProviders, "__init__", knowing)
    return client


def _plain(text: str) -> str:
    """One line of what a screen says: one space wherever it sets a break, a narrow space or several."""
    return " ".join(text.split())


class Screen:
    """One page of an account, read as it stands."""

    def __init__(self, page: Page, origin: str, name: str) -> None:
        """Hold the page.

        Args:
            page: The page.
            origin: The server's.
            name: What its captures are named after: the act, the language and the width.
        """
        self.page = page
        self.origin = origin
        self.name = name

    def go(self, address: str) -> None:
        """Open an address."""
        self.page.goto(self.origin + address)

    def said(self, part: str = "body") -> str:
        """Read what stands in one part of the page.

        Args:
            part: Its selector.

        Returns:
            Its text on one line.
        """
        return _plain(self.page.locator(part).last.inner_text())

    def until(self, *texts: str, part: str = "body", gone: tuple[str, ...] = ()) -> str:
        """Wait for a part of the page to say some texts, and no more others.

        Args:
            *texts: What it must say.
            part: Its selector.
            gone: What it must not say.

        Returns:
            Its text.
        """
        self.page.wait_for_function(
            """([part, texts, gone]) => {
              const found = [...document.querySelectorAll(part)].at(-1);
              const said = (found?.innerText ?? "").replace(/\\s+/g, " ");
              return texts.every((one) => said.includes(one)) && !gone.some((one) => said.includes(one));
            }""",
            arg=[part, [_plain(one) for one in texts], [_plain(one) for one in gone]],
        )
        return self.said(part)

    def keep(self, step: str, *, at: str = "") -> None:
        """Keep a picture where ``APP_E2E_SCREENS`` names a folder, scrolled to the words *at* where given."""
        folder = os.environ.get("APP_E2E_SCREENS")
        if folder:
            if at:
                self.page.get_by_text(at, exact=True).last.evaluate("node => node.scrollIntoView({block: 'start'})")
            self.page.wait_for_timeout(700)
            self.page.screenshot(path=f"{folder}/{self.name}-{step}.png")


@contextmanager
def screen(browser: Browser, app_server: AppServer, play: Several, act: str, lang: str, width: int) -> Iterator[Screen]:
    """Open the Admin's page in a language and at a width.

    Args:
        browser: The lane's browser.
        app_server: The server.
        play: The stores, whose Admin reads in that language.
        act: What the captures are named after.
        lang: ``"en"`` or ``"fr"``.
        width: The viewport's.

    Yields:
        The screen; a script error fails the test at the end.
    """
    with closing(sqlite3.connect(play.config.app_db_path)) as conn, conn:
        conn.execute("UPDATE account SET language = ?", (lang,))
    context = browser.new_context(
        locale="fr-FR" if lang == "fr" else "en-US",
        viewport={"width": width, "height": 844 if width < 600 else 900},
    )
    context.set_default_timeout(lane.PAGE_TIMEOUT_MS)
    context.add_cookies([{"name": SESSION_COOKIE, "value": app_server.owner_session, "url": app_server.origin}])
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        yield Screen(page, app_server.origin, f"{act}-{lang}-{width}")
        assert errors == []
    finally:
        context.close()
