"""RWK's pass and takes, on stand-in trackers and a stand-in client: no tracker or client is reached."""

from __future__ import annotations

import fcntl
import os
import shutil
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire import grab_obligation
from personalscraper.acquire.domain import FollowedSeries, SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError, ProviderName
from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.api.torrent._base import TorrentItem, TorrentLimits, TorrentSource
from personalscraper.api.torrent.qbittorrent import _limit_kwargs
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.app.trackers.ratio_pass import MAX_CANDIDATES, RatioDeps, RatioRunner, history_of, last_pass
from personalscraper.app.trackers.ratio_rules import Titles, in_order
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    TorrentClientEntry,
    TorrentConfig,
    TorrentScope,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.rwk import RwkConfig, RwkTracker, RwkTrackerConfig
from personalscraper.core import disk_space
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests.fixtures.torrent_scope import PRODUCTION

NOW = 1_800_000_000
GIB = 1024**3
PROD = TorrentConfig(
    active="qbit",
    clients={"qbit": TorrentClientEntry(production_scope=PRODUCTION.model_copy(update={"ratio_tag": "rwk-prod"}))},
)


def release(
    number: int,
    *,
    provider: str = "v3x",
    size: int = GIB,
    seeders: int = 1,
    factor: float | None = 0.0,
    title: str | None = None,
) -> TrackerResult:
    """Build one listed release with an invented title; its magnet carries its hash."""
    info_hash = f"{number:040x}"
    return TrackerResult(
        provider=provider,
        tracker_id=str(number),
        title=title or f"Invented.Lantern.{number}.1080p",
        size=ByteSize(size),
        seeders=seeders,
        leechers=0,
        info_hash=info_hash,
        download_url=f"magnet:?xt=urn:btih:{info_hash}",
        is_freeleech=factor == 0,
        freeleech_stated=factor is not None,
        download_factor=factor,
    )


class Listing:
    """A stand-in tracker: answers the listings given, the last one again and again."""

    def __init__(self, *answers: list[TrackerResult] | Exception) -> None:
        """Set the stand-in up."""
        self.answers = list(answers)
        self.asked = 0

    def recent(self) -> list[TrackerResult]:
        """Answer the next listing."""
        answer = self.answers[min(self.asked, len(self.answers) - 1)]
        self.asked += 1
        if isinstance(answer, Exception):
            raise answer
        return list(answer)


class Client:
    """A stand-in download client shared by environments."""

    def __init__(self, sizes: dict[str, int] | None = None) -> None:
        """Set the stand-in up."""
        self.items: list[TorrentItem] = []
        self.sizes = sizes or {}
        self.added: list[dict[str, object]] = []
        self.fails: Exception | None = None
        self.down = False
        self.on_add = lambda info_hash: None

    def every_torrent(self) -> list[TorrentItem]:
        """List what the client holds."""
        if self.down:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        return list(self.items)

    def add(
        self,
        source: TorrentSource,
        *,
        category: str | None = None,
        tags: Sequence[str] = (),
        paused: bool = False,
        limits: TorrentLimits | None = None,
        save_path: Path | None = None,
    ) -> str:
        """Record the add and hold the torrent."""
        self.on_add(source.info_hash)
        if self.fails is not None:
            raise self.fails
        self.added.append(
            {
                "hash": source.info_hash,
                "category": category,
                "tags": list(tags),
                "limits": limits,
                "save_path": save_path,
            }
        )
        self.hold(source.info_hash, self.sizes.get(source.info_hash, GIB), list(tags), category)
        return source.info_hash

    def hold(self, info_hash: str, size: int, tags: list[str], category: str | None = None, name: str = "held") -> None:
        """Hold one torrent."""
        self.items.append(
            TorrentItem(
                hash=info_hash,
                name=name,
                size_bytes=size,
                progress=1.0,
                state="uploading",
                category=category,
                tags=tags,
                ratio=0.0,
                content_path=None,
            )
        )


class World:
    """One environment: its settings, its store, the shared client and the stand-in trackers."""

    def __init__(self, base: Config, root: Path, client: Client, *, torrent: TorrentConfig = PROD) -> None:
        """Set the stand-in up."""
        self.folder = root / "rwk"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.client = client
        self.trackers: dict[str, Listing] = {}
        self.published: list[str] = []
        self.free = 1000 * GIB
        self.library = Titles.of(())
        self.lock = root.parent / "room.lock"
        self.store: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=root / "acquire.db"))
        economy = TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=48 * 3600)
        self.config = base.model_copy(
            update={
                "torrent": torrent,
                "tracker": TrackerConfig(
                    providers={
                        name: TrackerProviderConfig(enabled=True, economy=economy)
                        for name in ("c411", "v3x", "draupnirr")
                    }
                ),
                "rwk": RwkConfig(download_dir=self.folder, free_space_floor_gb=10),
            }
        )
        self.set(mode="on", on=("v3x",))

    def set(self, *, mode: str = "on", on: tuple[str, ...] = ("v3x",), batch: int = 10, **bounds: float) -> None:
        """Write the switches, as the settings page does."""
        trackers = {name: RwkTrackerConfig(enabled=name.value in on, batch=batch) for name in RwkTracker}
        rwk = self.config.rwk.model_copy(update={"mode": mode, "trackers": trackers, **bounds})
        self.config = self.config.model_copy(update={"rwk": rwk})

    def runner(self) -> RatioRunner:
        """Build the runner over this environment."""
        return RatioRunner(
            RatioDeps(
                config=lambda: self.config,
                store=self.store,
                client=self.client,
                trackers=self.trackers,
                transports={},
                library=lambda: self.library,
                publish=self.published.append,
                lock_path=self.lock,
                clock=lambda: NOW,
                free_bytes=lambda folder: self.free,
                sleep=lambda seconds: None,
            )
        )


@pytest.fixture
def world(test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    """A production environment with v3x on."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    made = World(test_config, tmp_path / "prod", Client())
    yield made
    made.store.close()


def owed(world: World, number: int) -> int:
    """Count the obligations written for a release."""
    return len(world.store.seed.list_active_by_hash(f"{number:040x}"))


def reasons(world: World) -> list[str | None]:
    """Read why each candidate of the last pass was not taken."""
    said = last_pass(world.store)
    assert said is not None
    return [candidate.not_taken for candidate in said.candidates]


def test_off_or_no_tracker_searches_nothing(world: World) -> None:
    """Off or no tracker searches nothing."""
    listing = world.trackers["v3x"] = Listing([release(1)])
    for mode, on in (("off", ("v3x",)), ("on", ())):
        world.set(mode=mode, on=on)
        assert world.runner().run("r1", by_hand=True) is None
    assert listing.asked == 0 and last_pass(world.store) is None and world.client.added == []


def test_trial_says_what_it_would_take_and_takes_nothing(world: World) -> None:
    """Trial says what it would take and takes nothing."""
    world.set(mode="trial")
    listing = world.trackers["v3x"] = Listing([release(1), release(2, factor=0.5), release(3, factor=None)])
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    assert [(c.title, c.taken, c.not_taken) for c in said.candidates] == [("Invented.Lantern.1.1080p", False, "trial")]
    assert said.trackers[0].seen == 3 and said.trackers[0].free == 1
    assert {row["reason"]: row["count"] for row in said.trackers[0].refused} == {
        "freeleech_unstated": 1,
        "not_free": 1,
    }
    assert listing.asked == 1 and world.client.added == [] and owed(world, 1) == 0
    assert world.published


def test_a_release_is_refused_for_each_reason_size_before_order(world: World) -> None:
    """A release is refused for each reason size before order."""
    world.set(mode="trial")
    world.client.hold(f"{8:040x}", GIB, [])
    world.library = Titles.of([(None, "Invented Harbour", 2020)])
    world.trackers["v3x"] = Listing(
        [
            release(1, size=539 * GIB),
            release(2, seeders=0),
            release(3, seeders=4),
            release(4, size=0),
            release(6, title="Invented.Harbour.2020.1080p"),
            release(8),
            release(9),
        ]
    )
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    assert [c.id for c in said.candidates] == ["v3x:9"]
    assert {row["reason"]: row["count"] for row in said.trackers[0].refused} == {
        "too_large": 1,
        "no_seeder": 1,
        "too_many_seeders": 1,
        "size_unknown": 1,
        "in_library": 1,
        "in_client": 1,
    }


def test_the_most_points_per_take_then_the_fewest_seeders(world: World) -> None:
    """A tracker takes few releases a day: the one that earns the most whole goes first, not the densest."""
    world.set(mode="trial", on=("v3x", "draupnirr"))
    world.trackers["v3x"] = Listing([release(2, size=GIB // 10), release(3, seeders=3), release(1, size=2 * GIB)])
    world.trackers["draupnirr"] = Listing(
        [release(4, provider="draupnirr", seeders=2), release(5, provider="draupnirr", seeders=1)]
    )
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    assert [c.id for c in said.candidates] == ["v3x:1", "draupnirr:5", "v3x:3", "draupnirr:4", "v3x:2"]
    assert said.candidates[0].points_source == "published" and said.candidates[1].ranked_by == "seeders"


def test_releases_that_earn_the_same_go_by_seeders_then_by_size() -> None:
    """Under the published rule's floor every size earns the same: the disk it costs then decides."""
    listed = [release(1, size=GIB // 5), release(2, size=GIB // 10), release(3, size=GIB // 20, seeders=2)]
    assert [r.tracker_id for r in in_order(RwkTracker.V3X, listed)] == ["2", "1", "3"]


def test_a_release_over_the_room_left_leaves_it_to_the_next(world: World) -> None:
    """The one that earns the most does not fit under the ceiling: the next that fits is taken."""
    world.set(disk_ceiling_gb=1)
    world.trackers["v3x"] = Listing([release(1, size=2 * GIB), release(2, size=GIB // 2)])
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    assert [(c.id, c.taken, c.not_taken) for c in said.candidates] == [
        ("v3x:1", False, "ceiling_reached"),
        ("v3x:2", True, None),
    ]


def test_on_takes_writes_the_obligation_before_the_add_and_records_cost_zero(world: World) -> None:
    """On takes writes the obligation before the add and records cost zero."""
    world.trackers["v3x"] = Listing([release(1)])
    before: list[int] = []
    world.client.on_add = lambda info_hash: before.append(owed(world, 1))
    said = world.runner().run("r1", by_hand=False)
    assert said is not None and said.candidates[0].taken
    assert before == [1]
    added = world.client.added[0]
    assert added["tags"] == ["v3x", "tm-prod", "rwk-prod"] and added["category"] is None
    assert added["save_path"] == world.folder
    assert added["limits"] == TorrentLimits(ratio=-1, seed_time_minutes=-1)
    row = world.store.seed.list_active_by_hash(f"{1:040x}")[0]
    assert (row.source_tracker, row.min_seed_time_s) == ("v3x", 48 * 3600)
    assert grab_obligation.unconfirmed(world.store) == {}
    assert world.store.grab_costs.by_hashes([f"{1:040x}"])[f"{1:040x}"].cost.download_factor == 0.0
    # The listing, then one more right before the add.
    assert world.trackers["v3x"].asked == 2


def test_a_freeleech_that_ended_is_not_added(world: World) -> None:
    """A freeleech that ended is not added."""
    world.trackers["v3x"] = Listing([release(1)], [release(1, factor=1.0)])
    world.runner().run("r1", by_hand=False)
    assert reasons(world) == ["freeleech_gone"] and world.client.added == [] and owed(world, 1) == 0
    world.trackers["v3x"] = Listing([release(1)], ApiError(ProviderName.V3X, 500, "boom"))
    world.runner().run("r2", by_hand=False)
    assert world.client.added == [] and owed(world, 1) == 0


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        ("client", "client_unavailable"),
        ("folder", "folder_unavailable"),
        ("no_folder", "no_folder"),
        ("tag", "no_tag"),
        ("rules", "rules_unknown"),
        ("size", "size_unknown"),
        ("ceiling", "ceiling_reached"),
        ("floor", "floor_reached"),
        ("lock", "lock_busy"),
        ("breach", "tracker_breached"),
        ("batch", "batch_reached"),
    ],
)
def test_what_cannot_be_read_or_has_no_room_takes_nothing(world: World, spoil: str, why: str) -> None:
    """What cannot be read or has no room takes nothing."""
    world.trackers["v3x"] = Listing([release(1)])
    handle = None
    if spoil == "client":
        listing = world.trackers["v3x"]

        class Dropping(Listing):
            """Dropping."""

            def recent(self) -> list[TrackerResult]:
                """Answer the next listing."""
                answer = listing.recent()
                world.client.down = True
                return answer

        world.trackers["v3x"] = Dropping([release(1)])
    elif spoil == "folder":
        world.folder.rmdir()
    elif spoil == "no_folder":
        world.set(download_dir=None)  # type: ignore[arg-type]
    elif spoil == "tag":
        world.config = world.config.model_copy(
            update={
                "torrent": TorrentConfig(
                    active="qbit", clients={"qbit": TorrentClientEntry(production_scope=PRODUCTION)}
                )
            }
        )
    elif spoil == "rules":
        world.config = world.config.model_copy(
            update={"tracker": TrackerConfig(providers={"v3x": TrackerProviderConfig(enabled=True)})}
        )
    elif spoil == "size":
        world.client.hold("e" * 40, 0, ["rwk-dev"])
    elif spoil == "ceiling":
        world.client.hold("e" * 40, 100 * GIB, ["rwk-dev"])
    elif spoil == "floor":
        world.free = 10 * GIB
    elif spoil == "lock":
        handle = os.open(world.lock, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(handle, fcntl.LOCK_EX)
    elif spoil == "breach":
        world.store.seed.add(
            SeedObligation(
                info_hash="f" * 40,
                source_tracker="v3x",
                min_seed_time_s=1,
                min_ratio=1.0,
                added_at=NOW - 10,
                dispatched_path=None,
            )
        )
        world.store._ensure_open().execute("UPDATE seed_obligation SET breached_at = ?", (NOW - 5,))
        world.store._ensure_open().commit()
    elif spoil == "batch":
        world.set(batch=1)
        world.store.ratio.record_take("d" * 40, "v3x", NOW - 60)
    world.runner().run("r1", by_hand=False)
    if handle is not None:
        os.close(handle)
    assert reasons(world) == [why]
    assert world.client.added == [] and owed(world, 1) == 0 and grab_obligation.unconfirmed(world.store) == {}


def test_ten_held_on_draupnirr_and_no_more(world: World) -> None:
    """Ten held on draupnirr and no more."""
    world.set(on=("draupnirr",), batch=50)
    for number in range(100, 110):
        world.client.hold(f"{number:040x}", GIB, ["draupnirr", "rwk-prod"])
    world.trackers["draupnirr"] = Listing([release(1, provider="draupnirr")])
    world.runner().run("r1", by_hand=False)
    assert reasons(world) == ["held_limit"]


def test_two_environments_fill_one_ceiling(world: World, test_config: Config, tmp_path: Path) -> None:
    """Two environments fill one ceiling."""
    preprod_torrent = TorrentConfig(
        active="qbit",
        clients={
            "qbit": TorrentClientEntry(
                scope=TorrentScope(category="tm-preprod", download_root=tmp_path / "preprod", ratio_tag="rwk-preprod")
            )
        },
    )
    other = World(test_config, tmp_path / "preprod", world.client, torrent=preprod_torrent)
    sizes = {f"{1:040x}": 2 * GIB, f"{2:040x}": 2 * GIB}
    world.client.sizes.update(sizes)
    for one in (world, other):
        one.set(disk_ceiling_gb=3)
    world.trackers["v3x"] = Listing([release(1, size=2 * GIB)])
    other.trackers["v3x"] = Listing([release(2, size=2 * GIB)])
    world.runner().run("r1", by_hand=False)
    other.runner().run("r2", by_hand=False)
    assert len(world.client.added) == 1
    assert reasons(other) == ["ceiling_reached"]
    other.store.close()


def test_a_sandbox_keeps_to_its_own_category_and_roots(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A sandbox keeps to its own category and roots."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    scope = TorrentScope(category="tm-preprod", download_root=tmp_path / "preprod", ratio_tag="rwk-preprod")
    world.config = world.config.model_copy(
        update={"torrent": TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(scope=scope)})}
    )
    world.trackers["v3x"] = Listing([release(1)])
    world.runner().run("r1", by_hand=False)
    # The test folder is under no marked sandbox root.
    assert reasons(world) == ["folder_outside_sandbox"] and world.client.added == []


def test_a_refused_add_leaves_no_obligation(world: World) -> None:
    """A refused add leaves no obligation."""
    world.client.fails = ApiError(ProviderName.QBITTORRENT, 0, "Fails.")
    world.trackers["v3x"] = Listing([release(1)])
    world.runner().run("r1", by_hand=False)
    assert reasons(world) == ["add_failed"]
    assert owed(world, 1) == 0 and grab_obligation.unconfirmed(world.store) == {}
    assert world.store.ratio.taken_since("v3x", 0) == 0


def test_a_crash_between_the_obligation_and_the_add_keeps_the_mark_the_sweep_reads(world: World) -> None:
    """A crash between the obligation and the add keeps the mark the sweep reads."""

    class Crash(BaseException):
        """Crash."""

        pass

    def crash(info_hash: str) -> None:
        """Stop the process before the add."""
        raise Crash

    world.client.on_add = crash
    world.trackers["v3x"] = Listing([release(1)])
    with pytest.raises(Crash):
        world.runner().run("r1", by_hand=False)
    assert owed(world, 1) == 1 and list(grab_obligation.unconfirmed(world.store)) == [f"{1:040x}"]
    said = last_pass(world.store)
    assert said is not None and said.ended_at == NOW


def test_off_during_a_pass_stops_at_the_next_item(world: World) -> None:
    """Off during a pass stops at the next item."""
    world.client.on_add = lambda info_hash: world.set(mode="off")
    world.trackers["v3x"] = Listing([release(1), release(2)])
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    assert [(c.taken, c.not_taken) for c in said.candidates] == [(True, None), (False, "off")]
    assert said.stopped_reason == "off" and len(world.client.added) == 1


def test_taking_one_by_hand_applies_every_check_even_in_trial(world: World) -> None:
    """Taking one by hand applies every check even in trial."""
    world.set(mode="trial")
    world.trackers["v3x"] = Listing([release(1), release(2)])
    world.runner().run("r1", by_hand=True)
    assert world.runner().take("r2", "v3x:1") is None
    assert [call["hash"] for call in world.client.added] == [f"{1:040x}"]
    world.set(mode="trial", on=())
    assert world.runner().take("r3", "v3x:2") == "tracker_off"
    world.set(mode="off")
    assert world.runner().take("r4", "v3x:2") == "off"
    said = last_pass(world.store)
    assert said is not None
    assert [(c.taken, c.not_taken) for c in said.candidates] == [(True, None), (False, "off")]


@pytest.mark.parametrize(
    ("moved", "why"),
    [
        ("library", "in_library"),
        ("follow", "followed"),
        ("seeders", "no_seeder"),
        ("name", "in_client"),
        ("unread", "library_unreadable"),
    ],
)
def test_what_a_pass_refuses_is_refused_by_hand_too(world: World, moved: str, why: str) -> None:
    """The last pass may be hours old: what changed since refuses the take, and nothing is added nor owed."""
    world.set(mode="trial")
    title = "Invented Lantern 2020 1080p"
    world.trackers["v3x"] = Listing([release(1, title=title)])
    runner = world.runner()
    runner.run("r1", by_hand=True)
    held = Titles.of([(None, "Invented Lantern", 2020)])
    if moved == "library":
        world.library = held
    elif moved == "follow":
        world.store.follow.add(
            FollowedSeries(
                media_ref=MediaRef(tmdb_id=424242), title="Invented Lantern", added_at=1, kind="movie", year=2020
            )
        )
    elif moved == "seeders":
        world.trackers["v3x"] = Listing([release(1, title=title, seeders=0)])
    elif moved == "name":
        world.client.hold("f" * 40, GIB, [], name=title)
    else:
        runner = RatioRunner(replace(runner._deps, library=lambda: 1 / 0))

    assert runner.take("r2", "v3x:1") == why
    assert world.client.added == [] and owed(world, 1) == 0


def test_only_the_last_passes_are_kept(world: World) -> None:
    """Only the last passes are kept."""
    world.set(mode="trial")
    world.trackers["v3x"] = Listing([release(1)])
    for number in range(25):
        world.runner().run(f"r{number:02d}", by_hand=False)
    rows = world.store._ensure_open().execute("SELECT COUNT(*) FROM ratio_pass").fetchone()[0]
    assert rows == 20 and last_pass(world.store).run_uid == "r24"  # type: ignore[union-attr]


def test_a_ratio_torrent_is_added_outside_every_limit_of_the_client() -> None:
    """No global ratio, time or idle limit may pause or remove it while it owes its seeding."""
    assert _limit_kwargs(TorrentLimits(ratio=-1, seed_time_minutes=-1)) == {
        "ratio_limit": -1,
        "seeding_time_limit": -1,
        "inactive_seeding_time_limit": -1,
    }


@pytest.mark.parametrize(
    ("failure", "client_silent"),
    [
        # The connection broke and the client cannot be read back: it may hold the torrent.
        (TorrentUnreachableError(provider="qbittorrent", http_status=0, message="broken"), True),
        # The connection broke and the torrent is not listed yet: it may be listed later.
        (TorrentUnreachableError(provider="qbittorrent", http_status=0, message="broken"), False),
        # A refusal, and nothing can read back that the torrent is not there.
        (ApiError(ProviderName.QBITTORRENT, 0, "Fails."), True),
    ],
)
def test_an_add_of_unknown_outcome_keeps_the_obligation(world: World, failure: Exception, client_silent: bool) -> None:
    """Only a true refusal AND a client read that does not list the torrent withdraw what it may owe."""

    def broken(info_hash: str) -> None:
        """Break the add, and the client with it."""
        world.client.down = client_silent

    world.client.on_add = broken
    world.client.fails = failure
    world.trackers["v3x"] = Listing([release(1)])

    world.runner().run("r1", by_hand=False)

    assert reasons(world) == ["add_failed"]
    assert owed(world, 1) == 1 and list(grab_obligation.unconfirmed(world.store)) == [f"{1:040x}"]


def test_a_cut_list_says_how_many_releases_it_leaves_out(world: World) -> None:
    """The list stops at its bound: the pass says how many releases it may take are not in it."""
    world.set(mode="trial", on=("v3x", "draupnirr"))
    world.trackers["v3x"] = Listing([release(number) for number in range(1, 71)])
    world.trackers["draupnirr"] = Listing([release(number, provider="draupnirr") for number in range(101, 106)])
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    assert len(said.candidates) == MAX_CANDIDATES
    assert said.candidates_left_out == 75 - MAX_CANDIDATES
    kept = last_pass(world.store)
    assert kept is not None and kept.candidates_left_out == 15


def test_a_pass_says_to_history_what_it_read_and_what_it_took(world: World) -> None:
    """A run of RWK has words in History: what was read, what was free, and each release taken, by name."""
    world.trackers["v3x"] = Listing([release(1), release(2, factor=0.5)])
    said = world.runner().run("r1", by_hand=False)
    assert said is not None
    counts, took = history_of(said)
    assert counts == {"ratio_seen": 2, "ratio_free": 1, "ratio_taken": 1}
    assert [(one.code.value, one.params) for one in took] == [
        ("step.ratio.took", {"name": "Invented.Lantern.1.1080p", "tracker": "v3x"})
    ]


def test_a_cross_seeds_old_stamp_holds_no_taking_back(world: World) -> None:
    """A cross-seed owes nothing (ruling 2027-01-01): its broken stamp pauses nothing."""
    world.trackers["v3x"] = Listing([release(1)])
    world.store.seed.add(
        SeedObligation(
            info_hash="f" * 40,
            source_tracker="v3x",
            min_seed_time_s=1,
            min_ratio=1.0,
            added_at=NOW - 10,
            dispatched_path=None,
            breached_at=NOW - 5,
            cross_seed_of="e" * 40,
        )
    )

    world.runner().run("r1", by_hand=False)

    assert "tracker_breached" not in reasons(world)


class _Stopped(BaseException):
    """The process ends here."""


def test_a_take_stopped_right_after_the_client_has_it_counts_in_the_day(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uncounted, the next pass would take one more than the day allows; what it owes is written."""
    world.set(batch=1)
    world.trackers["v3x"] = Listing([release(1), release(2)])
    add = Client.add

    def added_then_stopped(self: Client, *args: object, **kwargs: object) -> str:
        """The client holds it, and nothing else is written."""
        add(self, *args, **kwargs)  # type: ignore[arg-type]
        raise _Stopped

    with monkeypatch.context() as patch, pytest.raises(_Stopped):
        patch.setattr(Client, "add", added_then_stopped)
        world.runner().run("r1", by_hand=False)
    assert owed(world, 1) == 1

    world.runner().run("r2", by_hand=False)

    assert [one["hash"] for one in world.client.added] == [f"{1:040x}"]
    assert reasons(world) == ["batch_reached"]


@pytest.mark.parametrize("ahead", ["filing", "download"])
def test_what_is_under_way_takes_the_room_before_a_ratio_release(world: World, ahead: str) -> None:
    """A filing, or a download under way, goes before RWK: its room is not RWK's, and a filing ignores RWK's."""
    world.trackers["v3x"] = Listing([release(1)])
    world.free = 100 * GIB
    if ahead == "download":
        world.client.hold("e" * 40, 90 * GIB, [])
        world.client.items[-1] = replace(world.client.items[-1], progress=0.0, state="downloading")
        world.runner().run("r1", by_hand=False)
    else:
        with disk_space.filing_promise(world.folder, 90 * GIB, landing=()):
            world.runner().run("r1", by_hand=False)

    assert reasons(world) == ["floor_reached"]
    assert world.client.added == []


def test_a_ratio_download_under_way_takes_nothing_from_a_filing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The filing of a real medium counts on the room RWK's own torrents have still to write."""
    monkeypatch.setattr(shutil, "disk_usage", lambda path: disk_space.DiskUsage(200 * GIB, 100 * GIB, 100 * GIB))
    world.client.hold("e" * 40, 90 * GIB, ["rwk-prod"])
    world.client.items[-1] = replace(world.client.items[-1], progress=0.0, state="downloading")

    assert disk_space.free_for_module(world.folder, world.client.every_torrent()) == 10 * GIB
    assert disk_space.free_for_filing(world.folder) == 100 * GIB
