"""« Vérifier maintenant »: one tap detects, then searches and takes what it has just detected, and nothing else.

The operator's ruling of 2026-12-26. The real detection, search and grab run over one real ``acquire.db``,
through the job the supervisor's worker runs; the catalogue, the tracker and the torrent client are fakes, so
nothing is asked of a tracker and nothing is downloaded. What the screen reads is read from the same store.

Every title, group and hash below is invented.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.cost_limits import NO_COST_LIMITS, CostLimits
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, FollowRequester, SeriesCatalog, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentSource
from personalscraper.api.torrent._contracts import TorrentAdder
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.history.detected import with_what_became
from personalscraper.app.history.run_reader import PipelineStepRecord, RunRow
from personalscraper.app.supervisor.acquisition_execution import AcquisitionEngine, run_acquisition_job
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from personalscraper.app.supervisor.worker import _follows_of
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig, CadenceConfig
from personalscraper.conf.models.api_config import TrackerConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.units import ByteSize
from personalscraper.reports.reasons import StepReason
from tests._torrent_payloads import payload, payload_name

_TODAY = date(2026, 3, 10)
_NOW = 1_773_144_000
_SHOW = MediaRef(tvdb_id=9_300_001)
_OTHER = MediaRef(tvdb_id=9_300_002)
_TITLES = {_SHOW: "Quiet Harbour", _OTHER: "Paper Lanterns"}


@dataclass
class _Library:
    """A library that owns the episodes of a first season it is given, and nothing else.

    Attributes:
        episodes: The episodes it owns, by show and number.
    """

    episodes: set[tuple[MediaRef, int]]

    def owns(self, media_ref: MediaRef, *, episode: int | None = None, **_: object) -> bool:
        """Say whether it owns a medium.

        Args:
            media_ref: The medium.
            episode: Its episode, if it is one.
            **_: Its kind and season.

        Returns:
            Whether it does.
        """
        return episode is not None and (media_ref, episode) in self.episodes


def _release(
    show: MediaRef, episode: int, *, size_gb: float = 1.2, tag: str = "MULTi", freeleech: bool | None = None
) -> TrackerResult:
    """One episode's release, as a tracker client builds it.

    Args:
        show: The show.
        episode: The episode of its first season.
        size_gb: Its size, in decimal gigabytes.
        tag: Its language mark; empty for none.
        freeleech: What the tracker states; ``None`` when it does not say.

    Returns:
        The release.
    """
    name = _TITLES[show].replace(" ", ".")
    marks = f"{tag}." if tag else ""
    key = f"{show.tvdb_id}-{episode}"
    return TrackerResult(
        provider="c411",
        tracker_id=key,
        title=f"{name}.S01E{episode:02d}.{marks}1080p.WEB.x264-DEMO",
        size=ByteSize(int(size_gb * 1_000_000_000)),
        seeders=20,
        leechers=0,
        resolution="1080p",
        language=tag.upper() or None,
        info_hash=payload(f"hash-{key}").info_hash,
        download_url=f"https://c411.test/torrent/{key}",
        is_freeleech=freeleech is True,
        freeleech_stated=freeleech is not None,
    )


def _episode(show: MediaRef, number: int, aired: date) -> AiredEpisode:
    """One episode of a catalogue.

    Args:
        show: The show.
        number: Its number in the first season.
        aired: When it airs.

    Returns:
        The episode.
    """
    return AiredEpisode(media_ref=show, season=1, episode=number, air_date=aired, title=f"Part {number}")


@dataclass
class _World:
    """One instance: its store, a catalogue, a tracker and a torrent client, all but the store fakes.

    Attributes:
        store: The real store.
        db: Its file.
        catalogue: What the metadata provider lists.
        releases: What the tracker offers.
        down: Whether the tracker is down.
        limits: The cost limits of the configuration.
        client: Whether the torrent client answers.
        now: The clock.
        owned: The episodes the library owns.
    """

    store: ConcreteAcquireStore
    db: Path
    catalogue: list[AiredEpisode] = field(default_factory=list)
    releases: list[TrackerResult] = field(default_factory=list)
    down: bool = False
    limits: CostLimits = NO_COST_LIMITS
    client: bool = True
    now: int = _NOW
    owned: set[tuple[MediaRef, int]] = field(default_factory=set)
    searched: list[tuple[int | None, int | None, int | None]] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    steps: list[PipelineStepRecord] = field(default_factory=list)
    causes: list[RunErrorCode] = field(default_factory=list)
    during: list[dict[str, int]] = field(default_factory=list)

    def follow(self, show: MediaRef = _SHOW, *, account: str | None = None) -> int:
        """Follow a show.

        Args:
            show: The show.
            account: The account that asks for it, if one is recorded.

        Returns:
            The follow's row.
        """
        followed_id = self.store.follow.add(FollowedSeries(media_ref=show, title=_TITLES[show], added_at=_NOW - 86_400))
        if account is not None:
            self.store.requesters.upsert(
                FollowRequester(
                    followed_id=followed_id, account_id=account, via="follow", floor=None, paused=False, since=_NOW
                )
            )
        return followed_id

    def engine(self) -> AcquisitionEngine:
        """The engine the worker fills, over the real services.

        Returns:
            It.
        """
        bus = EventBus()
        config = SimpleNamespace(acquire=AcquireConfig(cadence=CadenceConfig()), tracker=TrackerConfig())
        registry = MagicMock()
        registry.transports.return_value = {"c411": MagicMock()}

        def search_candidates(*_: object, **__: object) -> SearchOutcome:
            """Answer a search as the tracker does.

            Returns:
                Its releases, or none when it is down.
            """
            row = self.store._conn.execute(  # noqa: SLF001 — which row is being searched, read as the pass claimed it
                "SELECT followed_id, season, episode FROM wanted WHERE status = 'searching'"
            ).fetchone()
            self.searched.append((row[0], row[1], row[2]))
            return SearchOutcome(
                results=[] if self.down else list(self.releases), trackers_queried=1, trackers_errored=int(self.down)
            )

        registry.search_candidates.side_effect = search_candidates
        adder = MagicMock(spec=TorrentAdder)

        def add(*args: object, **kwargs: object) -> str:
            """Take a torrent, as the client does.

            Args:
                *args: The source first.
                **kwargs: The rest.

            Returns:
                Its hash.
            """
            source = args[0] if args else kwargs["source"]
            assert isinstance(source, TorrentSource)
            self.added.append(payload_name(source))
            return source.info_hash

        adder.add.side_effect = add
        orchestrator = GrabOrchestrator(
            tracker_registry=registry,
            torrent_client=adder,
            event_bus=bus,
            ranking=RankingConfig(min_seeders=0),
            title_resolver=lambda item: _title_of(self.store, item),
            bandwidth=BandwidthConfig(),
            cost_limits=self.limits,
        )
        service = AcquisitionService(store=self.store, orchestrator=orchestrator, event_bus=bus, config=config)  # type: ignore[arg-type]
        detect = DetectService(
            store=self.store,
            ownership=_Library(self.owned),  # type: ignore[arg-type]
            registry=MagicMock(),
            event_bus=bus,
            config=config,  # type: ignore[arg-type]
        )
        return AcquisitionEngine(
            detect=detect,
            search=service,
            grab=service if self.client else None,
            follows_of=partial(_follows_of, self.store),
            progressed=lambda uid: self.during.append(self.figures()),
        )

    def run(self, job: AcquisitionJob, uid: str = "check-1") -> int:
        """Run a job as the worker does, its steps recorded as its row holds them.

        Args:
            job: The job.
            uid: The request's uid.

        Returns:
            The exit code.
        """
        self.steps, self.causes = [], []

        def record(
            command: str,
            counts: dict[str, int],
            status: str = "success",
            *,
            wanted_ids: Sequence[int] = (),
            reasons: Sequence[StepReason] = (),
        ) -> None:
            """Keep a step.

            Args:
                command: Its name.
                counts: Its numbers.
                status: How it ended.
                wanted_ids: The rows a detection opened.
                reasons: What it has to say.
            """
            self.steps.append(
                PipelineStepRecord(name=command, status=status, counts=counts, wanted_ids=tuple(wanted_ids))
            )

        def polled(shows: list[FollowedSeries], *_: object, **__: object) -> list[SeriesCatalog]:
            """Answer the catalogue of the shows asked.

            Args:
                shows: The shows.
                *_: The registry.
                **__: The day.

            Returns:
                Their catalogues.
            """
            asked = {one.media_ref for one in shows}
            return [
                SeriesCatalog(
                    followed_id=None,
                    media_ref=ref,
                    series_status=None,
                    episodes=[one for one in self.catalogue if one.media_ref == ref],
                )
                for ref in sorted(asked, key=str)
            ]

        def resolved(result: TrackerResult, *_: object, **__: object) -> TorrentSource:
            """Fetch a release's torrent file.

            Args:
                result: The release.
                *_: The transport.
                **__: The rest.

            Returns:
                The file.
            """
            named = (payload(name) for name in (f"hash-{result.tracker_id}", "pack"))
            return next(source for source in named if source.info_hash == result.info_hash)

        with (
            patch("personalscraper.acquire.detect.poll_catalog", side_effect=polled),
            patch("personalscraper.acquire._resolve_walk.resolve_source", side_effect=resolved),
            patch("personalscraper.acquire.service.time.time", return_value=self.now),
            patch("personalscraper.acquire._search_pass.time.time", return_value=self.now),
        ):
            return run_acquisition_job(
                job,
                self.engine(),
                run_uid=RunUid(uid),
                clock=lambda: self.now,
                record=record,
                on_failure=self.causes.append,
            )

    def check(self, uid: str = "check-1", *, account: str | None = None) -> int:
        """Tap « Vérifier maintenant ».

        Args:
            uid: The request's uid.
            account: The account it is held to.

        Returns:
            The exit code.
        """
        return self.run(AcquisitionJob(JobKind.CHECK, account=account), uid)

    def read(self) -> PipelineStepRecord:
        """The detection's step as the run's page reads it.

        Returns:
            It.
        """
        row = RunRow(
            run_uid="check-1",
            trigger="web",
            dry_run=False,
            started_at=float(_NOW),
            ended_at=None,
            outcome="running",
            kind="maintenance",
            command="follow-detect",
            options_json=None,
            steps=tuple(self.steps),
        )
        return with_what_became(self.db, row).steps[0]

    def figures(self) -> dict[str, int]:
        """« X détectés, Y disponibles, Z récupérés », as the screen reads them.

        Returns:
            The figures; empty when the detection opened nothing or is not recorded yet.
        """
        counts = self.read().counts if self.steps else None
        held = counts or {}
        return {name: held[name] for name in ("enqueued", "available", "grabbed", "unsearched") if name in held}

    def row(self, followed_id: int, episode: int) -> WantedItem:
        """An episode's wanted row.

        Args:
            followed_id: The follow.
            episode: The episode.

        Returns:
            It.
        """
        rows = self.store.wanted.list_for_followed(followed_id, kind="episode")
        return next(one for one in rows if one.episode == episode)

    def episodes_searched(self) -> list[int | None]:
        """The episodes the tracker was asked for, once each, in order.

        Returns:
            Their numbers.
        """
        return list(dict.fromkeys(episode for _, _, episode in self.searched))


def _title_of(store: ConcreteAcquireStore, item: WantedItem) -> str | None:
    """The title a row is searched under.

    Args:
        store: The store.
        item: The row.

    Returns:
        Its follow's title.
    """
    follow = store.follow.get(item.followed_id)
    return None if follow is None else follow.title


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """A fresh instance, whose show has a first season still running: episodes one by one, never a pack."""
    db = tmp_path / "acquire.db"
    store = build_acquire_store(AcquireConfig(db_path=db))
    try:
        yield _World(store=store, db=db)
    finally:
        store.close()


def _airing(show: MediaRef, *numbers: int) -> list[AiredEpisode]:
    """Episodes that aired yesterday, in a season with one more to come.

    Args:
        show: The show.
        *numbers: The episodes.

    Returns:
        Them, and the one to come.
    """
    aired = [_episode(show, number, _TODAY - timedelta(days=1)) for number in numbers]
    return [*aired, _episode(show, 99, _TODAY + timedelta(days=7))]


def test_a_check_takes_what_it_detects_and_fills_the_three_figures(world: _World) -> None:
    """One tap: two episodes detected, both found, both taken, and the figures moved while it ran."""
    followed = world.follow()
    world.catalogue = _airing(_SHOW, 1, 2)
    world.releases = [_release(_SHOW, 1), _release(_SHOW, 2)]

    assert world.check() == 0

    assert [step.name for step in world.steps] == ["follow-detect", "search", "grab"]
    assert sorted(world.added) == ["hash-9300001-1", "hash-9300001-2"]
    assert world.row(followed, 1).status == world.row(followed, 2).status == "grabbed"
    assert world.figures() == {"enqueued": 2, "available": 2, "grabbed": 2, "unsearched": 0}
    # What the screen could read on the way: nothing searched, then one, then both, then taken one by one.
    assert [(one["available"], one["grabbed"], one["unsearched"]) for one in world.during] == [
        (0, 0, 2),
        (1, 0, 1),
        (2, 0, 0),
        (2, 0, 0),
        (2, 1, 0),
        (2, 2, 0),
        (2, 2, 0),
    ]


def test_an_older_request_is_neither_searched_nor_taken(world: _World) -> None:
    """The episodes another detection opened stay with the scheduled passes, found or not."""
    followed = world.follow()
    world.catalogue = _airing(_SHOW, 1, 2)
    world.run(AcquisitionJob(JobKind.DETECT))
    first = world.row(followed, 1)
    assert first.id is not None
    # The first was found by a scheduled search and waits for its grab; the second was never searched.
    world.store.wanted.record_search_outcome(first.id, "available", 1)
    world.store.wanted.set_status_from(first.id, "available", expected="pending")
    world.catalogue = _airing(_SHOW, 1, 2, 3)
    world.releases = [_release(_SHOW, number) for number in (1, 2, 3)]

    assert world.check() == 0

    assert world.episodes_searched() == [3]
    assert world.added == ["hash-9300001-3"]
    assert world.row(followed, 1).status == "available"
    assert (world.row(followed, 2).status, world.row(followed, 2).last_search_at) == ("pending", None)


def test_a_claim_a_dead_pass_left_is_not_taken_either(world: _World) -> None:
    """A row a dead scheduled pass left claimed is swept by the next scheduled pass, never by a check."""
    followed = world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.run(AcquisitionJob(JobKind.DETECT))
    stale = world.row(followed, 1)
    assert stale.id is not None and world.store.wanted.claim_for_search(stale.id, _NOW - 30 * 86_400)
    world.catalogue = _airing(_SHOW, 1, 2)
    world.releases = [_release(_SHOW, 1), _release(_SHOW, 2)]

    world.check()

    assert world.added == ["hash-9300001-2"]
    assert world.row(followed, 1).status == "searching"


def test_a_check_that_detects_nothing_searches_nothing(world: _World) -> None:
    """Nothing new: no search and no grab, though older requests wait and are on offer."""
    world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.run(AcquisitionJob(JobKind.DETECT))
    world.releases = [_release(_SHOW, 1)]

    assert world.check() == 0

    assert [step.name for step in world.steps] == ["follow-detect"]
    assert (world.searched, world.added) == ([], [])


def test_the_scheduled_detection_only_detects(world: _World) -> None:
    """The schedule's job opens the same rows and asks no tracker."""
    followed = world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.releases = [_release(_SHOW, 1)]

    assert world.run(AcquisitionJob(JobKind.DETECT)) == 0

    assert [step.name for step in world.steps] == ["follow-detect"]
    assert (world.searched, world.added, world.row(followed, 1).status) == ([], [], "pending")


def test_a_paused_follow_an_unaired_and_a_set_aside_episode_are_left_alone(world: _World) -> None:
    """What nobody waits for, or what is not out, is neither detected nor searched."""
    followed = world.follow()
    paused = world.follow(_OTHER)
    world.store.follow.set_active(paused, False)
    world.store.set_aside.mark(followed, 1, 2, at=_NOW, account_id=None)
    world.catalogue = [*_airing(_SHOW, 1, 2), *_airing(_OTHER, 1)]
    world.releases = [_release(_SHOW, 1), _release(_SHOW, 2), _release(_SHOW, 99), _release(_OTHER, 1)]

    world.check()

    assert world.added == ["hash-9300001-1"]
    assert world.episodes_searched() == [1]


def test_a_second_check_and_a_scheduled_pass_never_take_an_episode_twice(world: _World) -> None:
    """A second tap finds nothing new, and the scheduled passes after it find the episode taken."""
    world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.releases = [_release(_SHOW, 1)]

    world.check()
    world.check("check-2")
    world.run(AcquisitionJob(JobKind.SEARCH), "search-1")
    world.run(AcquisitionJob(JobKind.GRAB), "grab-1")

    assert world.added == ["hash-9300001-1"]


def test_a_check_cut_after_its_detection_leaves_its_episodes_to_the_schedule(world: _World) -> None:
    """The supervisor restarted between the detection and the search: a new tap takes nothing, the schedule does."""
    world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.releases = [_release(_SHOW, 1)]
    with (
        patch.object(AcquisitionService, "run_search", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        world.check()

    world.check("check-2")
    assert world.added == []
    world.run(AcquisitionJob(JobKind.SEARCH), "search-1")
    world.run(AcquisitionJob(JobKind.GRAB), "grab-1")
    assert world.added == ["hash-9300001-1"]


def test_an_attempt_is_recorded_so_the_scheduled_search_waits_its_turn(world: _World) -> None:
    """A check that found nothing counts as a search: the scheduled pass an hour later does not ask again."""
    followed = world.follow()
    world.catalogue = _airing(_SHOW, 1)

    world.check()

    row = world.row(followed, 1)
    assert (row.status, row.attempts, row.last_search_at, row.last_search_outcome) == (
        "pending",
        1,
        _NOW,
        "no_candidates",
    )
    asked = len(world.searched)
    world.now += 3600
    world.run(AcquisitionJob(JobKind.SEARCH), "search-1")
    assert len(world.searched) == asked


@pytest.mark.parametrize(
    ("release", "limits", "cause"),
    [
        (_release(_SHOW, 1, size_gb=9.0), CostLimits(max_episode_gb=5, max_season_gb=50), RefusalCause.OVER_SIZE),
        (
            _release(_SHOW, 1, freeleech=False),
            CostLimits(freeleech_only=frozenset({"c411"})),
            RefusalCause.NOT_FREELEECH,
        ),
        (_release(_SHOW, 1, tag="VOSTFR"), NO_COST_LIMITS, RefusalCause.LANGUAGE),
    ],
    ids=["ceiling", "freeleech", "language"],
)
def test_what_a_limit_refuses_is_not_taken_and_says_why(
    world: _World, release: TrackerResult, limits: CostLimits, cause: RefusalCause
) -> None:
    """The size ceiling, a freeleech-only tracker and the language hold for a check as for the schedule."""
    world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.releases, world.limits = [release], limits

    assert world.check() == 0

    assert world.added == []
    assert world.figures() == {"enqueued": 1, "available": 0, "grabbed": 0, "unsearched": 0}
    (held,) = world.read().not_taken
    assert held.count == 1 and held.refusals is not None
    assert held.refusals.causes == {cause: 1}


def test_two_episodes_one_limit_refuses_are_one_reason(world: _World) -> None:
    """Said once, with the releases of both counted."""
    world.follow()
    world.catalogue = _airing(_SHOW, 1, 2)
    world.releases = [_release(_SHOW, 1, size_gb=9.0), _release(_SHOW, 2, size_gb=9.0)]
    world.limits = CostLimits(max_episode_gb=5, max_season_gb=50)

    world.check()

    (held,) = world.read().not_taken
    assert held.count == 2 and held.refusals is not None
    assert (held.refusals.max_release_size_gb, held.refusals.max_release_size_for) == (5, "episode")
    assert held.refusals.causes[RefusalCause.OVER_SIZE] == 2


def test_a_tracker_that_does_not_answer_ends_the_check_and_says_so(world: _World) -> None:
    """The search concluded nothing: the check fails with its cause, and no figure is left waiting."""
    world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.down = True

    assert world.check() == 1

    assert world.causes == [RunErrorCode.SEARCH_INCONCLUSIVE]
    assert [(step.name, step.status) for step in world.steps] == [("follow-detect", "success"), ("search", "error")]
    assert world.figures() == {"enqueued": 1, "available": 0, "grabbed": 0, "unsearched": 0}
    assert [held.inconclusive for held in world.read().not_taken] == [True]


def test_with_no_torrent_client_what_was_found_is_kept_and_the_reason_said(world: _World) -> None:
    """The client is down: the episode stays available for the scheduled grab, and the check says why."""
    followed = world.follow()
    world.catalogue = _airing(_SHOW, 1)
    world.releases = [_release(_SHOW, 1)]
    world.client = False

    assert world.check() == 1

    assert world.causes == [RunErrorCode.NO_TORRENT_CLIENT]
    assert world.row(followed, 1).status == "available"
    assert world.figures()["available"] == 1


def test_a_check_held_to_an_account_looks_at_its_own_follows_alone(world: _World) -> None:
    """An account that may pilot its own acquisitions triggers its own, and nobody else's."""
    mine = world.follow(_SHOW, account="acc-mine")
    theirs = world.follow(_OTHER, account="acc-theirs")
    world.catalogue = [*_airing(_SHOW, 1), *_airing(_OTHER, 1)]
    world.releases = [_release(_SHOW, 1), _release(_OTHER, 1)]

    world.check(account="acc-mine")

    assert world.added == ["hash-9300001-1"]
    assert world.row(mine, 1).status == "grabbed"
    assert world.store.wanted.list_for_followed(theirs, kind="episode") == []


def test_a_check_held_to_an_account_leaves_what_it_paused_itself(world: _World) -> None:
    """Another requester keeps the follow at work: the pause of the one who taps still holds for its own tap."""
    followed = world.follow(_SHOW, account="acc-theirs")
    world.store.requesters.upsert(
        FollowRequester(followed_id=followed, account_id="acc-mine", via="follow", floor=None, paused=True, since=_NOW)
    )
    world.catalogue = _airing(_SHOW, 1)
    world.releases = [_release(_SHOW, 1)]

    world.check(account="acc-mine")
    assert (world.searched, world.added) == ([], [])

    world.check("check-2", account="acc-theirs")
    assert world.added == ["hash-9300001-1"]


def _finished(show: MediaRef, *numbers: int) -> list[AiredEpisode]:
    """The whole first season of a show, over for a month.

    Args:
        show: The show.
        *numbers: Its episodes.

    Returns:
        Them.
    """
    return [_episode(show, number, _TODAY - timedelta(days=30)) for number in numbers]


def test_a_season_that_stands_for_an_older_request_is_left_to_the_schedule(world: _World) -> None:
    """Its pack would bring the episode another detection had asked for: the check does not search it."""
    followed = world.follow()
    world.catalogue = [_episode(_SHOW, 1, _TODAY - timedelta(days=30)), _episode(_SHOW, 2, _TODAY + timedelta(days=1))]
    world.run(AcquisitionJob(JobKind.DETECT))
    world.catalogue = _finished(_SHOW, 1, 2)

    assert world.check() == 0

    (season,) = world.store.wanted.list_for_followed(followed, kind="season")
    assert season.status == "pending" and season.last_search_at is None
    assert world.searched == []
    # One episode is new, the other was already asked for: the season row is no third medium.
    assert world.figures() == {"enqueued": 1, "available": 0, "grabbed": 0, "unsearched": 1}


def _pack(show: MediaRef) -> TrackerResult:
    """The pack of a show's whole first season.

    Args:
        show: The show.

    Returns:
        The release.
    """
    name = _TITLES[show].replace(" ", ".")
    return dataclasses.replace(
        _release(show, 0, size_gb=30.0),
        title=f"{name}.S01.MULTi.1080p.WEB.x264-DEMO",
        info_hash=payload("pack").info_hash,
    )


def test_a_season_the_library_holds_in_part_is_left_to_the_schedule(world: _World) -> None:
    """Its pack would bring the episodes the library kept, which this check did not detect: nothing is taken."""
    followed = world.follow()
    world.catalogue = _finished(_SHOW, 1, 2, 3, 4, 5, 6)
    world.owned = {(_SHOW, number) for number in (1, 2, 3)}
    world.releases = [_pack(_SHOW), *(_release(_SHOW, number) for number in range(1, 7))]

    assert world.check() == 0

    (season,) = world.store.wanted.list_for_followed(followed, kind="season")
    assert season.status == "pending" and season.last_search_at is None
    assert (world.searched, world.added) == ([], [])
    assert world.figures() == {"enqueued": 3, "available": 0, "grabbed": 0, "unsearched": 3}


def test_a_season_taken_whole_counts_its_episodes_and_not_itself(world: _World) -> None:
    """One pack for two episodes: two detected, two available, two taken."""
    world.follow()
    world.catalogue = _finished(_SHOW, 1, 2)
    world.releases = [_pack(_SHOW)]

    assert world.check() == 0

    assert world.added == ["pack"]
    assert world.figures() == {"enqueued": 2, "available": 2, "grabbed": 2, "unsearched": 0}


def test_a_season_deleted_since_it_was_acquired_is_taken_whole_again(world: _World) -> None:
    """The rows of its first acquisition are history, no older request: every episode is this check's own."""
    followed = world.follow()
    world.catalogue = _finished(_SHOW, 1, 2)
    world.releases = [_pack(_SHOW)]
    world.check()
    (season,) = world.store.wanted.list_for_followed(followed, kind="season")
    assert season.id is not None
    world.store.wanted.set_status(season.id, "done")
    world.added.clear()

    world.check("check-2")

    assert world.added == ["pack"]


def test_a_season_reopened_with_its_episodes_is_searched_and_counted_once(world: _World) -> None:
    """An abandoned season is reopened after its episodes were opened: one pack, and two media."""
    followed = world.follow()
    world.catalogue = _finished(_SHOW, 1, 2)
    world.check()
    (season,) = world.store.wanted.list_for_followed(followed, kind="season")
    assert season.id is not None
    world.store.wanted.set_status(season.id, "abandoned")
    world.releases = [_pack(_SHOW)]

    world.check("check-2")

    assert world.added == ["pack"]
    assert (world.read().counts or {})["resurrected"] == 0
    assert world.figures() == {"enqueued": 2, "available": 2, "grabbed": 2, "unsearched": 0}


def test_a_season_detected_whole_by_this_check_is_searched_as_one(world: _World) -> None:
    """Every episode of it is new: the season is what this check detected."""
    followed = world.follow()
    world.catalogue = _finished(_SHOW, 1, 2)

    world.check()

    (season,) = world.store.wanted.list_for_followed(followed, kind="season")
    assert season.last_search_at == _NOW
    assert [episode for _, _, episode in world.searched] == [None] * len(world.searched)
    assert world.searched
