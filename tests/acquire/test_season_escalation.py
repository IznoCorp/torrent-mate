"""Row 713 — one rule for « may this episode escalate to its season », one count of searches.

Every test here fails on ``origin/develop`` (6089de748) and says which defect it pins:

* GP-1 — R2 (the raw-results conversion) and D1 (the starvation probe) are two rules; R2 asks nothing.
* GP-2 — the grab claim adds to ``attempts``, the counter the escalation reads as « concluded searches ».
* GP-5 — ``mark_grabbed`` writes over any row, and a refused intent still lets the torrent be added.
* GP-6 — a row held for a person's own choice is absorbed into an automatic season want.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.domain import CHOSEN_RELEASE_GONE, FollowedSeries, WantedItem
from personalscraper.acquire.events import GrabSucceeded, SeasonAbsorbedEpisodes, SeasonEscalatedAfterEpisodeFailures
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests.conftest import LoggedEvents

_NOW = 1_700_003_600
_ENQUEUED = 1_700_000_000
_TVDB = 99
_FID = 1
#: Far enough on for the cadence to take a row the grab pass stamped at ``_NOW``, near enough for the hot tier.
_LATER = 200_000


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _pack(title: str = "Show S03E01-E05 COMPLETE 1080p") -> TrackerResult:
    """A whole-season pack ``filter_to_season`` keeps."""
    return TrackerResult(
        provider="c411",
        tracker_id="t99",
        title=title,
        size=ByteSize(20_000_000_000),
        seeders=100,
        leechers=0,
        resolution="1080p",
        info_hash="seasonpack99",
        download_url="https://c411.test/torrent/99",
    )


def _follow(store: ConcreteAcquireStore, *, future_last: bool = False) -> None:
    """Follow the show and catalogue season 3 (five episodes); the last one airs in 2099 when asked."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=_TVDB), title="Test Show", added_at=1))
    rows = [(3, n, f"E{n:02d}", "2099-01-01" if future_last and n == 5 else "2023-01-29") for n in range(1, 6)]
    store.aired.replace_for_followed(_FID, rows, now=_ENQUEUED)


def _episode(episode: int = 5, *, status: str = "pending", attempts: int = 0) -> WantedItem:
    """A queued episode of season 3 that already burned *attempts* searches."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=_TVDB),
        kind="episode",
        status=status,  # type: ignore[arg-type]
        enqueued_at=_ENQUEUED,
        followed_id=_FID,
        season=3,
        episode=episode,
        attempts=attempts,
    )


def _service(
    store: ConcreteAcquireStore, orch: MagicMock, bus: MagicMock | None = None, config: MagicMock | None = None
) -> AcquisitionService:
    """A service over *store* with a mock orchestrator, event bus and config."""
    if config is None:
        config = MagicMock()
        config.acquire = AcquireConfig()
    return AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orch,  # type: ignore[arg-type]
        event_bus=bus if bus is not None else MagicMock(),
        config=config,
    )


def _search(
    store: ConcreteAcquireStore, verdicts: list[SearchVerdict], *, now: int = _NOW
) -> tuple[MagicMock, MagicMock]:
    """Run one search pass at *now* whose orchestrator answers *verdicts* in order.

    Returns:
        The orchestrator mock and the event bus mock.
    """
    orch = MagicMock(spec=GrabOrchestrator)
    orch.search.side_effect = verdicts
    bus = MagicMock()
    with patch("personalscraper.acquire.service.time.time", return_value=now):
        _service(store, orch, bus).run_search()
    return orch, bus


#: R2's shape: the episode query returned a release the episode filter dropped, and the raw results hold a pack.
_MISS_WITH_PACK_IN_RAW = SearchVerdict(
    disposition="not_found", outcome="no_matching_episode", found=0, raw_results=(_pack(),)
)
_MISS_EMPTY = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
_PACK_AVAILABLE = SearchVerdict(disposition="available", outcome="available", found=1, chosen=_pack())
_PACK_ABSENT = SearchVerdict(disposition="not_found", outcome="no_matching_season", found=0)


def _season_row(store: ConcreteAcquireStore) -> WantedItem | None:
    """The season-3 wanted row of the follow, if one exists."""
    return store.wanted.find(followed_id=_FID, kind="season", season=3, episode=None)


class TestOneEscalationRule:
    """GP-1 — R2 asks what D1 asks: a second concluded miss, a season fully aired."""

    def test_control_second_miss_on_aired_season_converts_from_raw_results(self, store: ConcreteAcquireStore) -> None:
        """Green before and after: the conversion R2 has always made, once its checks pass."""
        _follow(store)
        store.wanted.add(_episode(attempts=1))

        _search(store, [_MISS_WITH_PACK_IN_RAW])

        assert _season_row(store) is not None

    def test_r2_does_not_convert_a_season_still_airing(self, store: ConcreteAcquireStore) -> None:
        """A pack seen while the season airs is a pack in progress: no season want, the episode stays queued."""
        _follow(store, future_last=True)
        ep_id = store.wanted.add(_episode(attempts=1))

        _search(store, [_MISS_WITH_PACK_IN_RAW])

        assert _season_row(store) is None
        assert store.wanted.get(ep_id).status == "pending"

    def test_r2_does_not_convert_on_the_first_concluded_miss(self, store: ConcreteAcquireStore) -> None:
        """One miss can be an unlucky tracker moment: D1 waits for a second, so does R2."""
        _follow(store)
        ep_id = store.wanted.add(_episode(attempts=0))

        _search(store, [_MISS_WITH_PACK_IN_RAW])

        assert _season_row(store) is None
        assert store.wanted.get(ep_id).status == "pending"

    def test_the_raw_proof_converts_without_a_probe_or_an_escalation_event(self, store: ConcreteAcquireStore) -> None:
        """R2's proof is the pack already in hand: no season query, and the D1 event stays D1's."""
        _follow(store)
        wid = store.wanted.add(_episode(attempts=1))

        orch, bus = _search(store, [_MISS_WITH_PACK_IN_RAW])

        assert orch.search.call_count == 1, "the raw results prove the pack: no season probe"
        row = store.wanted.get(wid)
        assert (row.status, row.last_search_outcome, row.last_search_found) == ("absorbed", "no_matching_episode", 0), (
            "the absorbed episode still says why its own search concluded"
        )
        assert not [c for c in bus.emit.call_args_list if isinstance(c[0][0], SeasonEscalatedAfterEpisodeFailures)]

    def test_the_probe_proof_converts_and_says_why(self, store: ConcreteAcquireStore) -> None:
        """No pack in the raw results: the season probe is the proof, and the escalation is announced."""
        _follow(store)
        wid = store.wanted.add(_episode(attempts=1))

        orch, bus = _search(store, [_MISS_EMPTY, _PACK_AVAILABLE])

        assert orch.search.call_count == 2
        assert _season_row(store) is not None
        row = store.wanted.get(wid)
        assert (row.status, row.last_search_outcome, row.last_search_found) == ("absorbed", "no_candidates", 0)
        [event] = [c[0][0] for c in bus.emit.call_args_list if isinstance(c[0][0], SeasonEscalatedAfterEpisodeFailures)]
        assert (event.trigger_outcome, event.season, event.starved_episode_ids) == ("no_candidates", 3, (wid,))

    def test_a_season_is_probed_once_per_pass_when_no_pack_answers(self, store: ConcreteAcquireStore) -> None:
        """Two starved siblings, a probe that finds nothing: the second does not probe again (the pass's memo)."""
        _follow(store)
        store.wanted.add(_episode(episode=4, attempts=1))
        store.wanted.add(_episode(episode=5, attempts=1))

        orch, _bus = _search(store, [_MISS_EMPTY, _PACK_ABSENT, _MISS_EMPTY])

        assert orch.search.call_count == 3, "episode, season probe, episode: the second episode asks no probe"
        assert _season_row(store) is None

    def test_a_raw_pack_that_is_not_one_falls_to_the_probe_which_finds_none(self, store: ConcreteAcquireStore) -> None:
        """Raw results with no covering pack prove nothing: the probe is asked, finds nothing, the episode stays."""
        _follow(store)
        wid = store.wanted.add(_episode(attempts=1))
        no_pack = SearchVerdict(
            disposition="not_found",
            outcome="no_matching_episode",
            found=0,
            raw_results=(_pack("Test Show S03E02 1080p"),),
        )

        orch, _bus = _search(store, [no_pack, _PACK_ABSENT])

        assert orch.search.call_count == 2, "the season probe is the next proof"
        assert _season_row(store) is None
        assert store.wanted.get(wid).status == "pending"

    def test_a_search_that_concluded_something_else_than_a_miss_does_not_escalate(
        self, store: ConcreteAcquireStore
    ) -> None:
        """A search that did not conclude (every release without a seeder that day) is not starvation."""
        _follow(store)
        wid = store.wanted.add(_episode(attempts=1))

        orch, _bus = _search(store, [SearchVerdict(disposition="retryable", outcome="no_seeders", found=None)])

        assert orch.search.call_count == 1
        assert _season_row(store) is None
        assert store.wanted.get(wid).status == "pending"

    def test_an_episode_whose_every_release_was_refused_escalates(self, store: ConcreteAcquireStore) -> None:
        """English copies of the episode alone: they hid the French pack, whose season was never asked."""
        _follow(store)
        wid = store.wanted.add(_episode(attempts=1))
        refused = SearchVerdict(disposition="not_found", outcome="all_filtered", found=0)

        _search(store, [refused, _PACK_AVAILABLE])

        assert _season_row(store) is not None
        assert store.wanted.get(wid).status == "absorbed"

    def test_a_season_row_never_escalates_to_itself(self, store: ConcreteAcquireStore) -> None:
        """Only an episode escalates: a season row that misses twice is left to its own cutoff fallback."""
        _follow(store)
        season_id = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=_TVDB),
                kind="season",
                status="pending",
                enqueued_at=_ENQUEUED,
                followed_id=_FID,
                season=3,
                attempts=1,
            )
        )

        orch, _bus = _search(store, [_MISS_EMPTY])

        assert orch.search.call_count == 1, "no probe for a season row"
        assert store.wanted.get(season_id).status == "pending"

    def test_a_film_never_escalates(self, store: ConcreteAcquireStore) -> None:
        """A row with no season has none to escalate to."""
        store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=_TVDB), title="Test Show", added_at=1))
        film_id = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=_TVDB),
                kind="movie",
                status="pending",
                enqueued_at=_ENQUEUED,
                followed_id=_FID,
                attempts=1,
            )
        )

        orch, _bus = _search(store, [_MISS_EMPTY])

        assert orch.search.call_count == 1
        assert store.wanted.get(film_id).status == "pending"


class TestOneSearchCount:
    """GP-2 — ``attempts`` counts searches; a grab claim is no search."""

    def test_claim_for_grab_leaves_attempts_alone(self, store: ConcreteAcquireStore) -> None:
        """The grab claim moves the status and the clock, never the counter."""
        _follow(store)
        wid = store.wanted.add(_episode(status="available", attempts=1))

        assert store.wanted.claim_for_grab(wid, _NOW) is True

        assert store.wanted.get(wid).attempts == 1

    def test_a_failed_grab_adds_no_search_to_the_count(self, store: ConcreteAcquireStore) -> None:
        """One search that concluded (1), a grab that fails, one search: two searches, not three."""
        _follow(store)
        wid = store.wanted.add(_episode(status="available", attempts=1))
        grab_orch = MagicMock(spec=GrabOrchestrator)
        grab_orch.grab.return_value = GrabOutcome(disposition="retryable", reason="fetch_failed")
        with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
            _service(store, grab_orch).run()
        store.wanted.set_status(wid, "pending")  # the release vanished: the row is queued again

        _search(store, [_MISS_EMPTY, _PACK_ABSENT], now=_NOW + _LATER)

        assert store.wanted.get(wid).attempts == 2


class TestGrabWritesOnlyOverItsClaim:
    """GP-5 — ``mark_grabbed`` is a compare-and-set, and a refused intent stops the add."""

    @pytest.mark.parametrize("status", ["absorbed", "done", "abandoned", "fallback_episodes", "grabbed"])
    def test_mark_grabbed_leaves_a_settled_row_as_it_is(self, store: ConcreteAcquireStore, status: str) -> None:
        """A row another writer settled (pack, close, abandon, fallback) takes no late confirmation, and says so."""
        _follow(store)
        wid = store.wanted.add(_episode(status=status))
        before = store.wanted.get(wid)

        assert store.wanted.mark_grabbed(wid, "abc") is False

        row = store.wanted.get(wid)
        assert (row.status, row.grabbed_hash) == (before.status, before.grabbed_hash)
        assert row.grabbed_hash != "abc"

    def test_mark_grabbed_reports_a_deleted_row(self, store: ConcreteAcquireStore) -> None:
        """No row, no write: the caller learns it from the return value."""
        assert store.wanted.mark_grabbed(424242, "abc") is False

    def test_a_row_absorbed_after_the_claim_is_not_added(self, store: ConcreteAcquireStore) -> None:
        """The season want absorbs the claimed episode before its intent: the intent is refused, no torrent is added."""
        _follow(store)
        wid = store.wanted.add(_episode(status="available", attempts=1))
        added: list[str] = []

        def _grab(
            item: WantedItem,
            profile: object,
            *,
            on_intent: Callable[[str, str], None] | None = None,
            exclude_hashes: object = frozenset(),
        ) -> GrabOutcome:
            season_id = store.wanted.add(  # a season want minted after the claim absorbs the claimed row
                WantedItem(
                    media_ref=MediaRef(tvdb_id=_TVDB),
                    kind="season",
                    status="pending",
                    enqueued_at=_ENQUEUED,
                    followed_id=_FID,
                    season=3,
                )
            )
            assert store.wanted.absorb_episodes(season_id, (wid,)) == (wid,)
            assert on_intent is not None
            on_intent("abc", "c411")
            added.append("abc")  # the client's add(): reached only when the hook returned
            return GrabOutcome(disposition="success", info_hash="abc", found=1)

        orch = MagicMock(spec=GrabOrchestrator)
        orch.grab.side_effect = _grab
        with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
            summary = _service(store, orch).run()

        assert added == [], "the torrent was added for a row the season pack already owns"
        row = store.wanted.get(wid)
        reason = store._conn.execute("SELECT last_grab_reason FROM wanted WHERE id = ?", (wid,)).fetchone()[0]
        assert (row.status, row.grabbed_hash, reason) == ("absorbed", None, None), "the row is left as found"
        assert summary.skipped == 1, "a lost claim is a skipped item, not a retry nor a failure"
        assert (summary.grabbed, summary.retried) == (0, 0)

    def test_a_confirmation_that_loses_still_records_the_torrent_it_added(self, store: ConcreteAcquireStore) -> None:
        """No intent was reserved (a release with no hash), so the add ran: the torrent owes its seeding.

        The row is another writer's and stays so; the provenance, the seed obligation and the event are the
        TORRENT's, written whoever owns the row. Never a torrent in the client with no obligation.
        """
        _follow(store)
        wid = store.wanted.add(_episode(status="available", attempts=1))

        def _grab(
            item: WantedItem,
            profile: object,
            *,
            on_intent: Callable[[str, str], None] | None = None,
            exclude_hashes: object = frozenset(),
        ) -> GrabOutcome:
            season_id = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=_TVDB),
                    kind="season",
                    status="pending",
                    enqueued_at=_ENQUEUED,
                    followed_id=_FID,
                    season=3,
                )
            )
            assert store.wanted.absorb_episodes(season_id, (wid,)) == (wid,)  # no hash reserved: nothing refuses it
            return GrabOutcome(
                disposition="success", info_hash="abc", chosen=_pack(), category="tv", tags=("c411",), found=1
            )

        orch = MagicMock(spec=GrabOrchestrator)
        orch.grab.side_effect = _grab
        bus = MagicMock()
        config = MagicMock()
        config.acquire = AcquireConfig()
        config.tracker.providers = {
            "c411": SimpleNamespace(economy=TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=259200))
        }
        with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
            summary = _service(store, orch, bus, config).run()

        row = store.wanted.get(wid)
        assert (row.status, row.grabbed_hash) == ("absorbed", None), "the other writer's status stands"
        assert row.last_search_outcome == "grabbed", (
            "the search verdict is true even if the status is not ours to write"
        )
        assert summary.skipped == 1
        assert store.provenance.by_hash("abc") is not None, "the filing follows the torrent by its hash"
        assert store.seed.find_active_by_hash("abc") is not None, "a torrent in the client always owes its seeding"
        emitted = [c[0][0] for c in bus.emit.call_args_list if isinstance(c[0][0], GrabSucceeded)]
        assert [e.info_hash for e in emitted] == ["abc"], "the journey and the queue refresh from it"


class TestHeldRowsAreTheirPersons:
    """GP-6 — a row held for a person's own choice is never absorbed by the engine's season want."""

    def _held_sibling(self, store: ConcreteAcquireStore, *, episode: int, status: str) -> int:
        """A sibling episode whose person-named release is gone: held."""
        wid = store.wanted.add(_episode(episode, status=status, attempts=1))
        store.wanted.record_grab_failure(wid, CHOSEN_RELEASE_GONE, _NOW)
        return wid

    @pytest.mark.parametrize("status", ["pending", "available"])
    def test_the_conversion_leaves_a_held_sibling_alone(self, store: ConcreteAcquireStore, status: str) -> None:
        """The starved episode converts and its live siblings go with it, but not the held one."""
        _follow(store)
        held = self._held_sibling(store, episode=2, status=status)
        store.wanted.add(_episode(5, attempts=1))

        # A held row still waiting on a search is walked first (id order): its own miss is the first verdict.
        _orch, bus = _search(store, [_MISS_WITH_PACK_IN_RAW, _MISS_WITH_PACK_IN_RAW])

        assert _season_row(store) is not None, "the starved episode's conversion still happens"
        assert store.wanted.get(held).status == status, "the held sibling is still its person's to choose"
        named = [
            i
            for c in bus.emit.call_args_list
            if isinstance(c[0][0], SeasonAbsorbedEpisodes)
            for i in c[0][0].absorbed_ids
        ]
        assert named and held not in named, "the event names what the store absorbed, not the held row left live"

    def test_absorb_episodes_skips_a_held_row(self, store: ConcreteAcquireStore) -> None:
        """The store's absorption, shared by detect, the conversion and the passes' door, never takes a held row."""
        _follow(store)
        held = self._held_sibling(store, episode=2, status="available")
        season_id = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=_TVDB),
                kind="season",
                status="pending",
                enqueued_at=_ENQUEUED,
                followed_id=_FID,
                season=3,
            )
        )

        assert store.wanted.absorb_episodes(season_id, (held,)) == ()

        assert store.wanted.get(held).status == "available"

    def test_a_held_episode_does_not_start_an_escalation(self, store: ConcreteAcquireStore) -> None:
        """The held row's own miss mints no season want: the person's choice is not the engine's to replace."""
        _follow(store)
        held = self._held_sibling(store, episode=5, status="pending")

        _search(store, [_MISS_WITH_PACK_IN_RAW])

        assert _season_row(store) is None
        assert store.wanted.get(held).status == "pending"

    def test_a_persons_season_ask_takes_a_held_row(self, store: ConcreteAcquireStore) -> None:
        """``by_person`` is the manual ask alone: it absorbs a held row as the engine's doors never do."""
        _follow(store)
        held = self._held_sibling(store, episode=2, status="available")
        season_id = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=_TVDB),
                kind="season",
                status="pending",
                enqueued_at=_ENQUEUED,
                followed_id=_FID,
                season=3,
                trigger="manual",
            )
        )

        assert store.wanted.absorb_episodes(season_id, (held,), by_person=True) == (held,)

        assert store.wanted.get(held).status == "absorbed"

    def test_the_passes_door_leaves_a_held_covered_row_and_does_not_call_it_missed(
        self, store: ConcreteAcquireStore, logged_events: LoggedEvents
    ) -> None:
        """SR3 on a held row under an open season: nothing absorbed, no event, no ``absorb_missed`` each pass."""
        _follow(store)
        held = self._held_sibling(store, episode=2, status="pending")
        store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=_TVDB),
                kind="season",
                status="pending",
                enqueued_at=_ENQUEUED,
                followed_id=_FID,
                season=3,
            )
        )
        bus = MagicMock()
        item = store.wanted.get(held)

        with logged_events() as events:
            absorbed = SeasonRecovery(store).absorb_if_covered(item, event_bus=bus, door="search")

        assert absorbed is False
        assert store.wanted.get(held).status == "pending"
        assert not [c for c in bus.emit.call_args_list if isinstance(c[0][0], SeasonAbsorbedEpisodes)]
        names = [e["event"] for e in events]
        assert "acquire.season.absorb_missed" not in names, "a held row is not missed, it is held"
        assert "acquire.season.held_left_live" in names
