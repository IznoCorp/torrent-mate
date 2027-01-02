"""An episode airs: detected, taken, filed, seen by Plex and told once, every screen read at each step, at 390 px.

The engine is real where it decides: the detect pass with the library's own ownership, the search and grab passes,
the rung runner with its Plex rung, the push relay. The edges are stand-ins: the provider's catalogue, the tracker, the
download client and Plex. The download's arrival and the filing's move are written as the engine writes them
(:mod:`tests.app_e2e.several_world`). The clock is moved by the test. Every title is invented.
"""

from __future__ import annotations

import os
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.reconcile import reconcile_wanted
from personalscraper.acquire.service import AcquisitionService
from personalscraper.api.plex import PlexItem
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.notifications.wiring import build_push_relay
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import TunnelAction
from personalscraper.app.tunnels.model import Rung, TunnelState
from personalscraper.app.tunnels.plex import PlexMatchRung
from personalscraper.app.tunnels.steps import TunnelRunContext, run_tunnel
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from personalscraper.dispatch.commit_record import filing_for_journey
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.indexer.ownership import IndexerOwnershipChecker
from personalscraper.push.dispatch import DispatchReport
from tests._torrent_payloads import payload
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Wanted, streaming
from tests.app_e2e.test_several_at_once import downloads
from tests.unit.app.tunnels.test_plex_rung import _Plex

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from tests.app_e2e.several_world import Downloads

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads"]

_SHOW: Final = MediaRef(tvdb_id=9001)
#: The provider's fake names this show of tvdb 9001 (``test_several_at_once.downloads``).
_TITLE: Final = "Invented Harbour"


class _Push:
    """Records each push."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, str, dict[str, object]]] = []

    def notify_account(self, account_id: str, message: object) -> DispatchReport:
        """Keep the push."""
        code = str(getattr(message, "code", ""))
        self.sent.append((str(account_id), code, dict(getattr(message, "params", {}))))
        return DispatchReport(delivered=1)

    def arrivals(self) -> list[tuple[str, str]]:
        """The arrivals pushed, by account and code."""
        return [(account, code) for account, code, _ in self.sent if code.startswith("acquisition.arrived")]


def _sent(push: _Push) -> list[tuple[str, str]]:
    """The arrivals pushed, once the relay's sending thread has had time to send them."""
    time.sleep(1)
    return push.arrivals()


def _said(page: Page, address: str, origin: str) -> str:
    """One line of what a page says, opened afresh."""
    page.goto(origin + address)
    page.wait_for_timeout(1500)
    return " ".join(page.locator("body").inner_text().split())


def _screens(page: Page, origin: str, step: str) -> dict[str, str]:
    """What the three screens say at one step."""
    said = {}
    for name, address in (
        ("now", "/acquisition?tab=now"),
        ("follows", "/acquisition?tab=follows"),
        ("show", "/media/tvdb/9001?kind=show"),
    ):
        said[name] = _said(page, address, origin)
        folder = os.environ.get("APP_E2E_SCREENS")
        if folder:
            page.screenshot(path=f"{folder}/episode-{step}-{name}.png", full_page=True)
    return said


def test_an_episode_that_airs_is_followed_to_plex_and_told_once(
    app_server: AppServer, downloads: Downloads, test_config: Config, signed_in_page: Page, tmp_path: Path
) -> None:
    """Two episodes held, a third airs: one request, one download, one filing, one push; the count right throughout."""
    config = test_config
    world = streaming(config, downloads)
    world.member()
    page = signed_in_page
    origin = app_server.origin
    today = date.today()

    # THE LIBRARY HOLDS TWO EPISODES of a show both accounts follow.
    with world.library() as index:
        item = index.item(_TITLE, kind="show", year=2024, tvdb="9001")
        index.episodes(item, 1, [1, 2])
    with world.acquire() as store:
        follow = store.follow.add(
            FollowedSeries(media_ref=_SHOW, title=_TITLE, added_at=int(time.time()) - 86_400, kind="show")
        )
        world._requesters(store, follow, ["admin", "member"])  # noqa: SLF001 — the play's own writer

    # ── detected ──
    aired = [
        AiredEpisode(_SHOW, 1, number, today - timedelta(days=15 - 7 * number + 1), f"Part {number}")
        for number in (1, 2)
    ] + [AiredEpisode(_SHOW, 1, 3, today, "Part 3")]
    catalog = SeriesCatalog(follow, _SHOW, "Continuing", aired, listed=tuple(aired))
    checker = IndexerOwnershipChecker(Path(str(config.indexer.db_path)))
    with world.acquire() as store, patch("personalscraper.acquire.detect.poll_catalog", return_value=[catalog]):
        detected = DetectService(
            store=store, ownership=checker, registry=MagicMock(), event_bus=world.bus, config=config
        ).run(series=None, dry_run=False, today=today, now=int(time.time()))
        rows = store.wanted.list_for_followed(follow, kind="episode")
    assert [(row.season, row.episode, row.status) for row in rows] == [(1, 3, "pending")], detected
    said = _screens(page, origin, "1-detected")
    assert "S01E03" in said["now"] and "waiting for a search" in said["now"], said["now"]
    assert "2/3 · 1 requested" in said["follows"], said["follows"]
    assert "SEASON 1 2/3 1 REQUESTED" in said["show"], said["show"]

    # ── taken ──
    source = payload("episode")
    release = TrackerResult(
        provider="c411",
        tracker_id=source.info_hash,
        title="Invented.Harbour.S01E03.MULTi.1080p.WEB.x265-GRP",
        size=ByteSize(2_000_000_000),
        seeders=20,
        leechers=0,
        resolution="1080p",
        info_hash=source.info_hash,
        download_url=f"https://c411.test/torrent/{source.info_hash}",
    )
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(results=[release], trackers_queried=1, trackers_errored=0)
    registry.transports.return_value = {"c411": MagicMock()}
    client = MagicMock()
    client.add.return_value = source.info_hash
    with world.acquire() as store:
        orchestrator = GrabOrchestrator(
            tracker_registry=registry,
            torrent_client=client,
            event_bus=world.bus,
            ranking=RankingConfig(min_seeders=0),
            title_resolver=lambda _item: _TITLE,
            year_resolver=lambda _item: 2024,
            bandwidth=BandwidthConfig(),
        )
        service = AcquisitionService(
            store=store, orchestrator=orchestrator, event_bus=world.bus, config=config, ownership=checker
        )
        service.run_search(limit=10)
        downloads.progress[source.info_hash] = 0.4
        with patch("personalscraper.acquire._resolve_walk.resolve_source", return_value=source):
            summary = service.run(limit=10, run_uid="episodeRUN")
        row = store.wanted.list_for_followed(follow, kind="episode")[0]
    assert (summary.grabbed, row.status, row.grabbed_hash) == (1, "grabbed", source.info_hash)
    client.add.assert_called_once()
    said = _screens(page, origin, "2-taken")
    assert "S01E03" in said["now"] and "downloading" in said["now"], said["now"]
    assert "2/3 · 1 on the way" in said["follows"], said["follows"]
    assert "SEASON 1 2/3 1 ON THE WAY" in said["show"], said["show"]

    # ── the download ends; its journey climbs to Plex ──
    one = Wanted(_TITLE, _SHOW, "episode", 1, 3, source.info_hash, row=row.id or 0, follow=follow)
    world.chosen[source.info_hash] = int(time.time()) - 60
    world.arrived(one)

    push = _Push()
    app_store = AppStore(config.app_db_path)
    relay = build_push_relay(config, app_store, push, bus=world.bus)
    relay.subscribe(world.bus)

    folder = tmp_path / "disk" / "series" / "Invented Harbour (2024)"
    (folder / "Saison 01").mkdir(parents=True)
    episode = folder / "Saison 01" / "S01E03 - Part 3.mkv"
    plex = _Plex(tmp_path / "disk" / "series")

    def dispatch(tunnel: object, _medium: Path | None) -> None:
        """File it, as the dispatch does: the file, the index, the folder on the journey, the event."""
        episode.write_bytes(b"e" * 64)
        (folder / "tvshow.nfo").write_text(
            f'<tvshow><title>{_TITLE}</title><uniqueid type="tvdb" default="true">9001</uniqueid></tvshow>',
            encoding="utf-8",
        )
        with world.library() as index:
            index.episodes(item, 1, [3])
        tunnel.filed_path = str(folder)  # type: ignore[attr-defined]
        with filing_for_journey(one.journey):
            world.bus.emit(
                ItemDispatched(
                    source="dispatch.tv",
                    item=folder.name,
                    target_disk=tmp_path / "disk",
                    category_id="tv_shows",
                    action="merged",
                    target_path=folder,
                    media_ref=_SHOW,
                    correlation_id="episodeRUN",
                    episodes=((1, 3),),
                )
            )

    def climb(action: TunnelAction) -> None:
        """Run the journey's rungs, as its worker does."""
        with closing(AppStore(config.app_db_path)) as store:
            kernels = {rung: lambda tunnel, medium: None for rung in Rung}
            kernels[Rung.DISPATCH] = dispatch
            kernels[Rung.PLEX] = PlexMatchRung(plex, filed_into=store.tunnels.filed_into)
            run_tunnel(
                one.journey,  # type: ignore[arg-type]
                TunnelRunContext(
                    store.tunnels, kernels, config.paths.data_dir, world.bus, time.time, writer_running=lambda: False
                ),
                action=action,
            )

    climb(TunnelAction.START)
    with world.app() as store:
        tunnel = store.tunnels.get(one.journey)  # type: ignore[arg-type]
    assert tunnel is not None and tunnel.state is not TunnelState.DONE, tunnel
    # A WAIT IS NEVER RED: Plex checking puts nothing in « To handle ».
    assert "Nothing is blocked" in _said(page, "/acquisition?tab=todo", origin)
    with world.acquire() as store:
        reconcile_wanted(store, checker, client_items=None, event_bus=world.bus)
        row = store.wanted.list_for_followed(follow, kind="episode")[0]
    assert row.status == "done", row
    relay.tell_arrivals(time.time())
    assert _sent(push) == [], "told before Plex shows it"
    said = _screens(page, origin, "3-filed")
    assert "Plex is checking" in said["now"], said["now"]
    assert "3/3 Being acquired" in said["follows"], said["follows"]
    assert "SEASON 1 3/3" in said["show"], said["show"]

    # The show as Plex lists it once it has scanned: its files, the new one among them.
    plex.items["42"] = PlexItem("42", _TITLE, ["tvdb://9001"], [str(episode)], [str(folder)])
    climb(TunnelAction.START)
    with world.app() as store:
        tunnel = store.tunnels.get(one.journey)  # type: ignore[arg-type]
    assert tunnel is not None and tunnel.state is TunnelState.DONE, tunnel
    relay.tell_arrivals(time.time())
    relay.tell_arrivals(time.time() + 3600)
    told = _sent(push)
    assert sorted(account for account, _ in told) == sorted(world.accounts.values()), push.sent
    assert {code for _, code in told} == {"acquisition.arrived.episode"}, told
    said = _screens(page, origin, "4-in-plex")
    assert "Nothing in progress" in said["now"], said["now"]
    assert "3/3 Up to date" in said["follows"], said["follows"]
    assert "SEASON 1 3/3" in said["show"], said["show"]

    # ── and the next detect asks for nothing ──
    with world.acquire() as store, patch("personalscraper.acquire.detect.poll_catalog", return_value=[catalog]):
        DetectService(store=store, ownership=checker, registry=MagicMock(), event_bus=world.bus, config=config).run(
            series=None, dry_run=False, today=today, now=int(time.time())
        )
        assert [(r.episode, r.status) for r in store.wanted.list_for_followed(follow, kind="episode")] == [(3, "done")]
    relay.tell_arrivals(time.time() + 7200)
    assert _sent(push) == told
    relay.close()
    app_store.close()
