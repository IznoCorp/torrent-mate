"""Unit tests for the card's facts over the engine's stores (K4b P20): ``AcquireFacts`` and ``SharedTorrentClient``."""

from __future__ import annotations

import logging
import math
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import MagicMock

import pytest

import personalscraper.app.tunnels.facts as facts_module
from personalscraper.acquire.cadence import Cadence, CadenceTier
from personalscraper.acquire.desired import cadence_from_config
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_GONE,
    FollowedSeries,
    FollowRequester,
    SeasonReason,
    WantedItem,
)
from personalscraper.acquire.download_readings import DownloadReading, DownloadStanding
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost
from personalscraper.acquire.season import SeasonRecovery
from personalscraper.acquire.store import ConcreteAcquireStore, _FollowSubStore, build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.search_schedule import ScheduledPasses
from personalscraper.app.library.one_title import TitleBook
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, Lane, RunKind, RunRequest, RunTrigger
from personalscraper.app.tunnels.facts import (
    AcquireFacts,
    AcquireTrackers,
    NeverTaken,
    ProvenanceGrabDates,
    SharedTorrentClient,
    WatchedDownloads,
    held_searches_under_way,
    queued_follow_passes,
    searches_under_way,
    takes_under_way,
)
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.app.tunnels.read_model import (
    CardRequester,
    Download,
    RequesterVia,
    StageWait,
    TrackerDown,
    WholeSeason,
)
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.acquire import CadenceConfig
from personalscraper.conf.models.api_config import TorrentScope
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobId, JobScheduleConfig, SchedulesConfig
from personalscraper.core import ApiError
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_PURE
from tests.fixtures.acquire_rows import cadence_json, file_journey, place_journey, remove_follow_row

_HASH = "d" * 40
_OWNER = AccountId("account-owner")


#: Hot until 100 s of age (every 10 s), then cold (every 500 s).
_CADENCE = Cadence(tiers=(CadenceTier(100, 10), CadenceTier(1000, 500)), cutoff_s=1000)


def _facts(config: Config, **extra: Any) -> AcquireFacts:
    """The facts over the test's ``acquire.db``.

    Args:
        config: The config.
        **extra: Further arguments of the facts (the cadence, the clock).

    Returns:
        The facts, accounts named ``name of <id>``.
    """
    return AcquireFacts(
        open_store=lambda: build_acquire_store(config.acquire),
        name_of=lambda account: (f"name of {account}", False),
        owner=lambda: _OWNER,
        **extra,
    )


@contextmanager
def _store(config: Config) -> Iterator[ConcreteAcquireStore]:
    """Open the test's ``acquire.db``.

    Args:
        config: The config.

    Yields:
        The store, closed after.
    """
    store = build_acquire_store(config.acquire)
    try:
        yield store
    finally:
        store.close()


def _show(store: ConcreteAcquireStore) -> int:
    """Follow a show.

    Args:
        store: The store.

    Returns:
        Its ``followed_series`` id.
    """
    return store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Breaking Bad", added_at=10))


@dataclass
class _Ownership:
    """The library's ownership reader, held in memory: the episodes of the show and the films it holds."""

    held: set[tuple[int, int]]
    films: frozenset[int] = frozenset()
    broken: bool = False
    closed: bool = False

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Whether the library holds an episode, or a film by its TMDB id.

        Args:
            media_ref: The work's provider ids.
            kind: ``"movie"`` or ``"episode"``.
            season: The episode's season.
            episode: The episode's number.

        Returns:
            True when held.

        Raises:
            OSError: When the reader is broken.
        """
        if self.broken:
            raise OSError("library unreadable")
        if kind == "movie":
            return media_ref.tmdb_id in self.films
        return kind == "episode" and (season, episode) in self.held

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """The episodes the library holds.

        Args:
            media_ref: The show's provider ids.

        Returns:
            Them.
        """
        return set(self.held)

    def close(self) -> None:
        """Release the reader."""
        self.closed = True


class TestNextSearch:
    """``AcquireFacts``: the date a waiting row's own cadence tier searches it again (row 585, I-08)."""

    @staticmethod
    def _waiting(store: ConcreteAcquireStore, *, cadence_json: str | None = None, **fields: Any) -> int:
        """Add a followed show and one wanted season of it, enqueued at 20.

        Args:
            store: The store.
            cadence_json: The follow's own cadence, if it has one.
            **fields: What differs on the wanted row.

        Returns:
            The wanted row's id.
        """
        followed = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tvdb_id=81189), title="Silo", added_at=10, cadence_json=cadence_json)
        )
        values: dict[str, Any] = {
            "media_ref": MediaRef(tvdb_id=81189),
            "kind": "season",
            "status": "pending",
            "enqueued_at": 20,
            "last_search_at": 150,
            "followed_id": followed,
            "season": 1,
        }
        return store.wanted.add(WantedItem(**{**values, **fields}))

    def test_a_searched_row_is_due_one_interval_of_its_tier_after_its_last_search(self, test_config: Config) -> None:
        """Aged 180 s at the clock's 200: the cold tier, 500 s after the search at 150."""
        with _store(test_config) as store:
            wanted = self._waiting(store)

        acquisition = _facts(test_config, cadence=_CADENCE, clock=lambda: 200).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.next_search_at == 650

    def test_a_row_an_outage_left_unsearched_is_due_one_hot_interval_later(self, test_config: Config) -> None:
        """A search the trackers did not answer is retried 10 s later (the hot tier), not 500 s later."""
        with _store(test_config) as store:
            wanted = self._waiting(store, last_search_outcome="search_api_error")

        acquisition = _facts(test_config, cadence=_CADENCE, clock=lambda: 200).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.next_search_at == 160

    def test_a_row_whose_outage_retries_are_spent_is_due_at_its_tier(self, test_config: Config) -> None:
        """Four searches in a row met an outage: the row is named at its cold tier again, 500 s later."""
        with _store(test_config) as store:
            wanted = self._waiting(store, last_search_outcome="search_api_error", outage_streak=4)

        acquisition = _facts(test_config, cadence=_CADENCE, clock=lambda: 200).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.next_search_at == 650

    def test_the_follows_own_cadence_outranks_the_global_policy(self, test_config: Config) -> None:
        """A follow holding its own tiers is searched by them."""
        own = Cadence(tiers=(CadenceTier(1000, 60),), cutoff_s=1000)
        with _store(test_config) as store:
            wanted = self._waiting(store, cadence_json=cadence_json(own))

        acquisition = _facts(test_config, cadence=_CADENCE, clock=lambda: 200).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.next_search_at == 210

    def test_the_date_said_is_the_pass_that_finds_the_row_due(self, test_config: Config) -> None:
        """Due at 650, searched by the pass at 1000: the card promises the pass, never the due time alone."""
        with _store(test_config) as store:
            wanted = self._waiting(store)
        asked: list[float] = []

        def pass_at(due: float) -> int:
            asked.append(due)
            return 1000

        acquisition = _facts(test_config, cadence=_CADENCE, search_fire=pass_at, clock=lambda: 200).acquisition(wanted)

        assert acquisition is not None
        assert (asked, acquisition.next_search_at) == ([650], 1000)

    @pytest.mark.parametrize(
        ("created", "searched", "promised"),
        [
            # Leaves the 72 h tier at 19:00, before the night's pass: a day after its last search, not two hours.
            (datetime(2026, 12, 23, 19, 0), datetime(2026, 12, 26, 15, 10, 20), datetime(2026, 12, 27, 15, 10)),
            # Leaves the 14-day tier at 20:00, before the night's pass: a week after its last search, not a day.
            (datetime(2026, 12, 12, 20, 0), datetime(2026, 12, 26, 15, 10, 20), datetime(2027, 1, 2, 15, 10)),
            # Leaves no tier before the night's pass, which takes it.
            (datetime(2026, 12, 25, 19, 0), datetime(2026, 12, 26, 15, 10, 20), datetime(2026, 12, 27, 3, 10)),
            # Searched in the seconds a pass takes to start: the same pass takes it the next day.
            (datetime(2026, 12, 20, 19, 0), datetime(2026, 12, 26, 15, 10, 3), datetime(2026, 12, 27, 15, 10)),
        ],
    )
    def test_the_pass_said_is_judged_at_the_age_the_row_will_have(
        self, test_config: Config, created: datetime, searched: datetime, promised: datetime
    ) -> None:
        """The pass gates a row at the age it has when it runs: a row changing tier before is not announced early."""
        now = datetime(2026, 12, 26, 18, 0).timestamp()
        schedules = SchedulesConfig(
            enabled=True, jobs={JobId.SEARCH: JobScheduleConfig(enabled=True, cron="10 3,15 * * *")}
        )
        fires = ScheduledPasses(lambda: schedules, environment=lambda: Environment.PROD, clock=lambda: now)
        with _store(test_config) as store:
            wanted = self._waiting(
                store, enqueued_at=int(created.timestamp()), last_search_at=int(searched.timestamp())
            )

        acquisition = _facts(
            test_config,
            cadence=cadence_from_config(CadenceConfig()),
            search_fire=fires.first_from,
            clock=lambda: now,
        ).acquisition(wanted)

        assert acquisition is not None and acquisition.next_search_at is not None
        assert datetime.fromtimestamp(acquisition.next_search_at) == promised

    def test_a_film_just_out_is_announced_for_the_day_after_its_last_search(self, test_config: Config) -> None:
        """Asked in December, out in April, searched on a morning of May: the next morning, never the next week."""
        ref = MediaRef(tmdb_id=1306322)
        searched = datetime(2027, 5, 3, 3, 10, 20)
        with _store(test_config) as store:
            followed = store.follow.add(FollowedSeries(media_ref=ref, title="Spaceballs", added_at=10, kind="movie"))
            store.follow.set_release(followed, release_date="2027-04-22", unreleased=False, read_at=11)
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=ref,
                    kind="movie",
                    status="pending",
                    enqueued_at=int(datetime(2026, 12, 12).timestamp()),
                    last_search_at=int(searched.timestamp()),
                    followed_id=followed,
                )
            )

        acquisition = _facts(
            test_config,
            cadence=cadence_from_config(CadenceConfig()),
            clock=lambda: searched.timestamp() + 60,
            today=lambda: searched.date(),
        ).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.next_search_at == int(searched.timestamp()) + 23 * 3_600

    def test_a_paused_follows_row_names_no_date(self, test_config: Config) -> None:
        """No pass takes a paused follow: its card promises no search."""
        with _store(test_config) as store:
            wanted = self._waiting(store)
            store._ensure_open().execute("UPDATE followed_series SET active = 0")  # noqa: SLF001 — the pause alone

        acquisition = _facts(test_config, cadence=_CADENCE, clock=lambda: 200).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.next_search_at is None

    def test_a_row_never_searched_or_not_pending_names_no_date(self, test_config: Config) -> None:
        """The next pass takes a row never searched; a grabbed one waits on no search."""
        with _store(test_config) as store:
            fresh = self._waiting(store, last_search_at=None)
            grabbed = self._waiting(store, status="grabbed")

        facts = _facts(test_config, cadence=_CADENCE, clock=lambda: 200)

        assert [facts.acquisition(wanted).next_search_at for wanted in (fresh, grabbed)] == [None, None]  # type: ignore[union-attr]


class TestSearchQueued:
    """``AcquireFacts``: a row whose ask waits in the supervisor's queue says so ([551])."""

    def test_a_pending_row_whose_follow_a_queued_pass_names_is_queued(self, test_config: Config) -> None:
        """The season asked while the machine works: its prime is queued, the row says so; another follow's does not."""
        with _store(test_config) as store:
            asked = TestNextSearch._waiting(store, last_search_at=None)
            item = store.wanted.get(asked)
            assert item is not None
            other = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=75978), title="Dark", added_at=10))
            beside = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=75978),
                    kind="season",
                    status="pending",
                    enqueued_at=20,
                    followed_id=other,
                    season=1,
                )
            )

        facts = _facts(test_config, queued_follows=lambda: {item.followed_id})

        assert [facts.acquisition(wanted).search_queued for wanted in (asked, beside)] == [True, False]  # type: ignore[union-attr]
        assert {one.wanted_id: one.search_queued for one in facts.open_acquisitions()} == {asked: True, beside: False}

    def test_a_row_past_its_search_or_with_no_queue_wired_is_not_queued(self, test_config: Config) -> None:
        """A grabbed row waits on no search; without the queue wired no row is said queued."""
        with _store(test_config) as store:
            grabbed = TestNextSearch._waiting(store, status="grabbed", grabbed_hash=_HASH)
            item = store.wanted.get(grabbed)
            assert item is not None
            pending = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=81189),
                    kind="season",
                    status="pending",
                    enqueued_at=20,
                    followed_id=item.followed_id,
                    season=2,
                )
            )

        queued = _facts(test_config, queued_follows=lambda: {item.followed_id})

        assert queued.acquisition(grabbed).search_queued is False  # type: ignore[union-attr]
        assert _facts(test_config).acquisition(pending).search_queued is False  # type: ignore[union-attr]

    def test_the_queued_follows_are_those_a_waiting_prime_search_or_grab_names(self) -> None:
        """A whole pass names no follow, a detect searches nothing, and a run of another kind is not a pass."""
        asked_lanes: list[Lane] = []

        def ask(kind: RunKind, options: object) -> RunRequest:
            return RunRequest.ask(kind, RunTrigger.WEB, options, _OWNER, 100.0)  # type: ignore[arg-type]

        waiting = (
            ask(RunKind.ACQUISITION, AcquisitionJob(JobKind.PRIME, followed_id=7)),
            ask(RunKind.ACQUISITION, AcquisitionJob(JobKind.GRAB, followed_id=8)),
            ask(RunKind.ACQUISITION, AcquisitionJob(JobKind.SEARCH)),
            ask(RunKind.ACQUISITION, AcquisitionJob(JobKind.DETECT, followed_id=9)),
            ask(RunKind.ACQUISITION, AcquisitionJob(JobKind.PRIME, followed_id=10, wanted_ids=(4,))),
        )

        def queued(lane: Lane) -> tuple[RunRequest, ...]:
            asked_lanes.append(lane)
            return waiting

        assert queued_follow_passes(SimpleNamespace(queued=queued)) == frozenset({7, 8})  # type: ignore[arg-type]
        assert asked_lanes == [Lane.ACQUISITION]

    def test_a_pass_held_to_rows_speaks_for_no_other_row_of_its_follow(self) -> None:
        """A profile changed: only the rows with no verdict left are being searched."""
        held = RunRequest.ask(
            RunKind.ACQUISITION,
            RunTrigger.WEB,
            AcquisitionJob(JobKind.PRIME, followed_id=7, wanted_ids=(4,)),
            _OWNER,
            100.0,
        )
        waiting = SimpleNamespace(running=lambda _lane: (), queued=lambda _lane: (held,))
        running = SimpleNamespace(running=lambda _lane: (replace(held, admitted_at=120.4),), queued=lambda _lane: ())

        # Waiting, it speaks of its rows alone; running, also of a row of the follow no search has on record.
        assert (searches_under_way(waiting), held_searches_under_way(waiting)) == ({}, {4: math.inf})  # type: ignore[arg-type]
        assert (searches_under_way(running), held_searches_under_way(running)) == ({7: 0.0}, {4: 120.0})  # type: ignore[arg-type]

    def test_a_search_under_way_is_said_of_the_rows_its_pass_has_not_reached(self, test_config: Config) -> None:
        """« En cours » said « Rien en cours » while 21 episodes were searched (the play of 2026-12-27)."""
        with _store(test_config) as store:
            asked = TestNextSearch._waiting(store, last_search_at=1_000)
            item = store.wanted.get(asked)
            assert item is not None

        def under_way(since: float) -> bool:
            facts = _facts(test_config, searches=lambda: {item.followed_id: since})
            return facts.acquisition(asked).search_under_way  # type: ignore[union-attr]

        assert [under_way(since) for since in (math.inf, 2_000, 1_000)] == [True, True, False]
        assert _facts(test_config, searches=dict).acquisition(asked).search_under_way is False  # type: ignore[union-attr]

    def test_the_searches_under_way_are_those_asked_of_a_follow_and_not_ended(self) -> None:
        """A prime or a search of one follow: since its start once it runs, all its rows while it waits."""

        def ask(kind: JobKind, followed_id: int | None, admitted_at: float | None = None) -> RunRequest:
            job = AcquisitionJob(kind, followed_id=followed_id)
            request = RunRequest.ask(RunKind.ACQUISITION, RunTrigger.WEB, job, _OWNER, 100.0)
            request.admitted_at = admitted_at
            return request

        runs = SimpleNamespace(
            running=lambda lane: [ask(JobKind.SEARCH, 7, 120.4)],
            queued=lambda lane: (ask(JobKind.PRIME, 8), ask(JobKind.GRAB, 9), ask(JobKind.SEARCH, None)),
        )

        assert searches_under_way(runs) == {7: 120.0, 8: math.inf}  # type: ignore[arg-type]
        # The search a person asked of one follow takes what it finds; the schedule's, of every follow, does not.
        assert takes_under_way(runs) == {(7, None), (8, None), (9, None)}  # type: ignore[arg-type]

    def test_an_unreadable_queue_says_nothing_and_keeps_the_rows(self, test_config: Config) -> None:
        """A queue that cannot be read is no reason to lose the cards: no row is said queued."""
        with _store(test_config) as store:
            asked = TestNextSearch._waiting(store, last_search_at=None)

        def broken() -> set[int]:
            raise OSError("app.db unreadable")

        assert [one.search_queued for one in _facts(test_config, queued_follows=broken).open_acquisitions()] == [False]
        assert asked


class TestAcquisition:
    """``AcquireFacts.acquisition``: one wanted row as the card reads it."""

    def test_an_episode_of_a_followed_show_carries_its_follow_and_its_requesters(self, test_config: Config) -> None:
        """Titled by its follow, keyed as K3 keys it, its requesters named, its grab's time and release read back."""
        with _store(test_config) as store:
            followed = _show(store)
            store.requesters.upsert(
                FollowRequester(
                    followed_id=followed, account_id="account-a", via="request", floor=None, paused=False, since=11
                )
            )
            store.requesters.upsert(
                FollowRequester(
                    followed_id=followed, account_id="account-b", via="follow", floor=None, paused=False, since=12
                )
            )
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=81189),
                    kind="episode",
                    status="pending",
                    enqueued_at=20,
                    followed_id=followed,
                    season=1,
                    episode=2,
                    trigger="manual",
                )
            )
            store.wanted.mark_grabbed(wanted, _HASH)
            store.provenance.upsert_grab(
                _HASH,
                followed_id=followed,
                media_ref=MediaRef(tvdb_id=81189),
                kind="episode",
                grabbed_at=30,
                release_name="Breaking.Bad.S01E02.1080p",
            )

        acquisition = _facts(test_config).acquisition(wanted)

        assert acquisition is not None
        assert (acquisition.wanted_id, acquisition.title, acquisition.kind, acquisition.media_key) == (
            wanted,
            "Breaking Bad",
            TunnelKind.EPISODE,
            "tvdb:81189",
        )
        assert (acquisition.season, acquisition.episode, acquisition.status, acquisition.trigger) == (
            1,
            2,
            "grabbed",
            "manual",
        )
        assert (acquisition.grabbed_at, acquisition.release_name) == (30, "Breaking.Bad.S01E02.1080p")
        assert acquisition.requesters == (
            CardRequester(AccountId("account-a"), "name of account-a", RequesterVia.REQUEST),
            CardRequester(AccountId("account-b"), "name of account-b", RequesterVia.FOLLOW),
        )

    @pytest.mark.parametrize(("original", "said"), [(None, "tvdb:81189"), ("Harbour Lights", "Harbour Lights")])
    def test_a_follow_holding_no_title_is_titled_by_its_original_one_or_its_key(
        self, test_config: Config, original: str | None, said: str
    ) -> None:
        """Migration 038 leaves the follow it recreates untitled: its card is named as everywhere else."""
        with _store(test_config) as store:
            followed = store.follow.add(
                FollowedSeries(
                    media_ref=MediaRef(tvdb_id=81189), title="", original_title=original, added_at=10, active=False
                )
            )
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=81189),
                    kind="episode",
                    status="done",
                    enqueued_at=20,
                    followed_id=followed,
                    season=1,
                    episode=2,
                )
            )

        acquisition = _facts(test_config).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.title == said

    def test_a_follow_nobody_asked_for_is_the_owner_s(self, test_config: Config) -> None:
        """No requester through the model: the owner, asking as the follow's scope does (ruling 9)."""
        with _store(test_config) as store:
            followed = _show(store)
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=81189),
                    kind="season",
                    status="pending",
                    enqueued_at=20,
                    followed_id=followed,
                    season=1,
                )
            )

        acquisition = _facts(test_config).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.requesters == (CardRequester(_OWNER, f"name of {_OWNER}", RequesterVia.FOLLOW),)
        assert (acquisition.grabbed_at, acquisition.release_name) == (None, None)

    def test_a_removed_row_says_it_was_removed_whatever_requesters_remain(self, test_config: Config) -> None:
        """Row 627: a removed follow reads « suivi retiré », a removed request « demande retirée », never « suivi par ».

        The leave (``Follow.without_requester``) deletes every requester row: the owner holds the row. The
        removal of an acquired film (``FollowStore.delete``) keeps them: each stays, but as removed.
        """
        with _store(test_config) as store:
            ids = {}
            for name, tvdb, scope, kept in (
                ("left", 1, "follow", None),
                ("acquired", 2, "follow", "follow"),
                ("request", 3, "request", "request"),
            ):
                followed = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=tvdb), title=name, added_at=10))
                # The follow store's ``add`` writes a standing follow: the scope is set as the request tests set it.
                store._ensure_open().execute(  # noqa: SLF001
                    "UPDATE followed_series SET scope = ? WHERE id = ?", (scope, followed)
                )
                if kept is not None:
                    store.requesters.upsert(
                        FollowRequester(
                            followed_id=followed, account_id="account-a", via=kept, floor=None, paused=False, since=11
                        )
                    )
                ids[name] = store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=tvdb),
                        kind="season",
                        status="grabbed",
                        enqueued_at=20,
                        followed_id=followed,
                        season=1,
                    )
                )
                store.follow.delete(followed)

        facts = _facts(test_config)

        served = {name: facts.acquisition(wanted).requesters for name, wanted in ids.items()}  # type: ignore[union-attr]
        alice = AccountId("account-a")
        assert served == {
            "left": (CardRequester(_OWNER, f"name of {_OWNER}", RequesterVia.FOLLOW_REMOVED),),
            "acquired": (CardRequester(alice, "name of account-a", RequesterVia.FOLLOW_REMOVED),),
            "request": (CardRequester(alice, "name of account-a", RequesterVia.REQUEST_REMOVED),),
        }

    def test_a_grab_whose_provenance_was_dispatched_says_it_was_filed(self, test_config: Config) -> None:
        """Row 627: the provenance's dispatch is what tells a filed pack from one still on its way."""
        with _store(test_config) as store:
            followed = _show(store)
            ids = []
            for season, info_hash in ((1, "1" * 40), (2, "2" * 40)):
                wanted = store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="season",
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                        season=season,
                    )
                )
                store.wanted.mark_grabbed(wanted, info_hash)
                store.provenance.upsert_grab(
                    info_hash, followed_id=followed, media_ref=MediaRef(tvdb_id=81189), kind="season", grabbed_at=30
                )
                ids.append(wanted)
            file_journey(store, "1" * 40, dispatch_path="/library/Breaking Bad (2008)", dispatched_at=40)

        facts = _facts(test_config)

        assert [facts.acquisition(wanted).dispatched for wanted in ids] == [True, False]  # type: ignore[union-attr]

    @pytest.mark.parametrize("dated", [True, False])
    def test_a_release_of_another_film_is_said_for_what_it_is(self, test_config: Config, dated: bool) -> None:
        """« Avatar 5 » holds the « Avatar » of 2009: the card names what was downloaded, the year known or not.

        The preprod's follow was removed a minute after the ask: it holds no year and no release date.
        """
        ref = MediaRef(tmdb_id=393209)
        with _store(test_config) as store:
            followed = store.follow.add(
                FollowedSeries(media_ref=ref, title="Avatar 5", original_title="Avatar 5", added_at=10, kind="movie")
            )
            if dated:
                store.follow.set_release(followed, release_date="2031-12-17", unreleased=True, read_at=11)
            wanted = store.wanted.add(
                WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=20, followed_id=followed)
            )
            store.wanted.mark_grabbed(wanted, "1" * 40)
            store.provenance.upsert_grab(
                "1" * 40,
                followed_id=followed,
                media_ref=ref,
                kind="movie",
                grabbed_at=30,
                release_name="Avatar.2009.Extended.MULTi.1080p.BluRay.x264-GRP",
            )

        acquisition = _facts(test_config).acquisition(wanted)

        assert acquisition is not None
        assert (acquisition.title, acquisition.taken_instead) == ("Avatar 5", "Avatar (2009)")

    def test_the_medium_asked_for_is_known_by_every_id_its_row_and_its_follow_hold(self, test_config: Config) -> None:
        """The folder's sheet may name it by another provider than the row: one id shared says it is the same."""
        with _store(test_config) as store:
            followed = store.follow.add(
                FollowedSeries(
                    media_ref=MediaRef(tmdb_id=7000001, imdb_id="tt7000001"),
                    title="Autumn Quarry",
                    added_at=10,
                    kind="movie",
                )
            )
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=90), kind="movie", status="pending", enqueued_at=20, followed_id=followed
                )
            )

        acquisition = _facts(test_config).acquisition(wanted)

        assert acquisition is not None
        assert acquisition.asked_keys == {"tvdb:90", "tmdb:7000001", "imdb:tt7000001"}

    def test_a_switched_download_keeps_the_instant_the_title_was_asked(self, test_config: Config) -> None:
        """The switch restarts the row's cadence clock; the journey's « demandé » does not move."""
        with _store(test_config) as store:
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=81189),
                    kind="episode",
                    status="pending",
                    enqueued_at=20,
                    followed_id=_show(store),
                    season=1,
                    episode=1,
                )
            )
            store.wanted.mark_grabbed(wanted, "2" * 40)
            store.wanted.requeue_for_reswitch(wanted, "2" * 40, 9000)

        acquisition = _facts(test_config).acquisition(wanted)

        assert acquisition is not None and acquisition.enqueued_at == 20

    def test_an_absent_row_is_none(self, test_config: Config) -> None:
        """No such wanted row: ``None``."""
        assert _facts(test_config).acquisition(999) is None

    def test_the_open_acquisitions_leave_the_ended_rows_out(self, test_config: Config) -> None:
        """Pending, searching, available and grabbed are on their way; a done row is not."""
        with _store(test_config) as store:
            followed = _show(store)
            ids = {
                status: store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="episode",
                        status=status,  # type: ignore[arg-type]
                        enqueued_at=20,
                        followed_id=followed,
                        season=1,
                        episode=number,
                    )
                )
                for number, status in enumerate(("pending", "available", "done"), start=1)
            }

        listed = [one.wanted_id for one in _facts(test_config).open_acquisitions()]

        assert listed == sorted([ids["pending"], ids["available"]])

    def test_a_season_fallen_back_to_episodes_is_open_while_it_holds_a_torrent(self, test_config: Config) -> None:
        """Row 588: a ``fallback_episodes`` row is at its end, save the torrent it still holds."""
        with _store(test_config) as store:
            followed = _show(store)
            ids = {
                name: store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="season",
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                        season=number,
                    )
                )
                for number, name in enumerate(("holding", "empty"), start=1)
            }
            # The guarded mark_grabbed refuses a settled row: grab it live, then settle both.
            store.wanted.mark_grabbed(ids["holding"], _HASH)
            store.wanted.set_status(ids["holding"], "fallback_episodes")
            store.wanted.set_status(ids["empty"], "fallback_episodes")

        listed = [one.wanted_id for one in _facts(test_config).open_acquisitions()]

        assert listed == [ids["holding"]]

    def test_a_season_fallen_back_to_its_episodes_hides_none_of_them(self, test_config: Config) -> None:
        """Its episodes are the request now, whatever torrent the season still holds: they were on no page at all."""
        with _store(test_config) as store:
            followed = _show(store)
            season, *episodes = (
                store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="season" if number is None else "episode",
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                        season=1,
                        episode=number,
                    )
                )
                for number in (None, *range(1, 14))
            )
            store.wanted.mark_grabbed(season, _HASH)
            store.wanted.set_status(season, "fallback_episodes")
            covering = SeasonRecovery(store).covering(followed, 1)

        listed = [one.wanted_id for one in _facts(test_config).open_acquisitions()]

        assert listed == [season, *episodes]
        assert covering is None  # the passes' own answer: they search the thirteen

    def test_a_removed_follow_s_rows_are_left_out_save_the_one_holding_a_torrent(self, test_config: Config) -> None:
        """The pause gate never takes a removed follow's rows again; a torrent already taken is still on its way."""
        with _store(test_config) as store:
            followed = _show(store)
            ids = {
                status: store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="episode",
                        # mark_grabbed below grabs the row: the store refuses a row seeded already grabbed.
                        status="pending" if status == "grabbed" else status,  # type: ignore[arg-type]
                        enqueued_at=20,
                        followed_id=followed,
                        season=1,
                        episode=number,
                    )
                )
                for number, status in enumerate(("pending", "searching", "available", "grabbed"), start=1)
            }
            store.wanted.mark_grabbed(ids["grabbed"], _HASH)
            remove_follow_row(store, followed, now=30)

        listed = [one.wanted_id for one in _facts(test_config).open_acquisitions()]

        assert listed == [ids["grabbed"]]

    def test_a_paused_follow_s_rows_are_left_out_save_the_one_holding_a_torrent(self, test_config: Config) -> None:
        """Row 893: « Suivis » folds a paused follow under « En pause »; the queue neither counts nor draws its rows.

        A torrent already taken is still on its way.
        """
        with _store(test_config) as store:
            followed = _show(store)
            ids = {
                status: store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="episode",
                        # mark_grabbed below grabs the row: the store refuses a row seeded already grabbed.
                        status="pending" if status == "grabbed" else status,  # type: ignore[arg-type]
                        enqueued_at=20,
                        followed_id=followed,
                        season=1,
                        episode=number,
                    )
                )
                for number, status in enumerate(("pending", "searching", "grabbed"), start=1)
            }
            store.wanted.mark_grabbed(ids["grabbed"], _HASH)
            store.follow.set_active(followed, False)

        listed = [one.wanted_id for one in _facts(test_config).open_acquisitions()]

        assert listed == [ids["grabbed"]]

    def test_each_open_row_says_whether_the_library_holds_its_film_or_episode(self, test_config: Config) -> None:
        """Row 891: the queue reads ownership as « Suivis » does; a season never reads owned (its catalogue)."""
        with _store(test_config) as store:
            followed = _show(store)
            ids = {
                (kind, number): store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind=kind,  # type: ignore[arg-type]
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                        season=1 if kind == "episode" else 2,
                        episode=number,
                    )
                )
                for kind, number in (("episode", 1), ("episode", 2), ("season", None))
            }
        reader = _Ownership(held={(1, 1)})

        owned = {
            one.wanted_id: one.owned for one in _facts(test_config, open_ownership=lambda: reader).open_acquisitions()
        }

        assert owned == {ids[("episode", 1)]: True, ids[("episode", 2)]: False, ids[("season", None)]: False}
        assert reader.closed

    def test_a_season_asked_for_is_listed_without_its_waiting_episodes(self, test_config: Config) -> None:
        """One season asked is one card, not one and its ten episodes; what runs or waits on a person stays."""
        with _store(test_config) as store:
            followed = _show(store)

            def ask(kind: Literal["season", "episode"], season: int, episode: int | None = None) -> int:
                return store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind=kind,
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                        season=season,
                        episode=episode,
                    )
                )

            season, waiting, elsewhere = ask("season", 1), ask("episode", 1, 1), ask("episode", 2, 1)
            grabbed, held = ask("episode", 1, 2), ask("episode", 1, 3)
            store.wanted.mark_grabbed(grabbed, _HASH)
            store.wanted.record_grab_failure(held, CHOSEN_RELEASE_GONE, 30)

        listed = {one.wanted_id for one in _facts(test_config).open_acquisitions()}

        assert listed == {season, elsewhere, grabbed, held}
        assert waiting not in listed

    def test_an_open_film_row_says_whether_the_library_holds_the_film(self, test_config: Config) -> None:
        """Row 891 (review 1470 c1): a followed film the library holds reads owned, one it lacks does not."""
        with _store(test_config) as store:
            ids = {}
            for tmdb_id in (603, 604):
                followed = store.follow.add(
                    FollowedSeries(
                        media_ref=MediaRef(tmdb_id=tmdb_id), title="Glass Harbour", added_at=10, kind="movie"
                    )
                )
                ids[tmdb_id] = store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tmdb_id=tmdb_id),
                        kind="movie",
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                    )
                )
        reader = _Ownership(held=set(), films=frozenset({603}))

        owned = {
            one.wanted_id: one.owned for one in _facts(test_config, open_ownership=lambda: reader).open_acquisitions()
        }

        assert owned == {ids[603]: True, ids[604]: False}

    def test_a_film_under_a_replacement_is_not_owned_on_its_old_copy_and_says_it_replaces(
        self, test_config: Config
    ) -> None:
        """Row 1012: the library holds the film, a replacement is asked: not owned (its card stays), ``replacing``.

        The one predicate (``owned_for``): the copy held is what the replacement replaces, not what it asked for.
        """
        with _store(test_config) as store:
            followed = store.follow.add(
                FollowedSeries(media_ref=MediaRef(tmdb_id=603), title="Glass Harbour", added_at=10, kind="movie")
            )
            store.follow.set_replace_owned(followed)
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tmdb_id=603),
                    kind="movie",
                    status="pending",
                    enqueued_at=20,
                    followed_id=followed,
                )
            )
        reader = _Ownership(held=set(), films=frozenset({603}))

        listed = _facts(test_config, open_ownership=lambda: reader).open_acquisitions()

        assert [(one.wanted_id, one.owned, one.replacing) for one in listed] == [(wanted, False, True)]

    def test_a_season_the_engine_asked_whole_says_why_and_its_size_until_it_is_filed(self, test_config: Config) -> None:
        """The reason it recorded, the pack's size from the take, and nothing once the season is in the library."""
        ref = MediaRef(tvdb_id=81189)
        reason = SeasonReason((4,), 5, 3)
        with _store(test_config) as store:
            followed = _show(store)
            row = WantedItem(
                media_ref=ref, kind="season", status="pending", enqueued_at=20, followed_id=followed, season=1
            )
            season = store.wanted.add(replace(row, season_reason=reason))
        facts = _facts(test_config)

        def whole() -> WholeSeason | None:
            """What the season's card is told, by its row and among the open ones alike."""
            read = facts.acquisition(season)
            [listed] = facts.open_acquisitions()
            assert read is not None and read.whole_season == listed.whole_season
            return read.whole_season

        assert whole() == WholeSeason(reason)
        with _store(test_config) as store:
            store.wanted.mark_grabbed(season, "a" * 40)
            store.provenance.upsert_grab("a" * 40, followed_id=followed, media_ref=ref, kind="season", grabbed_at=30)
            store.grab_costs.record(GrabCost("a" * 40, 30, "c411", RatioCost(48_000_000_000, 1.0)))
        assert whole() == WholeSeason(reason, 48_000_000_000)
        with _store(test_config) as store:
            file_journey(store, "a" * 40, dispatch_path="/library/Breaking Bad (2008)", dispatched_at=40)
        assert whole() is None

    def test_an_unreadable_library_reads_nothing_owned_and_keeps_every_row(
        self, test_config: Config, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The auditor's condition (row 891): a failing ownership reader is never an empty queue nor an exception."""
        with _store(test_config) as store:
            followed = _show(store)
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=81189),
                    kind="episode",
                    status="pending",
                    enqueued_at=20,
                    followed_id=followed,
                    season=1,
                    episode=1,
                )
            )
        reader = _Ownership(held=set(), broken=True)

        with caplog.at_level(logging.WARNING):
            listed = _facts(test_config, open_ownership=lambda: reader).open_acquisitions()

        assert [(one.wanted_id, one.owned) for one in listed] == [(wanted, False)]
        assert any(
            isinstance(record.msg, dict) and record.msg.get("event") == "app.tunnels.facts.ownership_unreadable"
            for record in caplog.records
        )

    def test_a_staged_folder_s_acquisitions_are_the_grabs_its_provenance_places_in_it(
        self, test_config: Config
    ) -> None:
        """Row 410: the wanted rows grabbed as the torrents in the folder, a done one too; none from another folder."""
        folder = "/staging/002-TVSHOWS/Breaking Bad (2008)"
        with _store(test_config) as store:
            followed = _show(store)
            ids = []
            for season, info_hash, place in ((1, "1" * 40, folder), (2, "2" * 40, folder), (3, "3" * 40, "/elsewhere")):
                wanted = store.wanted.add(
                    WantedItem(
                        media_ref=MediaRef(tvdb_id=81189),
                        kind="season",
                        status="pending",
                        enqueued_at=20,
                        followed_id=followed,
                        season=season,
                    )
                )
                store.wanted.mark_grabbed(wanted, info_hash)
                store.provenance.upsert_grab(
                    info_hash, followed_id=followed, media_ref=MediaRef(tvdb_id=81189), kind="season", grabbed_at=30
                )
                place_journey(store, info_hash, path=f"{place}/Season {season}")
                ids.append(wanted)
            store.wanted.mark_done(ids[0])

        read = _facts(test_config).acquisitions_in(folder)

        assert [(one.wanted_id, one.title, one.media_key, one.season) for one in read] == [
            (ids[0], "Breaking Bad", "tvdb:81189", 1),
            (ids[1], "Breaking Bad", "tvdb:81189", 2),
        ]


class _Client:
    """A torrent client holding one torrent, or failing."""

    def __init__(
        self, error: Exception | None = None, tags: list[str] | None = None, completion_on: int | None = None
    ) -> None:
        """Hold the failure, if any.

        Args:
            error: What every call raises; ``None`` answers.
            tags: The held torrent's tags.
            completion_on: When the held torrent completed, as the client dates it.
        """
        self._error = error
        self._tags = tags or []
        self._completion_on = completion_on
        self.calls = 0

    def get_by_hashes(self, hashes: set[str]) -> list[Any]:
        """Answer the held torrent among *hashes*.

        Args:
            hashes: The hashes asked.

        Returns:
            The torrent held, at half its download.

        Raises:
            Exception: The failure held.
        """
        self.calls += 1
        if self._error is not None:
            raise self._error
        held = SimpleNamespace(
            hash=_HASH, progress=0.5, tags=self._tags, category=None, completion_on=self._completion_on
        )
        return [held] if _HASH in hashes else []


class _ScopedClient:
    """A scoped torrent client: its own lookup answers nothing of a torrent another instance files."""

    def __init__(self) -> None:
        """Count the whole-client reads."""
        self.whole_calls = 0

    def get_by_hashes(self, hashes: set[str]) -> list[Any]:
        """Answer nothing: the torrent is not this instance's.

        Args:
            hashes: The hashes asked.

        Returns:
            None of them.
        """
        return []

    def get_by_hashes_whole(self, hashes: set[str]) -> list[Any]:
        """Answer the torrent, whoever's it is.

        Args:
            hashes: The hashes asked.

        Returns:
            The torrent held, complete.
        """
        self.whole_calls += 1
        return [SimpleNamespace(hash=_HASH, progress=1.0, tags=[], category="other")] if _HASH in hashes else []


def _borrowing(monkeypatch: pytest.MonkeyPatch, client: object | None) -> None:
    """Make the shared session lend *client*.

    Args:
        monkeypatch: The test's patcher.
        client: The client lent, or ``None`` for none configured.
    """

    @contextmanager
    def shared(torrent: object) -> Iterator[object | None]:
        yield client

    monkeypatch.setattr(facts_module, "shared_torrent_client", shared)


class TestSharedTorrentClient:
    """``SharedTorrentClient``: the verbs' ``TorrentHolder`` and the card's ``DownloadFacts``."""

    def test_a_held_torrent_s_progress_is_read(self, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
        """The torrent's own progress."""
        _borrowing(monkeypatch, _Client())

        assert SharedTorrentClient(test_config.torrent).download(_HASH) == Download(progress=0.5)

    def test_a_torrent_the_triage_keeps_says_why_off_the_same_answer(
        self, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Row 866: the triage's reason read off the one answer; no second call to the client."""
        client = _Client(tags=[SEED_PURE])
        _borrowing(monkeypatch, client)

        assert SharedTorrentClient(test_config.torrent).download(_HASH) == Download(progress=0.5, kept="seed_pure")
        assert client.calls == 1

    def test_a_complete_torrent_carries_the_client_s_completion_date(
        self, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """« téléchargé » is dated by the client when it gives a date, and undated otherwise."""
        _borrowing(monkeypatch, _Client(completion_on=1_700_000_900))

        assert SharedTorrentClient(test_config.torrent).download(_HASH) == Download(
            progress=0.5, completed_at=1_700_000_900
        )

    def test_a_torrent_filed_under_another_instance_is_read_and_not_taken_for_absent(
        self, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A scoped client's own lookup leaves another instance's torrent out: the card reads the whole client.

        Read as absent, a download complete under another category drew « téléchargement » not reached for
        ever, and its triage reason (``not_own``) was never said.
        """
        client = _ScopedClient()
        _borrowing(monkeypatch, client)

        assert SharedTorrentClient(test_config.torrent).download(_HASH) == Download(progress=1.0)
        assert client.whole_calls == 1

    def test_every_torrent_is_listed_whoever_s_and_a_client_that_cannot_list_raises(
        self, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What the quarantine's deletion rests on: the whole client, or an error, never a short list."""

        class Whole(_ScopedClient):
            """A scoped client whose own listing is empty."""

            fails = False

            def get_all_hashes(self) -> set[str]:
                """List its own torrents: none."""
                return set()

            def get_all_hashes_whole(self) -> set[str]:
                """List every torrent, or fail."""
                if self.fails:
                    raise ConnectionError("no answer")
                return {_HASH}

        client = Whole()
        _borrowing(monkeypatch, client)
        assert [one.hash for one in SharedTorrentClient(test_config.torrent).every()] == [_HASH]

        client.fails = True
        with pytest.raises(ConnectionError):
            SharedTorrentClient(test_config.torrent).every()
        _borrowing(monkeypatch, None)
        with pytest.raises(ApiError):
            SharedTorrentClient(test_config.torrent).every()

    def test_a_sandbox_reads_another_instance_s_torrent_as_not_its_own(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Under a sandbox's scope, the whole read says ``not_own`` of a torrent another category files.

        The scoped lookup answers nothing of it: read through it, the torrent is absent, its reason never
        computed, and its card never reaches « À traiter ».
        """
        client = _ScopedClient()
        _borrowing(monkeypatch, client)
        scope = TorrentScope(category="tm-preprod", download_root=Path("/sandbox"), instance_tags=("tm-preprod",))
        torrent: Any = SimpleNamespace(active_scope=lambda: scope)

        held = SharedTorrentClient(torrent).download(_HASH)

        assert held == Download(progress=1.0, kept="not_own")
        assert held is not None
        assert held.left_alone is StageWait.NOT_OWN
        assert client.whole_calls == 1

    def test_a_torrent_not_held_is_none(self, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
        """The client does not hold it: ``None``."""
        _borrowing(monkeypatch, _Client())

        assert SharedTorrentClient(test_config.torrent).download("e" * 40) is None

    def test_a_client_that_does_not_answer_is_unreachable(
        self, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A transport failure is the ``ApiError`` the verbs read as ``unknown``; the download is ``None``."""
        _borrowing(monkeypatch, _Client(ConnectionError("down")))
        holder = SharedTorrentClient(test_config.torrent)

        with pytest.raises(ApiError):
            holder.get_by_hashes({_HASH})
        assert holder.download(_HASH) is None

    def test_no_client_configured_is_unreachable(self, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
        """The session lends none: an ``ApiError``, never an empty answer taken for « not held »."""
        _borrowing(monkeypatch, None)

        with pytest.raises(ApiError):
            SharedTorrentClient(test_config.torrent).get_by_hashes({_HASH})


def test_a_grab_record_that_cannot_be_repointed_refuses_no_move() -> None:
    """The folder has moved already: an ``acquire.db`` that does not open is logged, never raised."""

    def unopenable() -> ConcreteAcquireStore:
        raise OSError("acquire.db does not open")

    ProvenanceGrabDates(unopenable).move_path("/staging/a", "/staging/b")


def test_a_grab_record_that_cannot_be_closed_fails_no_removal() -> None:
    """The folder is gone already: an ``acquire.db`` that does not open is logged, never raised."""

    def unopenable() -> ConcreteAcquireStore:
        raise OSError("acquire.db does not open")

    ProvenanceGrabDates(unopenable).close_path("/staging/a")


def _staged_replacement(store: ConcreteAcquireStore, staged: str) -> int:
    """A film follow under a replacement (row 1012), its torrent's medium staged at *staged*.

    Args:
        store: The store.
        staged: The staged folder.

    Returns:
        The follow's id.
    """
    ref = MediaRef(tmdb_id=603)
    followed_id = store.follow.add(FollowedSeries(media_ref=ref, title="Film", added_at=1, kind="movie"))
    store.follow.set_replace_owned(followed_id)
    wanted_id = store.wanted.add(
        WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=followed_id)
    )
    assert store.wanted.mark_grabbed(wanted_id, _HASH)
    store.provenance.upsert_grab(_HASH, followed_id=followed_id, media_ref=ref, kind="movie", grabbed_at=2)
    store.provenance.set_ingest(_HASH, ingest_path=staged, ingested_at=3)
    return followed_id


def test_abandoning_the_staged_medium_of_a_replacement_ends_it(test_config: Config) -> None:
    """END 4 (row 1012): « Abandonner » closes the folder's records and lowers the replacement's flag."""
    with _store(test_config) as store:
        followed_id = _staged_replacement(store, "/staging/Film")

    ProvenanceGrabDates(lambda: build_acquire_store(test_config.acquire)).close_path("/staging/Film")

    with _store(test_config) as store:
        follow = store.follow.get(followed_id)
        assert follow is not None and follow.replace_owned is False
        assert store.provenance.hashes_under("/staging/Film") == []


def test_the_records_and_the_flag_end_in_one_transaction(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A flag that cannot be lowered leaves the folder's records open too: never one without the other."""
    with _store(test_config) as store:
        followed_id = _staged_replacement(store, "/staging/Film")

    def refuse(self: object, hashes: object) -> list[int]:
        raise RuntimeError("disk I/O error")

    monkeypatch.setattr(_FollowSubStore, "end_replacements_of", refuse)
    ProvenanceGrabDates(lambda: build_acquire_store(test_config.acquire)).close_path("/staging/Film")

    with _store(test_config) as store:
        follow = store.follow.get(followed_id)
        assert follow is not None and follow.replace_owned is True
        assert store.provenance.hashes_under("/staging/Film") == [_HASH]


def test_the_unreachable_trackers_are_the_configured_ones_whose_last_call_went_unanswered(test_config: Config) -> None:
    """A tracker that does not answer is down since its first unanswered call; one that answers is not.

    One no longer configured is not either (ruling A: one outage card per tracker, gone once it answers).
    """
    with _store(test_config) as store:
        store.tracker_health.record_failure("c411", 500, "timeout", answered=False)
        store.tracker_health.record_failure("v3x", 510, "auth", answered=True)
        store.tracker_health.record_failure("gone", 520, "timeout", answered=False)
        store.tracker_health.record_ok("digitalcore", 530)

    trackers = AcquireTrackers(
        open_store=lambda: build_acquire_store(test_config.acquire), names=lambda: ("c411", "v3x", "digitalcore")
    )

    assert list(trackers.unreachable_trackers()) == [TrackerDown("c411", since=500)]


def test_an_unreachable_tracker_carries_its_last_answer(test_config: Config) -> None:
    """A tracker down carries when it last answered: a verdict older than that is not its outage (review 1215, 2)."""
    with _store(test_config) as store:
        store.tracker_health.record_ok("c411", 400)
        store.tracker_health.record_failure("c411", 500, "timeout", answered=False)

    trackers = AcquireTrackers(open_store=lambda: build_acquire_store(test_config.acquire), names=lambda: ("c411",))

    assert list(trackers.unreachable_trackers()) == [TrackerDown("c411", since=500, last_ok_at=400)]


class TestReplacementWithheld:
    """``AcquireFacts``: the record of a held-back replacement rides its grabbed acquisition (row 954)."""

    def _grabbed(self, store: ConcreteAcquireStore) -> int:
        """A grabbed episode of the show, its torrent held back by the last pass."""
        wanted_id = store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=81189),
                kind="episode",
                status="pending",
                enqueued_at=10,
                followed_id=_show(store),
                season=1,
                episode=2,
            )
        )
        store.wanted.mark_grabbed(wanted_id, _HASH)
        store.stall_watch.settle_withheld("disk_full", {_HASH: 0.2}, {_HASH}, 500)
        return wanted_id

    def test_a_grabbed_row_carries_the_record_of_its_hash(self, test_config: Config) -> None:
        """The cause, the start and the last reading come with the acquisition."""
        with _store(test_config) as store:
            wanted_id = self._grabbed(store)

        held = _facts(test_config).acquisition(wanted_id)

        assert held is not None and held.replacement_withheld is not None
        assert (held.replacement_withheld.reason, held.replacement_withheld.since) == ("disk_full", 500)

    def test_a_row_that_no_longer_holds_the_grab_carries_none(self, test_config: Config) -> None:
        """A requeued row lost its hash: the record a pass left behind for it is not read as its own."""
        with _store(test_config) as store:
            wanted_id = self._grabbed(store)
            assert store.wanted.requeue_for_reswitch(wanted_id, _HASH, 600)

        held = _facts(test_config).acquisition(wanted_id)

        assert held is not None and held.replacement_withheld is None


class _Torrents:
    """The download client, as a table of torrents by hash."""

    def __init__(self, torrents: dict[str, Download]) -> None:
        """Hold the torrents.

        Args:
            torrents: The torrents by hash.
        """
        self._torrents = torrents

    def download(self, info_hash: str) -> Download | None:
        """Read one torrent.

        Args:
            info_hash: Its hash.

        Returns:
            The torrent, ``None`` when the client holds none.
        """
        return self._torrents.get(info_hash)

    def downloads_of(self, hashes: Collection[str]) -> dict[str, Download]:
        """Read several torrents at once.

        Args:
            hashes: Their hashes.

        Returns:
            The torrents held among them, by lowercase hash.
        """
        return {one.lower(): self._torrents[one] for one in hashes if one in self._torrents}


class _HeldClient:
    """A torrent client holding several complete torrents the triage keeps, or failing; it counts its requests."""

    def __init__(self, hashes: Collection[str], error: Exception | None = None) -> None:
        """Hold the torrents.

        Args:
            hashes: The hashes held.
            error: What every call raises; ``None`` answers.
        """
        self._hashes = set(hashes)
        self._error = error
        self.calls = 0

    def get_by_hashes(self, hashes: set[str]) -> list[Any]:
        """Answer the held torrents among *hashes*, in one request.

        Args:
            hashes: The hashes asked.

        Returns:
            Those held, complete and marked for seeding only.

        Raises:
            Exception: The failure held.
        """
        self.calls += 1
        if self._error is not None:
            raise self._error
        return [
            SimpleNamespace(hash=one, progress=1.0, tags=[SEED_PURE], category=None, completion_on=None)
            for one in sorted(self._hashes & hashes)
        ]


@pytest.mark.parametrize("down", [False, True], ids=["answering", "down"])
def test_never_taken_asks_the_client_once_whatever_the_number_of_torrents(
    test_config: Config, monkeypatch: pytest.MonkeyPatch, down: bool
) -> None:
    """One request to the client for all the follow's torrents: « Ne plus suivre » never waits one call per torrent.

    The reading of torrent-mate#1552: the reader asked the client once per hash, before the removal's
    transaction, so a client that is down made the act wait one failed call per held torrent.
    """
    held = ["a" * 40, "b" * 40, "c" * 40]
    client = _HeldClient(held, error=ConnectionError("down") if down else None)
    _borrowing(monkeypatch, client)
    reader = NeverTaken(
        SharedTorrentClient(test_config.torrent).read_downloads, lambda info_hash: None, lambda _: False
    )

    reading = reader([*held, "d" * 40])

    assert reading.answered is not down
    assert reading.never_taken == (set() if down else set(held))
    assert reading.gone == (set() if down else {"d" * 40}), "silence is not an absence"
    assert client.calls == 1


def test_never_taken_names_only_the_complete_downloads_the_watch_passes_by() -> None:
    """Kept by the triage or listed by the ingest record: never taken. Downloading, absent or takeable: not one."""
    torrents = _Torrents(
        {
            "K" * 40: Download(progress=1.0, kept="seed_only"),
            "i" * 40: Download(progress=1.0),
            "d" * 40: Download(progress=0.5, kept="seed_only"),
            "t" * 40: Download(progress=1.0),
        }
    )
    reader = NeverTaken(torrents.downloads_of, lambda info_hash: None, lambda info_hash: info_hash == "i" * 40)

    assert reader(["K" * 40, "i" * 40, "d" * 40, "t" * 40, "a" * 40]).never_taken == {"k" * 40, "i" * 40}


@pytest.mark.parametrize(
    ("state", "grabbed_at", "gone"),
    [
        (TunnelState.RUNNING, 50, False),
        (TunnelState.BLOCKED, 50, False),
        (TunnelState.DONE, 50, False),
        (TunnelState.DONE, 150, True),
        (TunnelState.CLOSED, 50, True),
        (None, 50, True),
    ],
)
def test_a_torrent_the_client_lacks_is_gone_unless_a_journey_files_it(
    state: TunnelState | None, grabbed_at: int, gone: bool
) -> None:
    """Staged, the medium needs its torrent no more; filed for this ask, the reconciliation closes it as owned."""
    tunnel = (
        None
        if state is None
        else Tunnel(
            id=TunnelId("tunnel-1"),
            kind=TunnelKind.MOVIE,
            info_hash="f" * 40,
            state=state,
            chosen_at=100,
            created_at=100,
            updated_at=100,
        )
    )
    reader = NeverTaken(_Torrents({}).downloads_of, lambda _: tunnel, lambda _: False)

    reading = reader(["F" * 40], {"f" * 40: grabbed_at})

    assert (reading.absent, reading.gone) == ({"f" * 40}, {"f" * 40} if gone else set())


def test_a_download_its_own_journey_filed_is_taken_not_passed_by() -> None:
    """Told when it was grabbed, the reader names a torrent filed before that grab, never one filed since."""
    done = Tunnel(
        id=TunnelId("tunnel-1"),
        kind=TunnelKind.MOVIE,
        info_hash="f" * 40,
        state=TunnelState.DONE,
        chosen_at=100,
        created_at=100,
        updated_at=100,
    )
    reader = NeverTaken(_Torrents({"f" * 40: Download(progress=1.0)}).downloads_of, lambda _: done, lambda _: True)

    assert reader(["f" * 40]).never_taken == {"f" * 40}
    assert reader(["f" * 40], {"f" * 40: 50}).never_taken == set()
    assert reader(["f" * 40], {"f" * 40: 150}).never_taken == {"f" * 40}


def test_a_card_draws_the_poster_its_folder_holds(test_config: Config) -> None:
    """The library's own file, which Plex shows, goes before the address the follow kept."""
    with _store(test_config) as store:
        followed = _show(store)
        store.follow.merge_metadata(followed, poster_url="https://img.test/kept.jpg", overview=None, year=None)
        store.wanted.add(
            WantedItem(
                media_ref=MediaRef(tvdb_id=81189),
                kind="episode",
                status="pending",
                enqueued_at=1,
                season=1,
                episode=1,
                followed_id=followed,
            )
        )
    [before] = _facts(test_config).open_acquisitions()
    book = TitleBook({}, {("show", "tvdb", "81189"): "/folder.jpg"})
    [after] = _facts(test_config, titles=SimpleNamespace(book=lambda: book)).open_acquisitions()

    assert (before.poster, after.poster) == ("https://img.test/kept.jpg", "/folder.jpg")


class TestWatchedDownloads:
    """``WatchedDownloads``: the client's answer beside what the watcher last read."""

    def _held(self, config: Config, **reading: object) -> None:
        """Hold a reading of the torrent.

        Args:
            config: The configuration.
            reading: What it holds.
        """
        with _store(config) as store:
            store.download_readings.settle([DownloadReading(_HASH, **reading)])  # type: ignore[arg-type]

    def _read(self, config: Config, answer: Download | None, *, silent: bool = False) -> Download | None:
        """Read the torrent, the client answering as told.

        Args:
            config: The configuration.
            answer: What the client says of it; ``None`` when it lacks it.
            silent: Whether the client does not answer.

        Returns:
            What the card reads.
        """
        client = MagicMock()
        client.read_downloads.side_effect = (
            ApiError(provider="torrent", http_status=0, message="silent") if silent else None
        )
        client.read_downloads.return_value = {} if answer is None else {_HASH.lower(): answer}
        return WatchedDownloads(client, lambda: build_acquire_store(config.acquire)).download(_HASH)

    def test_what_the_client_says_now_is_what_is_read(self, test_config: Config) -> None:
        """The figure is the client's own, never the reading of a minute ago."""
        self._held(test_config, state="running", progress=0.2, answered_at=100)
        assert self._read(test_config, Download(0.4)) == Download(0.4)

    def test_a_standstill_is_dated_by_the_watcher_and_not_said_before_it_read_it(self, test_config: Config) -> None:
        """A download just taken reads still for a moment: alone, that says nothing."""
        still = Download(0.4, standing=DownloadStanding.STILL)
        assert self._read(test_config, still) == Download(0.4)

        self._held(test_config, state="still", progress=0.4, answered_at=200, still_since=100)
        assert self._read(test_config, still) == replace(still, since=100)

    def test_a_silent_client_leaves_the_last_state_dated(self, test_config: Config) -> None:
        """It proves nothing: neither removed nor under way now."""
        self._held(test_config, state="paused", progress=0.4, answered_at=200)
        assert self._read(test_config, None, silent=True) == Download(
            0.4, standing=DownloadStanding.PAUSED, known_at=200
        )

    def test_one_answer_without_it_is_not_a_removal_and_the_watcher_s_second_is(self, test_config: Config) -> None:
        """« Removed » is the watcher's alone."""
        self._held(test_config, state="running", progress=0.4, answered_at=200, missed_at=260)
        assert self._read(test_config, None) == Download(0.4)

        self._held(test_config, state="running", progress=0.4, answered_at=200, missed_at=260, removed_at=320)
        assert self._read(test_config, None) == Download(0.4, standing=DownloadStanding.REMOVED, since=260)

    def test_a_torrent_neither_knows_reads_as_none(self, test_config: Config) -> None:
        """Nothing is invented."""
        assert self._read(test_config, None) is None
