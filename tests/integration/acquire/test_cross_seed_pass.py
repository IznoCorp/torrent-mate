"""One cross-seed pass: every tracker still due, its pair state and its events (K6 P7, DESIGN §§ 2.2, 2.10).

Several fake trackers, the fakes of :mod:`tests.integration.acquire.test_cross_seed_service`, a real
store on ``tmp_path``.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire._title_keys import title_keys
from personalscraper.acquire.cross_seed import CrossSeedService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected, CrossSeedSearched
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._follows import follow_of
from tests.fixtures.torrent_scope import OTHER_CATEGORY, SCOPED_TORRENT_CONFIG, torrent
from tests.integration.acquire.test_cross_seed_service import (
    _SOURCE_HASH,
    FakeRegistry,
    FakeTorrentClient,
    FakeTracker,
    FakeTransport,
    FakeWallClock,
    _build_service,
    _candidate_result,
    _derive_injected_hash,
    _scoped_check_scenario,
    _source_item,
    _tracker_provider,
    make_config,
    make_registry,
    make_torrent_bytes,
)

_ORIGIN = "c411"
_NAME = "Movie.2024.1080p.BluRay.x264-GROUP"
_SIZE = 2_000_000_000
_FILES = [(f"{_NAME}.mkv", _SIZE)]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real store on ``tmp_path/acquire.db``, closed afterwards."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _torrent(tracker: str, **changes: Any) -> bytes:
    """Return a ``.torrent`` of the origin's files, with the info-hash of *tracker*'s own ``source`` marker."""
    changes.setdefault("source", tracker)
    changes.setdefault("files", _FILES)
    return make_torrent_bytes(name=_NAME, **changes)


class _CountingTransport(FakeTransport):
    """A fake transport that remembers every URL it was asked."""

    def __init__(self, provider_name: str) -> None:
        """Start with nothing asked."""
        super().__init__(provider_name=provider_name)
        self.asked: list[str] = []

    def get_bytes(self, url: str) -> bytes:
        """Remember *url* and answer it."""
        self.asked.append(url)
        return super().get_bytes(url)


class _CountingTracker(FakeTracker):
    """A fake tracker that counts the searches it received."""

    searches = 0

    def search(self, *args: Any, **kwargs: Any) -> list[TrackerResult]:
        """Count the search and answer it."""
        self.searches += 1
        return super().search(*args, **kwargs)


@dataclass
class _Scene:
    """One origin torrent, its other trackers and everything a pass touched."""

    service: CrossSeedService
    client: FakeTorrentClient
    registry: FakeRegistry
    store: ConcreteAcquireStore
    trackers: dict[str, _CountingTracker]
    transports: dict[str, _CountingTransport]
    events: list[Event]

    def searched(self) -> list[tuple[str, str]]:
        """Return the ``(tracker, state)`` of every ``CrossSeedSearched``, in order."""
        return [(e.tracker, e.state) for e in self.events if isinstance(e, CrossSeedSearched)]

    def recent(self, tracker: str) -> bool:
        """Whether the history holds a search of *tracker* inside the window."""
        return self.store.cross_seed.was_searched_recently(_SOURCE_HASH, tracker, days=3)

    def obligations(self) -> list[tuple[str, str]]:
        """Return the ``(info_hash, tracker)`` of every open obligation under the origin's folder."""
        found = self.store.seed.find_active_under(Path(_source_item().save_path))
        return sorted((o.info_hash, o.source_tracker) for o in found)


def _scene(
    tmp_path: Path,
    store: ConcreteAcquireStore,
    offers: dict[str, list[bytes]],
    *,
    item: TorrentItem | None = None,
    providers: dict[str, TrackerProviderConfig] | None = None,
    sizes: dict[str, int] | None = None,
    title_ids: Any = None,
) -> _Scene:
    """Build a scene: the origin on c411, and one tracker per entry of *offers* answering those torrents.

    Args:
        tmp_path: Pytest temporary directory.
        store: Real acquire store.
        offers: ``{tracker: [candidate .torrent bytes, …]}``; c411 is always there and answers nothing
            unless named.
        item: The origin torrent (default: a c411 grab).
        providers: Tracker configuration (default: every tracker enabled and switched on).
        sizes: Published size per tracker's candidates (default: the origin's).
        title_ids: The title-ids port given to the service (default: the service's own).

    Returns:
        The scene.
    """
    item = item or _source_item()
    offers = {_ORIGIN: [], **offers}
    client = FakeTorrentClient(completed=[item])
    client.seed_files(item.hash, _FILES)
    client.seed_properties(item.hash, {"piece_size": 262144})
    trackers: dict[str, _CountingTracker] = {}
    transports: dict[str, _CountingTransport] = {}
    for name, torrents in offers.items():
        transport = _CountingTransport(name)
        results = []
        for index, data in enumerate(torrents):
            url = f"https://{name}.example.com/dl/{index}"
            transport.seed(url, data)
            result = _candidate_result(provider=name, download_url=url, title=f"{_NAME}.{name}.{index}")
            result.size = ByteSize(bytes=(sizes or {}).get(name, _SIZE))
            results.append(result)
        transports[name] = transport
        trackers[name] = _CountingTracker(provider=name, transport=transport, results=results)
    registry = make_registry(dict(trackers), priority=list(trackers))
    config = make_config(
        tmp_path,
        tracker_providers=providers or {name: _tracker_provider() for name in trackers},
        tracker_priority=list(trackers),
    )
    events: list[Event] = []
    bus = EventBus()
    for cls in (CrossSeedInjected, CrossSeedRejected, CrossSeedSearched):
        bus.subscribe(cls, events.append)
    service = _build_service(config, store, client, registry, event_bus=bus)
    if title_ids is not None:
        wall_clock = FakeWallClock()
        service = CrossSeedService(
            registry=registry,  # type: ignore[arg-type]
            lister=client,
            injector=client,
            controller=client,
            tagger=client,
            store=store,
            config=config,
            event_bus=bus,
            sleep=wall_clock.sleep,
            wall_clock=wall_clock,
            title_ids=title_ids,
        )
    return _Scene(service, client, registry, store, trackers, transports, events)


def _age_history(tmp_path: Path) -> None:
    """Move every recorded search out of the re-search window."""
    with sqlite3.connect(tmp_path / "acquire.db") as conn:
        conn.execute("UPDATE cross_seed_history SET searched_at = 0")
    conn.close()


class TestEveryDueTracker:
    """One pass goes to every tracker still due, and no further than those."""

    def test_two_trackers_match_two_entries_two_pairs_two_obligations(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """No return at the first match: each tracker gets its entry, its active pair and its obligation."""
        draupnirr, v3x = _torrent("draupnirr"), _torrent("v3x")
        scene = _scene(tmp_path, store, {"draupnirr": [draupnirr], "v3x": [v3x]})
        before = time.time()

        result = scene.service.check(_SOURCE_HASH)

        after = time.time()
        hashes = [_derive_injected_hash(draupnirr), _derive_injected_hash(v3x)]
        assert result.injected == hashes
        pairs = {p.tracker: p for p in store.cross_seed_pairs.of_source(_SOURCE_HASH)}
        assert {name: (p.state, p.entry_hash, p.via) for name, p in pairs.items()} == {
            "draupnirr": ("active", hashes[0], "search"),
            "v3x": ("active", hashes[1], "search"),
        }
        assert pairs["v3x"].candidate == f"{_NAME}.v3x.0"
        # ``at`` is the injection's instant, which the interface reads as the last injection.
        assert all(pair.at is not None and before <= pair.at <= after for pair in pairs.values())
        assert scene.obligations() == sorted([(hashes[0], "draupnirr"), (hashes[1], "v3x")])

    def test_the_origin_and_the_switched_off_tracker_receive_no_query(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The search is restricted to the due trackers."""
        scene = _scene(
            tmp_path,
            store,
            {"draupnirr": [], "v3x": [], "digitalcore": []},
            providers={
                _ORIGIN: _tracker_provider(),
                "draupnirr": _tracker_provider(),
                "v3x": _tracker_provider(cross_seed=False),
                "digitalcore": _tracker_provider(enabled=False),
            },
        )

        scene.service.check(_SOURCE_HASH)

        assert {name: t.searches for name, t in scene.trackers.items()} == {
            _ORIGIN: 0,
            "draupnirr": 1,
            "v3x": 0,
            "digitalcore": 0,
        }

    def test_only_the_named_trackers_are_searched(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """``trackers`` narrows the due list, it never widens it."""
        scene = _scene(tmp_path, store, {"draupnirr": [], "v3x": []})

        scene.service.check(_SOURCE_HASH, trackers=["v3x", _ORIGIN])

        assert {name: t.searches for name, t in scene.trackers.items()} == {_ORIGIN: 0, "draupnirr": 0, "v3x": 1}

    def test_a_tracker_whose_attempts_did_not_run_is_not_recorded_as_searched(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """A pass that dies on one tracker leaves the next one to be searched again."""
        scene = _scene(tmp_path, store, {"draupnirr": [_torrent("draupnirr")], "v3x": [_torrent("v3x")]})
        scene.client.inject = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("killed"))  # type: ignore[method-assign]

        with pytest.raises(RuntimeError):
            scene.service.check(_SOURCE_HASH)

        assert scene.recent("v3x") is False
        assert scene.transports["v3x"].asked == []
        assert scene.service.due_trackers(_source_item()) == ["draupnirr", "v3x"]

    def test_an_active_pair_is_not_injected_again_after_the_window(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """One entry, one obligation, however old the search is."""
        data = _torrent("draupnirr")
        scene = _scene(tmp_path, store, {"draupnirr": [data]})
        scene.service.check(_SOURCE_HASH)
        _age_history(tmp_path)

        second = scene.service.check(_SOURCE_HASH)

        assert second.skipped is True
        assert second.skip_reason == "nothing_due"
        assert len(scene.client.injected) == 1
        assert scene.obligations() == [(_derive_injected_hash(data), "draupnirr")]

    def test_the_same_hash_on_a_second_tracker_is_left_alone(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """An entry another pair holds is never injected, rechecked nor deleted again."""
        shared = _torrent("shared")
        scene = _scene(tmp_path, store, {"draupnirr": [shared], "v3x": [shared]})

        scene.service.check(_SOURCE_HASH)

        assert len(scene.client.injected) == 1
        assert scene.client.deleted == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "v3x")
        assert pair is not None and (pair.state, pair.reason) == ("error", "self_candidate")
        assert scene.obligations() == [(_derive_injected_hash(shared), "draupnirr")]

    def test_the_entry_of_an_earlier_pass_is_left_alone(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A tracker asked later, offering the hash already running, neither adds, rechecks nor deletes it."""
        shared = _torrent("shared")
        scene = _scene(tmp_path, store, {"draupnirr": [shared], "v3x": [shared]})
        scene.registry.seed_errored({"v3x"})
        scene.service.check(_SOURCE_HASH)
        scene.registry.seed_errored(set())

        scene.service.check(_SOURCE_HASH)

        assert len(scene.client.injected) == 1
        assert scene.client.deleted == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "v3x")
        assert pair is not None and (pair.state, pair.reason) == ("error", "self_candidate")

    def test_an_untagged_c411_torrent_is_not_searched_on_c411(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """With no tracker tag, the origin is read from the announce host."""
        item = dataclasses.replace(_source_item(tags=[]), tracker_url="https://c411.org/announce/PASSKEY")
        scene = _scene(tmp_path, store, {"draupnirr": []}, item=item)

        scene.service.check(_SOURCE_HASH)

        assert scene.trackers[_ORIGIN].searches == 0
        assert scene.trackers["draupnirr"].searches == 1

    def test_the_engine_off_touches_nothing(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """No client call, no tracker call, no write, by hand either."""
        scene = _scene(tmp_path, store, {"draupnirr": [_torrent("draupnirr")]})
        scene.service._config = make_config(tmp_path, cross_seed_enabled=False)
        calls: list[str] = []
        scene.client.get_completed = lambda: calls.append("get_completed") or []  # type: ignore[method-assign,func-returns-value]

        result = scene.service.check(_SOURCE_HASH, by_hand=True)

        assert result.skip_reason == "disabled"
        assert calls == []
        assert scene.trackers["draupnirr"].searches == 0
        assert store.cross_seed_pairs.all() == []
        assert scene.recent("draupnirr") is False
        assert scene.events == []


class TestPairStates:
    """Every outcome of DESIGN § 2.2 is written on its pair."""

    def test_no_candidate_is_no_match(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A tracker that answers nothing is recorded as searched, with ``noMatch``."""
        scene = _scene(tmp_path, store, {"draupnirr": []})

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None and (pair.state, pair.reason, pair.candidate) == ("noMatch", None, None)
        assert scene.recent("draupnirr") is True
        assert scene.searched() == [("draupnirr", "noMatch")]

    def test_a_failure_is_kept_over_a_later_mismatch(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """All refused: ``error``, the failed candidate's reason and name."""
        scene = _scene(tmp_path, store, {"draupnirr": [b"not a torrent", _torrent("draupnirr", piece_length=524288)]})

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None
        assert (pair.state, pair.reason, pair.candidate) == ("error", "fetch_failed", f"{_NAME}.draupnirr.0")

    def test_mismatches_alone_keep_the_last_one(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """All mismatches: the last candidate's reason."""
        scene = _scene(
            tmp_path,
            store,
            {"draupnirr": [_torrent("a", piece_length=524288), _torrent("b", files=[("other.mkv", _SIZE)])]},
        )

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None
        assert (pair.reason, pair.candidate) == ("file_list_mismatch", f"{_NAME}.draupnirr.1")

    def test_a_tracker_down_leaves_the_pair_unchanged_in_an_automatic_pass(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """No pair, no history, no event: the next pass asks again."""
        scene = _scene(tmp_path, store, {"draupnirr": []})
        scene.registry.seed_errored({"draupnirr"})

        scene.service.check(_SOURCE_HASH)

        assert store.cross_seed_pairs.of_source(_SOURCE_HASH) == []
        assert scene.recent("draupnirr") is False
        assert scene.searched() == []

    def test_a_tracker_down_is_fetch_failed_in_a_hand_search(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The person who asked gets an answer; the tracker still counts as not searched."""
        scene = _scene(tmp_path, store, {"draupnirr": []})
        scene.registry.seed_errored({"draupnirr"})

        scene.service.check(_SOURCE_HASH, by_hand=True)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None and (pair.state, pair.reason, pair.candidate) == ("error", "fetch_failed", None)
        assert scene.recent("draupnirr") is False
        assert scene.searched() == [("draupnirr", "error")]

    def test_a_claim_another_process_holds_survives_a_no_match(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """An outcome that injected nothing never closes an open attempt."""
        scene = _scene(tmp_path, store, {"draupnirr": []})
        assert store.cross_seed_pairs.begin_attempt(_SOURCE_HASH, "draupnirr", "f" * 40, 1.0)

        scene.service.check(_SOURCE_HASH)

        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None and (pair.state, pair.attempt_hash) == (None, "f" * 40)
        assert scene.recent("draupnirr") is False
        assert scene.searched() == []

    @pytest.mark.parametrize("published", [int(_SIZE * 1.011), int(_SIZE * 0.989)])
    def test_a_candidate_of_another_size_is_never_downloaded(
        self, tmp_path: Path, store: ConcreteAcquireStore, published: int
    ) -> None:
        """More than 1 % away from the origin's size: ``file_list_mismatch`` on the published figure alone."""
        scene = _scene(tmp_path, store, {"draupnirr": [_torrent("draupnirr")]}, sizes={"draupnirr": published})

        scene.service.check(_SOURCE_HASH)

        assert scene.transports["draupnirr"].asked == []
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None and (pair.state, pair.reason) == ("error", "file_list_mismatch")

    @pytest.mark.parametrize("published", [0, int(_SIZE * 1.009), int(_SIZE * 0.991)])
    def test_an_unknown_or_close_size_is_downloaded(
        self, tmp_path: Path, store: ConcreteAcquireStore, published: int
    ) -> None:
        """A size of 0 is unknown; within 1 % is the site rounding."""
        scene = _scene(tmp_path, store, {"draupnirr": [_torrent("draupnirr")]}, sizes={"draupnirr": published})

        result = scene.service.check(_SOURCE_HASH)

        assert len(result.injected) == 1

    @pytest.mark.parametrize(
        ("case", "logged", "stored"),
        [
            ("shared_hash", "shared_hash", "self_candidate"),
            ("category_missing", "category_missing", "inject_failed"),
            ("outside_root", "save_path_outside_root", "inject_failed"),
        ],
    )
    def test_a_scope_refusal_is_stored_under_the_closed_list(
        self, tmp_path: Path, store: ConcreteAcquireStore, case: str, logged: str, stored: str
    ) -> None:
        """The result and the event keep the precise code; the pair holds one of the contract's."""
        save_path = "/elsewhere/downloads" if case == "outside_root" else None
        service, client, candidate_hash = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG, save_path)
        if case == "shared_hash":
            client.seed_item(torrent(candidate_hash, OTHER_CATEGORY))
        if case == "category_missing":
            client.get_categories = lambda: {}  # type: ignore[attr-defined]

        result = service.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == [logged]
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, "draupnirr")
        assert pair is not None and (pair.state, pair.reason) == ("error", stored)


class TestDueTrackers:
    """What a pass leaves alone, and what a hand search may not override."""

    def test_an_excluded_pair_is_not_searched_by_hand_either(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Only the excluded tracker is left out."""
        scene = _scene(tmp_path, store, {"draupnirr": [], "v3x": []})
        store.cross_seed_pairs.exclude_pair(_SOURCE_HASH, "draupnirr")

        scene.service.check(_SOURCE_HASH, by_hand=True)

        assert scene.trackers["draupnirr"].searches == 0
        assert scene.trackers["v3x"].searches == 1

    def test_a_title_excluded_under_another_release_is_not_searched(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The acquisition's ids name the title, whatever the torrent."""
        ref = MediaRef(tmdb_id=603)
        store.cross_seed_pairs.exclude_title(title_keys("9" * 40, "movie", ref))
        wanted_id = store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="movie",
                status="searching",
                enqueued_at=1,
                followed_id=follow_of(store, ref, "movie"),
            )
        )
        store.wanted.mark_grabbed(wanted_id, _SOURCE_HASH)
        scene = _scene(tmp_path, store, {"draupnirr": []})

        result = scene.service.check(_SOURCE_HASH, by_hand=True)

        assert result.skip_reason == "nothing_due"
        assert scene.trackers["draupnirr"].searches == 0

    def test_the_follow_s_ids_name_the_title_too(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A season's torrent is its show's: an id the follow alone holds excludes it."""
        store.cross_seed_pairs.exclude_title(title_keys("9" * 40, "show", MediaRef(imdb_id="tt0000042")))
        followed_id = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tvdb_id=7, imdb_id="tt0000042"), title="Show", added_at=1)
        )
        wanted_id = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=7),
                kind="season",
                season=1,
                status="searching",
                enqueued_at=1,
                followed_id=followed_id,
            )
        )
        store.wanted.mark_grabbed(wanted_id, _SOURCE_HASH)
        scene = _scene(tmp_path, store, {"draupnirr": []})

        scene.service.check(_SOURCE_HASH)

        assert scene.trackers["draupnirr"].searches == 0

    @pytest.mark.parametrize(("kind", "episode"), [("season", None), ("episode", 2)])
    def test_an_unfollowed_show_s_torrent_is_still_its_show_s(
        self, tmp_path: Path, store: ConcreteAcquireStore, kind: Any, episode: int | None
    ) -> None:
        """With no follow left, the wanted row's own ids name the show, never a film of the same number."""
        ref = MediaRef(tvdb_id=7)
        store.cross_seed_pairs.exclude_title(title_keys("9" * 40, "show", ref))
        wanted_id = store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind=kind,
                season=1,
                episode=episode,
                status="searching",
                enqueued_at=1,
                followed_id=follow_of(store, ref, kind),
            )
        )
        store.wanted.mark_grabbed(wanted_id, _SOURCE_HASH)
        scene = _scene(tmp_path, store, {"draupnirr": []})

        scene.service.check(_SOURCE_HASH)

        assert scene.trackers["draupnirr"].searches == 0

    def test_the_title_ids_port_is_what_the_pass_asks(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A caller holding more than ``acquire.db`` gives its own ids."""

        class _Known:
            """Ids ``acquire.db`` does not hold."""

            def keys_of(self, info_hash: str) -> tuple[str, ...]:
                """Name one film."""
                return title_keys(info_hash, "movie", MediaRef(tmdb_id=11))

        store.cross_seed_pairs.exclude_title(title_keys("9" * 40, "movie", MediaRef(tmdb_id=11)))
        scene = _scene(tmp_path, store, {"draupnirr": []}, title_ids=_Known())

        scene.service.check(_SOURCE_HASH)

        assert scene.trackers["draupnirr"].searches == 0

    def test_by_hand_ignores_the_window_and_nothing_else(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A recent search is asked again; an active pair, an excluded one and the origin are not."""
        scene = _scene(tmp_path, store, {"draupnirr": [], "v3x": [_torrent("v3x")], "digitalcore": []})
        scene.service.check(_SOURCE_HASH)
        store.cross_seed_pairs.exclude_pair(_SOURCE_HASH, "digitalcore")

        automatic = scene.service.check(_SOURCE_HASH)
        assert automatic.skip_reason == "all_excluded_recent"
        assert scene.service.due_trackers(_source_item(), by_hand=True) == ["draupnirr"]

        scene.service.check(_SOURCE_HASH, by_hand=True)

        assert {name: t.searches for name, t in scene.trackers.items()} == {
            _ORIGIN: 0,
            "draupnirr": 2,
            "v3x": 1,
            "digitalcore": 1,
        }


class TestEvents:
    """One ``CrossSeedSearched`` per pair searched, after its row."""

    def test_the_row_is_readable_when_the_event_arrives(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A subscriber reading the pair and the history finds both written."""
        data = _torrent("draupnirr")
        scene = _scene(tmp_path, store, {"draupnirr": [data], "v3x": []})
        seen: list[tuple[str, str | None, bool]] = []

        def _read(event: Event) -> None:
            """Read the store as a subscriber would."""
            assert isinstance(event, CrossSeedSearched)
            pair = store.cross_seed_pairs.get(event.info_hash, event.tracker)
            seen.append((event.tracker, None if pair is None else pair.state, scene.recent(event.tracker)))

        scene.service._event_bus.subscribe(CrossSeedSearched, _read)

        scene.service.check(_SOURCE_HASH)

        assert seen == [("draupnirr", "active", True), ("v3x", "noMatch", True)]
        injected = [e for e in scene.events if isinstance(e, CrossSeedInjected)]
        assert [(e.tracker, e.source_tracker, e.source_hash) for e in injected] == [
            ("draupnirr", "draupnirr", _SOURCE_HASH)
        ]
        assert [e.info_hash for e in scene.events if isinstance(e, CrossSeedSearched)] == [_SOURCE_HASH] * 2
