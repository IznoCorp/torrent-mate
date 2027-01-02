"""A cross-seed taken and one refused, played on the built client and read on the screens.

Three films downloaded on one tracker, their cross-seed asked by hand from the torrent's panel, as the person does.
The cross-seed's own body runs each queued request over the server's stores, against doubles of the torrent client
and of two other trackers: one injection succeeds, the client refuses one, and one candidate holds other files. No
real tracker nor client is contacted.

Every title and release name below is invented.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from unittest.mock import MagicMock

import json5
import pytest

from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.entry_tracker import TRACKER_BASE_URLS
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api._contracts import ApiError, ProviderName
from personalscraper.api.metadata._base import MediaDetails
from personalscraper.api.torrent._base import TorrentItem, _bencode_info_hash
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.app import torrent_session
from personalscraper.app.configuration.switches import LiveSwitches
from personalscraper.app.supervisor.cross_seed_execution import cross_seed_body
from personalscraper.app.supervisor.events import RunAdmitted, RunSettled
from personalscraper.app.supervisor.model import Lane, Settlement
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.app.tunnels.plex import held_key
from personalscraper.conf.models.api_config import (
    TorrentClientEntry,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.config import Settings
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests.app_e2e import conftest as lane
from tests.app_e2e.acts_world import Screen, screen
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Several, streaming
from tests.integration.acquire.test_cross_seed_service import FakeRegistry, FakeTracker, FakeTransport

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

_EXAMPLE_CONFIG: Final = Path(__file__).resolve().parents[2] / "config.example"

#: The tracker the three films were downloaded on, and the two their cross-seed is searched on.
ORIGIN: Final = "c411"
FIRST: Final = "draupnirr"
SECOND: Final = "digitalcore"
_SIZE: Final = 2_000_000_000
_PIECE: Final = 262_144

#: The sharing rules of each of the three trackers.
_RULES: Final = {"target_ratio": 2.0, "min_ratio": 1.0, "min_seed_time": "72h"}


@dataclass(frozen=True)
class Film:
    """One invented film of the play.

    Attributes:
        title: Its title.
        tmdb: Its TMDB number.
        release: The release name its torrents carry.
    """

    title: str
    tmdb: int
    release: str

    @property
    def file(self) -> str:
        """The one file its torrent holds."""
        return f"{self.release}.mkv"


TAKEN: Final = Film("The Glass Orchard", 9_400_001, "The.Glass.Orchard.2024.1080p.WEB-GRP")
REFUSED: Final = Film("Salt Lantern", 9_400_002, "Salt.Lantern.2024.1080p.WEB-GRP")
DIFFERENT: Final = Film("A Copper Winter", 9_400_003, "A.Copper.Winter.2024.1080p.WEB-GRP")
FILMS: Final = (TAKEN, REFUSED, DIFFERENT)


def _encoded(value: object) -> bytes:
    """Encode a value in bencode.

    Args:
        value: Text, bytes, a number, a list or a dictionary.

    Returns:
        The bytes.
    """
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(_encoded(one) for one in value) + b"e"
    assert isinstance(value, dict)
    return b"d" + b"".join(_encoded(key) + _encoded(value[key]) for key in sorted(value)) + b"e"


def _torrent(tracker: str, release: str, size: int) -> bytes:
    """Build the torrent file a tracker serves for a release: one file, announced on that tracker.

    Args:
        tracker: The tracker.
        release: The release name.
        size: The file's size.

    Returns:
        The file; its hash differs from one tracker to the next.
    """
    info = {"name": f"{release}.mkv", "length": size, "piece length": _PIECE, "pieces": b"\x00" * 20}
    return _encoded({"announce": f"{TRACKER_BASE_URLS[tracker]}/announce", "info": {**info, "source": tracker}})


class Client:
    """The torrent client: what it holds, and what it is told to do with it."""

    def __init__(self) -> None:
        """Hold nothing, and take every torrent offered."""
        self.items: dict[str, TorrentItem] = {}
        self.files: dict[str, list[tuple[str, int]]] = {}
        #: The names of the torrents it answers « Fails. » to.
        self.refuses: set[str] = set()
        self.deleted: list[tuple[str, bool]] = []

    def hold(self, tracker: str, film: Film, *, save_path: str = "/data/complete") -> str:
        """Hold a film's torrent, downloaded on a tracker and seeding.

        Args:
            tracker: The tracker.
            film: The film.
            save_path: Where its data is.

        Returns:
            Its hash.
        """
        info_hash = _bencode_info_hash(_torrent(tracker, film.release, _SIZE))
        self.items[info_hash] = self._item(info_hash, film.file, _SIZE, tracker, save_path, tags=[tracker])
        self.files[info_hash] = [(film.file, _SIZE)]
        return info_hash

    def _item(
        self,
        info_hash: str,
        name: str,
        size: int,
        tracker: str,
        save_path: str,
        *,
        tags: list[str],
        state: str = "stalledUP",
        downloaded: int | None = _SIZE,
    ) -> TorrentItem:
        """One torrent, complete, as the client lists it."""
        return TorrentItem(
            hash=info_hash,
            name=name,
            size_bytes=size,
            progress=1.0,
            state=state,
            save_path=save_path,
            content_path=Path(save_path) / name,
            tags=tags,
            added_on=datetime.fromtimestamp(time.time() - 600, tz=UTC),
            completion_on=int(time.time()) - 300,
            ratio=0.0,
            seeding_time_s=0,
            uploaded_bytes=0,
            downloaded_bytes=downloaded,
            tracker_url=f"{TRACKER_BASE_URLS[tracker]}/announce",
        )

    def get_by_hashes(self, hashes: Collection[str]) -> list[TorrentItem]:
        """Answer the torrents held among some hashes."""
        return [self.items[one.lower()] for one in hashes if one.lower() in self.items]

    def get_completed(self) -> list[TorrentItem]:
        """List what is complete."""
        return list(self.items.values())

    def get_all_hashes(self) -> set[str]:
        """List every hash."""
        return set(self.items)

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """List a torrent's files."""
        return list(self.files.get(info_hash.lower(), []))

    def properties(self, info_hash: str) -> dict[str, object]:
        """Answer a torrent's piece size."""
        return {"piece_size": _PIECE}

    def inject(
        self,
        torrent_bytes: bytes,
        *,
        save_path: str,
        recheck: bool = True,
        paused: bool = True,
        category: str | None = None,
        tags: Sequence[str] = (),
    ) -> str:
        """Add a torrent over data already there, paused, its check done at once; or refuse it.

        Raises:
            ApiError: The client answers « Fails. » to a torrent of :attr:`refuses`.
        """
        name = torrent_bytes.split(b"4:name", 1)[1].split(b":", 1)
        release = name[1][: int(name[0])].decode()
        if release.removesuffix(".mkv") in self.refuses:
            raise ApiError(provider=ProviderName.QBITTORRENT, http_status=0, message="inject failed (result='Fails.')")
        info_hash = _bencode_info_hash(torrent_bytes)
        tracker = next(one for one, url in TRACKER_BASE_URLS.items() if url.encode() in torrent_bytes)
        self.items[info_hash] = self._item(
            info_hash, release, _SIZE, tracker, save_path, tags=list(tags), state="pausedUP", downloaded=0
        )
        self.files[info_hash] = [(release, _SIZE)]
        return info_hash

    def pause(self, hash: str) -> None:
        """Pause a torrent."""
        self.items[hash] = replace(self.items[hash], state="pausedUP")

    def resume(self, hash: str) -> None:
        """Start a torrent, which then seeds."""
        self.items[hash] = replace(self.items[hash], state="stalledUP")

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Tag a torrent."""
        item = self.items[info_hash]
        self.items[info_hash] = replace(item, tags=sorted({*item.tags, *tags}))

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Untag a torrent."""
        item = self.items[info_hash]
        self.items[info_hash] = replace(item, tags=[one for one in item.tags if one not in tags])

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Remove a torrent."""
        self.deleted.append((hash, delete_files))
        self.items.pop(hash, None)


def _registry() -> FakeRegistry:
    """Build the two other trackers, each offering what the play asks of it.

    Returns:
        The trackers: both offer the film taken; the first offers the refused one and other files for the third.
    """
    trackers = {}
    for name, offered in ((FIRST, FILMS), (SECOND, (TAKEN,))):
        transport = FakeTransport(name)
        results = []
        for film in offered:
            url = f"https://{name}.invalid/download/{film.tmdb}"
            # The third film's candidate is published at the same size and holds a file a few bytes shorter.
            transport.seed(url, _torrent(name, film.release, _SIZE - 4_096 if film is DIFFERENT else _SIZE))
            results.append(
                TrackerResult(
                    provider=name,
                    tracker_id=str(film.tmdb),
                    title=film.release,
                    size=ByteSize(bytes=_SIZE),
                    seeders=10,
                    leechers=0,
                    download_url=url,
                    info_hash=None,
                )
            )
        trackers[name] = _Named(name, transport, results)
    return FakeRegistry(trackers, [ORIGIN, FIRST, SECOND])


class _Named(FakeTracker):
    """A tracker double that answers the releases bearing the name searched, and keeps what was searched."""

    def __init__(self, provider: str, transport: FakeTransport, results: list[TrackerResult]) -> None:
        """Hold the releases it offers.

        Args:
            provider: The tracker's name.
            transport: What serves its torrent files.
            results: Its releases.
        """
        super().__init__(provider, transport, results)
        self.searched: list[str] = []

    def search(self, query: str, media_type: Any = None, year: int | None = None) -> list[TrackerResult]:
        """Answer the releases of that name, an extension aside.

        Args:
            query: The name searched: the client's name of the torrent, its file's extension included.
            media_type: Unused.
            year: Unused.

        Returns:
            Them.
        """
        self.searched.append(query.removesuffix(".mkv"))
        return [one for one in super().search(query) if query.removesuffix(".mkv") == one.title]


@dataclass
class Played:
    """The play: its stores, its client, its trackers and its configuration files.

    Attributes:
        play: The stores and the stream.
        client: The torrent client.
        config_dir: The configuration directory a switch is saved in.
        origins: Each film's downloaded torrent.
        registry: The two other trackers.
    """

    play: Several
    client: Client
    config_dir: Path
    origins: dict[Film, str] = field(default_factory=dict)
    registry: FakeRegistry = field(default_factory=_registry)

    def work(self) -> int:
        """Run every queued cross-seed check as the supervisor and its worker do.

        Returns:
            How many ran.
        """
        config = self.play.config

        @contextmanager
        def opener(_config: Config, _settings: Any, store: Any) -> Iterator[CrossSeedService]:
            """Open the engine over the server's stores, as the files say the switches now."""
            now = LiveSwitches(self.config_dir, config).read()
            with self.play.acquire() as acquired:
                engine = CrossSeedService(
                    self.registry,  # type: ignore[arg-type]
                    self.client,  # type: ignore[arg-type]
                    self.client,  # type: ignore[arg-type]
                    self.client,
                    self.client,
                    acquired,
                    now,
                    self.play.bus,
                    sleep=lambda _seconds: None,
                )
                corrected = CorrectedMediaRead(store.tunnels, held_key)
                engine.use_title_ids(
                    TunnelTitleIds(
                        AcquireTitleIds(acquired), store.tunnels, lambda one: corrected.read(acquired, [one])
                    )
                )
                yield engine

        body = cross_seed_body(opener, publications=lambda *_: MagicMock())
        ran = 0
        with self.play.app() as app:
            # THE TAP'S ASK IS ON ITS WAY: the play waits for the request it queues.
            until = time.monotonic() + 10
            while not app.runs.queued(Lane.CROSS_SEED) and time.monotonic() < until:
                time.sleep(0.05)
            for request in app.runs.queued(Lane.CROSS_SEED):
                request.admit(os.getpid(), time.time())
                app.runs.save(request)
                self.play.tell(RunAdmitted(uid=request.uid, kind=request.kind))
                assert body(config, Settings(_env_file=None), request, app) == 0  # type: ignore[call-arg]
                ended = app.runs.get(request.uid)
                assert ended is not None
                ended.settle(Settlement.SUCCESS, time.time())
                app.runs.save(ended)
                self.play.tell(RunSettled(uid=ended.uid, kind=ended.kind, settlement=Settlement.SUCCESS))
                ran += 1
        return ran

    def obligations(self) -> list[tuple[str, str, str | None]]:
        """Read the obligations written: the entry, its tracker, the origin it copies."""
        with self.play.acquire() as store:
            return [(one.info_hash, one.source_tracker, one.cross_seed_of) for one in store.seed.list_unreleased()]

    def searched(self, tracker: str) -> list[str]:
        """Read the release names searched on a tracker."""
        return self.registry._trackers[tracker].searched  # type: ignore[attr-defined]  # noqa: SLF001

    def copy_of(self, film: Film, tracker: str) -> str:
        """Read the hash of a film's cross-seed entry on a tracker."""
        with self.play.acquire() as store:
            pair = store.cross_seed_pairs.get(self.origins[film], tracker)
        assert pair is not None and pair.entry_hash is not None
        return pair.entry_hash

    def pairs(self, film: Film) -> dict[str, tuple[str | None, str | None]]:
        """Read a film's pairs: by tracker, its state and why."""
        with self.play.acquire() as store:
            return {
                one.tracker: (one.state, one.reason) for one in store.cross_seed_pairs.of_source(self.origins[film])
            }


def _configured(test_config: Config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Switch the engine and the three trackers' cross-seed on, in the server's configuration and its files.

    Args:
        test_config: The configuration the server is built on.
        monkeypatch: Pytest's monkeypatch fixture.
        tmp_path: The test's directory.

    Returns:
        The configuration directory.
    """
    directory = tmp_path / "config"
    shutil.copytree(_EXAMPLE_CONFIG, directory)
    names = (ORIGIN, FIRST, SECOND)
    tracker_file = directory / "tracker.json5"
    tracker = json5.loads(tracker_file.read_text(encoding="utf-8"))
    for name in names:
        tracker["tracker"]["providers"][name].update(enabled=True, cross_seed=True, economy=_RULES)
    tracker_file.write_text(json.dumps(tracker), encoding="utf-8")
    watch_file = directory / "watch_seed.json5"
    watch = json5.loads(watch_file.read_text(encoding="utf-8"))
    watch["cross_seed"]["enabled"] = True
    watch_file.write_text(json.dumps(watch), encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(directory))

    providers = {name: test_config.tracker.providers[name] for name in names if name in test_config.tracker.providers}
    for name in names:
        providers[name] = providers.get(name, TrackerProviderConfig()).model_copy(
            update={"enabled": True, "cross_seed": True, "economy": TrackerEconomyConfig.model_validate(_RULES)}
        )
    monkeypatch.setattr(test_config, "tracker", TrackerConfig(providers=providers, priority=list(names)))
    monkeypatch.setattr(
        test_config, "cross_seed", CrossSeedConfig(enabled=True, min_delay_between_searches_s=5, verify_timeout_s=60)
    )
    return directory


def _library(played: Played) -> None:
    """Put the three films in the library, each grabbed by the torrent the client seeds.

    Args:
        played: The play.
    """
    now = int(time.time())
    for film in FILMS:
        ref = MediaRef(tmdb_id=film.tmdb)
        with played.play.library() as index:
            index.movie_file(
                index.item(film.title, kind="movie", year=2024, tmdb=str(film.tmdb)), f"films/{film.title}"
            )
        with played.play.acquire() as store:
            follow = store.follow.add(FollowedSeries(media_ref=ref, title=film.title, added_at=now - 900, kind="movie"))
            row = store.wanted.add(
                WantedItem(
                    media_ref=ref,
                    kind="movie",
                    status="pending",
                    enqueued_at=now - 600,
                    followed_id=follow,
                    trigger="manual",
                )
            )
            assert store.wanted.claim_for_search(row, now)
            assert store.wanted.mark_grabbed(row, played.origins[film])


@pytest.fixture
def played(
    test_config: Config, published_client: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Client, Path, dict[Film, str]]:
    """Give the server, before it is built, the client this test holds and the switches on.

    Args:
        test_config: The configuration the server is built on.
        published_client: The served folder, so it is built before the configuration is read.
        monkeypatch: Pytest's monkeypatch fixture.
        tmp_path: The test's directory.

    Returns:
        The client, the configuration directory and each film's torrent.
    """
    client = Client()
    client.refuses.add(REFUSED.release)
    origins = {film: client.hold(ORIGIN, film) for film in FILMS}
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: client)
    empty = lane.OfflineProviders.__init__

    def knowing(self: lane.OfflineProviders) -> None:
        """Build the lane's providers, and teach them the three films."""
        empty(self)
        for film in FILMS:
            self._clients["tmdb"].movies[str(film.tmdb)] = MediaDetails(
                provider="tmdb",
                provider_id=str(film.tmdb),
                title=film.title,
                year=2024,
                overview="Invented.",
                external_ids={},
            )

    monkeypatch.setattr(lane.OfflineProviders, "__init__", knowing)
    return client, _configured(test_config, monkeypatch, tmp_path), origins


def _begin(app_server: AppServer, test_config: Config, played: tuple[Client, Path, dict[Film, str]]) -> Played:
    """Write the library over the running server and open the play.

    Args:
        app_server: The server.
        test_config: Its configuration.
        played: What the fixture gave.

    Returns:
        The play.
    """
    client, config_dir, origins = played
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    begun = Played(streaming(config, client), client, config_dir, origins)  # type: ignore[arg-type]
    _library(begun)
    return begun


_PANEL: Final = "#sheetin"
#: How long the interface lets what it has just drawn settle before it takes a tap there.
_TAP_HEARD_AFTER_MS: Final = 700
_SHEET: Final = '[data-part="media/cross-seed"]'
_DIALOG: Final = '[data-part="dialog"]'


def _panel(seen: Screen, info_hash: str, tracker: str, *texts: str) -> str:
    """Open a torrent's panel on the page Trackers and wait for what it says.

    Args:
        seen: The page.
        info_hash: The torrent.
        tracker: The tracker it runs on.
        *texts: What the panel must say.

    Returns:
        All it says.
    """
    seen.go(f"/trackers?tab=torrents&panel=torrent:{info_hash}:{tracker}")
    return seen.until(*texts, part=_PANEL)


def _sheet(seen: Screen, film: Film, *texts: str) -> str:
    """Open a film's sheet and wait for what its cross-seed block says.

    Args:
        seen: The page.
        film: The film.
        *texts: What the block must say.

    Returns:
        All it says.
    """
    seen.go(f"/media/tmdb/{film.tmdb}")
    seen.page.locator(_SHEET).scroll_into_view_if_needed()
    return seen.until(*texts, part=_SHEET)


def _search(world: Played, seen: Screen, film: Film, tracker: str) -> None:
    """Ask a film's cross-seed on one tracker from its panel, and have the engine answer.

    Args:
        world: The play.
        seen: The page.
        film: The film.
        tracker: The tracker.
    """
    origin = world.origins[film]
    _panel(seen, origin, ORIGIN, "Cross-seed, tracker by tracker")
    seen.page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    seen.page.locator(f'[data-cross-seed-search="{origin}:{tracker}"]').click()
    seen.until("Queued", part=_PANEL)
    assert world.work() == 1
    row = seen.page.locator(f'[data-part="torrents/cross-seed-row"][data-tracker="{tracker}"]')
    row.and_(seen.page.locator(':not([data-state="notSearched"])')).wait_for()


def _roster(seen: Screen, tracker: str, *texts: str, gone: tuple[str, ...] = ()) -> None:
    """Open the « Trackers » tab and wait for what a tracker's line says.

    Args:
        seen: The page.
        tracker: The tracker.
        *texts: What its line must say.
        gone: What it must not say.
    """
    seen.go("/trackers")
    seen.page.locator('[data-trackers-tab="trackers"]').click()
    seen.until(*texts, part=f'[data-part="trackers/entry"][data-tracker="{tracker}"]', gone=gone)


@pytest.mark.parametrize("width", [390, 1440])
def test_an_injection_that_succeeds_is_read_and_owes_nothing(
    browser: Browser,
    played: tuple[Client, Path, dict[Film, str]],
    app_server: AppServer,
    test_config: Config,
    width: int,
) -> None:
    """The copy is added without a download, shares, is said on both screens, and owes nothing."""
    world = _begin(app_server, test_config, played)
    origin = world.origins[TAKEN]
    with screen(browser, app_server, world.play, "cross-seed-taken", "en", width) as seen:
        _search(world, seen, TAKEN, FIRST)

        copy = world.copy_of(TAKEN, FIRST)
        assert world.pairs(TAKEN) == {FIRST: ("active", None)}
        assert world.obligations() == [(copy, FIRST, origin)]
        held = world.client.items[copy]
        assert (held.state, held.downloaded_bytes, held.tags) == ("stalledUP", 0, ["seed-pure"])
        assert held.save_path == world.client.items[origin].save_path
        assert world.client.deleted == []

        _sheet(seen, TAKEN, "the original, on C411", "Draupnirr active", "DigitalCore not searched yet")
        seen.keep("sheet")
        _panel(seen, origin, ORIGIN, "Draupnirr active injected on")
        seen.keep("original")
        _panel(
            seen,
            copy,
            FIRST,
            "Cross-seed of a torrent already present",
            "none: it is a cross-seed, nothing is owed",
            f"Cross-seed of {TAKEN.title}",
        )
        seen.keep("copy")
        _roster(seen, SECOND, "Cross-seed: active — no torrent")
        _roster(seen, FIRST, "Cross-seed: active — 1 torrent")
        seen.keep("trackers")


@pytest.mark.parametrize(
    ("film", "reason", "said", "counted"),
    [
        (
            REFUSED,
            "inject_failed",
            "The engine could not finish — qBittorrent refused to add the torrent.",
            "Cross-seed: active — no torrent · 1 failure",
        ),
        (
            DIFFERENT,
            "file_list_mismatch",
            "Not the same files — The candidate's file list differs from the original's.",
            "Cross-seed: active — no torrent",
        ),
    ],
    ids=["the client refuses", "the files differ"],
)
@pytest.mark.parametrize("width", [390, 1440])
def test_an_injection_not_made_says_why(
    browser: Browser,
    played: tuple[Client, Path, dict[Film, str]],
    app_server: AppServer,
    test_config: Config,
    film: Film,
    reason: str,
    said: str,
    counted: str,
    width: int,
) -> None:
    """Nothing is added nor owed, both screens say why, and only the engine's failure is counted as one."""
    world = _begin(app_server, test_config, played)
    origin = world.origins[film]
    with screen(browser, app_server, world.play, f"cross-seed-{reason}", "en", width) as seen:
        _search(world, seen, film, FIRST)

        assert world.pairs(film) == {FIRST: ("error", reason)}
        assert world.obligations() == []
        assert set(world.client.items) == set(world.origins.values())
        assert world.client.deleted == []

        _sheet(seen, film, "Draupnirr cross-seed error", said)
        seen.keep("sheet")
        _panel(seen, origin, ORIGIN, "Draupnirr cross-seed error", said, f"Candidate: {film.release} on Draupnirr")
        seen.keep("original")
        _roster(seen, FIRST, counted, gone=() if reason == "inject_failed" else ("failure",))
        seen.keep("trackers")


@pytest.mark.parametrize("width", [390, 1440])
def test_a_switch_turned_off_stops_its_tracker_alone(
    browser: Browser,
    played: tuple[Client, Path, dict[Film, str]],
    app_server: AppServer,
    test_config: Config,
    width: int,
) -> None:
    """Its copy leaves without its files, the other tracker's stays and is still searched."""
    world = _begin(app_server, test_config, played)
    origin = world.origins[TAKEN]
    with screen(browser, app_server, world.play, "cross-seed-switch", "en", width) as seen:
        page = seen.page
        _search(world, seen, TAKEN, FIRST)
        _search(world, seen, TAKEN, SECOND)
        first, second = world.copy_of(TAKEN, FIRST), world.copy_of(TAKEN, SECOND)

        seen.go(f"/trackers?panel=tracker:{FIRST}")
        seen.until("Cross-seed active on this tracker", part=_PANEL)
        page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
        page.locator(f'[data-cross-seed-switch="{FIRST}"]').click()
        seen.until("1 cross-seed is running on Draupnirr", part=_DIALOG)
        # The dialog takes no tap until it has settled.
        page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
        page.locator(f'{_DIALOG} [data-part="dialog/check"]').click()
        page.locator(f'{_DIALOG} [data-part="dialog/check"][aria-checked="true"]').wait_for()
        page.locator(f'{_DIALOG} [data-part="dialog/button"][data-tone="danger"]').click()
        seen.until("those that were running have been stopped", part=_PANEL)
        seen.keep("switched")

        assert world.client.deleted == [(first, False)]
        assert set(world.client.items) == {*world.origins.values(), second}
        assert world.pairs(TAKEN) == {FIRST: ("stopped", None), SECOND: ("active", None)}
        assert world.obligations() == [(second, SECOND, origin)]

        # Read again on a page loaded anew, which no longer knows the switch was turned here.
        seen.go(f"/trackers?panel=tracker:{FIRST}")
        seen.until(
            "Cross-seed off on this tracker",
            "No new cross-seed here any more, and none is in progress.",
            part=_PANEL,
            gone=("continue until",),
        )
        seen.keep("switched-read-again")
        seen.go(f"/trackers?panel=tracker:{SECOND}")
        seen.until("Cross-seed active on this tracker", part=_PANEL)
        _roster(seen, FIRST, "Cross-seed: off on this tracker")
        _roster(seen, SECOND, "Cross-seed: active — 1 torrent")
        _sheet(seen, TAKEN, "DigitalCore active", "Draupnirr stopped")
        _panel(seen, origin, ORIGIN, "Draupnirr stopped", "DigitalCore active")

        # The engine, asked for another film, searches the tracker still on and it alone.
        other = world.origins[REFUSED]
        _panel(seen, other, ORIGIN, "DigitalCore not searched yet")
        assert page.locator(f'[data-part="torrents/cross-seed-row"][data-tracker="{FIRST}"]').count() == 0
        _search(world, seen, REFUSED, SECOND)
        assert REFUSED.release in world.searched(SECOND)
        assert REFUSED.release not in world.searched(FIRST)
