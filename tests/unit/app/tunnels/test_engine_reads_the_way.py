"""The engine asks, searches and takes nothing that a journey brings already, a torrent added by hand included.

The operator adds a torrent by hand: no request names it, its journey alone says what it brings. The daily detection
opened a request beside it and the grab took a second release, which spends ratio.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem, WantedKind
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.composition import build_app_context
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.filed_index import index_owed
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Resumes, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.on_its_way import OnItsWay
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._aired import seed_aired

FILM, SHOW = MediaRef(tmdb_id=10_001), MediaRef(tvdb_id=81_189)
HASH = "a" * 40
TODAY = date(2026, 6, 1)
#: What a torrent added by hand brings, by the request it answers: its journey's key, and its files' episodes.
BY_HAND: dict[WantedKind, tuple[str, tuple[tuple[int, int], ...]]] = {
    "season": ("tvdb:81189", ((2, 1), (2, 2), (2, 3))),
    "episode": ("tvdb:81189", ((2, 1), (2, 2))),
    "movie": ("tmdb:10001", ()),
}
KINDS: list[WantedKind] = ["season", "episode", "movie"]


class _HoldsNothing:
    """The library holds nothing."""

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Answer the lookup.

        Args:
            media_ref: The work.
            kind: Its kind.
            season: Its season.
            episode: Its episode.

        Returns:
            Never held.
        """
        return False


#: The trackers did not answer: the request stands as it is, where a season nothing is found of goes by its episodes.
_UNANSWERED = SearchVerdict(disposition="retryable", outcome="trackers_unavailable", found=None)


@dataclass
class World:
    """Both databases, and the engine as the composition root wires it.

    Attributes:
        app: ``app.db``.
        acquire: ``acquire.db``.
        root: Where both are.
        trackers: What stands for the trackers and the client: every release asked of it is recorded.
    """

    app: AppStore
    acquire: ConcreteAcquireStore
    root: Path
    trackers: MagicMock

    def follow(self, kind: WantedKind) -> int:
        """Follow the film, or the show, its season 2 aired whole long ago.

        Args:
            kind: The request's kind.

        Returns:
            The follow.
        """
        film = kind == "movie"
        row = FollowedSeries(
            media_ref=FILM if film else SHOW, title="Nebula", added_at=1, kind="movie" if film else "show"
        )
        followed = self.acquire.follow.add(row)
        if not film:
            seed_aired(self.acquire, followed, [(2, number, None, f"2026-01-0{number}") for number in (1, 2, 3)], now=1)
        return followed

    def ask(self, kind: WantedKind, *, found: bool = False) -> int:
        """Follow the medium and write its request.

        Args:
            kind: The request's kind.
            found: Whether a search found a release to take.

        Returns:
            The request.
        """
        row = self.acquire.wanted.add(_request(kind, self.follow(kind)))
        if found:
            self.acquire.wanted.claim_for_search(row, 1)
            self.acquire.wanted.record_search_outcome(row, "available", 1)
            self.acquire.wanted.set_status(row, "available")
        return row

    def by_hand(self, kind: WantedKind, state: TunnelState = TunnelState.RUNNING, **facts: object) -> None:
        """Save the journey of a torrent added by hand: it names no request, no follow and no kind.

        Args:
            kind: The request it answers.
            state: Where the journey stands.
            facts: What else it holds.
        """
        key, carried = BY_HAND[kind]
        held: dict[str, object] = {"info_hash": HASH, "media_key": key, "carried": carried, "rung": Rung.VERIFY}
        held |= facts
        self.app.tunnels.save(
            Tunnel(id=TunnelId("by-hand"), created_at=1, updated_at=1, state=state, **held)  # type: ignore[arg-type]
        )

    def detect(self) -> list[tuple[str, int | None, int | None]]:
        """Run the daily detection.

        Returns:
            Every request that stands after it: its kind, season and episode.
        """
        episodes = [AiredEpisode(SHOW, 2, number, date(2026, 1, number)) for number in (1, 2, 3)]
        catalog = SeriesCatalog(None, SHOW, "Continuing", episodes)
        [followed] = self.acquire.follow.list_active()
        service = DetectService(
            store=self.acquire,
            ownership=_HoldsNothing(),
            registry=MagicMock(),
            event_bus=EventBus(),
            config=MagicMock(acquire=AcquireConfig()),
            on_its_way=self._reader(),
        )
        polled = [catalog] if followed.kind == "show" else []
        with patch("personalscraper.acquire.detect.poll_catalog", return_value=polled):
            service.run(series=None, dry_run=False, today=TODAY, now=2_000_000_000)
        return [
            (row.kind, row.season, row.episode)
            for row in self.acquire.wanted.list_pending()
            if row.followed_id == followed.id
        ]

    def engine(self) -> AcquisitionService:
        """Build the search and the grab.

        Returns:
            Their service.
        """
        return AcquisitionService(
            store=self.acquire,
            orchestrator=self.trackers,
            event_bus=EventBus(),
            config=MagicMock(acquire=AcquireConfig()),
            ownership=_HoldsNothing(),
            on_its_way=self._reader(),
        )

    def _reader(self) -> OnItsWay:
        """The one source every screen reads.

        Returns:
            It.
        """
        return OnItsWay(
            app_db=self.root / "app.db",
            acquire_db=self.root / "acquire.db",
            unindexed=lambda: index_owed(self.root),
        )


def _request(kind: WantedKind, followed: int) -> WantedItem:
    """A request of season 2, of its first episode or of the film.

    Args:
        kind: Which.
        followed: Its follow.

    Returns:
        It, not written.
    """
    return WantedItem(
        media_ref=FILM if kind == "movie" else SHOW,
        kind=kind,
        status="pending",
        enqueued_at=2_000_000_000,
        followed_id=followed,
        season=None if kind == "movie" else 2,
        episode=1 if kind == "episode" else None,
    )


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    """An empty world.

    Args:
        tmp_path: The test's directory.

    Yields:
        It.
    """
    trackers = MagicMock(spec=GrabOrchestrator)
    trackers.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    trackers.grab.return_value = GrabOutcome(disposition="retryable", reason="search_api_error")
    app = AppStore(tmp_path / "app.db")
    app.tunnels.get(TunnelId("none"))  # created now: a journey must not be what creates it
    acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield World(app, acquire, tmp_path, trackers)
    finally:
        acquire.close()
        app.close()


@pytest.mark.parametrize(
    ("kind", "asked"), [("season", []), ("episode", [("episode", 2, 3)]), ("movie", [])], ids=KINDS
)
def test_the_detection_asks_nothing_that_comes(
    world: World, kind: WantedKind, asked: list[tuple[str, int, int]]
) -> None:
    """A season or a film added by hand opens no request; beside two episodes of three, the last alone is asked."""
    world.follow(kind)
    world.by_hand(kind)
    assert world.detect() == asked


@pytest.mark.parametrize("by_a_person", [False, True], ids=["scheduled", "a person's ask"])
@pytest.mark.parametrize("kind", KINDS)
def test_the_search_leaves_what_comes(world: World, kind: WantedKind, by_a_person: bool) -> None:
    """A request written before the torrent was added by hand asks no tracker, « Chercher » tapped or not."""
    row = world.ask(kind)
    world.by_hand(kind)
    request = world.acquire.wanted.get(row)
    assert request is not None
    world.engine().run_search(followed_id=request.followed_id if by_a_person else None)
    world.trackers.search.assert_not_called()
    assert world.acquire.wanted.get(row) == request  # it waits as it was, for the journey's end


@pytest.mark.parametrize("kind", KINDS)
def test_the_grab_takes_no_second_release(world: World, kind: WantedKind) -> None:
    """A release found before the torrent was added by hand is not taken."""
    row = world.ask(kind, found=True)
    world.by_hand(kind)
    world.engine().run()
    world.trackers.grab.assert_not_called()
    left = world.acquire.wanted.get(row)
    assert left is not None and left.status == "available"


def test_a_season_one_episode_of_which_nothing_brings_is_searched(world: World) -> None:
    """Half a season added by hand refuses no season asked whole."""
    world.ask("season")
    world.by_hand("episode")
    world.trackers.search.return_value = _UNANSWERED
    world.engine().run_search()
    world.trackers.search.assert_called_once()


@pytest.mark.parametrize(
    ("by_hand", "given_up", "searches"),
    [(False, False, 2), (True, False, 1), (True, True, 2)],
    ids=["nothing comes", "its others come", "their release was given up"],
)
def test_an_episode_asks_no_whole_season_two_episodes_of_which_come(
    world: World, by_hand: bool, given_up: bool, searches: int, caplog: pytest.LogCaptureFixture
) -> None:
    """Missed twice, an episode has its season's pack looked for: not while a missing one of the season comes."""
    row = world.acquire.wanted.add(replace(_request("episode", world.follow("episode")), episode=3, attempts=1))
    if by_hand:
        world.by_hand("episode")
    if given_up:
        world.acquire.wanted.append_tried_hash(row, HASH)
    with caplog.at_level("INFO"):
        world.engine().run_search()
    assert world.trackers.search.call_count == searches
    assert ("already_coming" in caplog.text) is (searches == 1)


def test_the_composed_context_reads_what_comes(world: World, test_config: Config) -> None:
    """What every command and pass is built with reads the journeys, a torrent added by hand included."""
    world.follow("movie")
    acquire_config = test_config.acquire.model_copy(update={"db_path": world.root / "acquire.db"})
    config = test_config.model_copy(update={"acquire": acquire_config})
    config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(AppStore(config.app_db_path)) as app:
        app.tunnels.save(Tunnel(id=TunnelId("t"), created_at=1, updated_at=1, info_hash=HASH, media_key="tmdb:10001"))
    context = build_app_context(config, Settings(_env_file=None))  # type: ignore[call-arg]
    assert context.acquire is not None
    with closing(context.provider_registry), closing(context.acquire) as acquire:
        assert acquire.on_its_way is not None
        assert acquire.on_its_way.taken_now().brings(FILM)


@pytest.mark.parametrize(
    ("state", "facts"),
    [
        (TunnelState.DONE, {}),
        (TunnelState.CLOSED, {"closure_reason": ClosureReason.FILES_ABSENT, "closed_at": 2}),
        (TunnelState.DONE, {"rung": Rung.SCRAPE, "block_reason": BlockReason.IDENTITY_PENDING}),
        (
            TunnelState.BLOCKED,
            {
                "media_key": None,
                "carried": (),
                "block_reason": BlockReason.STEP_ERROR,
                "resumes": Resumes.HAND,
                "blocked_since": 2,
            },
        ),
    ],
    ids=["abandoned or quarantined", "closed", "left as it is", "not a medium"],
)
@pytest.mark.parametrize("kind", KINDS)
def test_a_journey_that_brings_nothing_holds_nothing_back(
    world: World, kind: WantedKind, state: TunnelState, facts: dict[str, object]
) -> None:
    """Ended without filing, or carrying no medium: the request is searched, and its release taken."""
    row = world.ask(kind)
    world.by_hand(kind, state, **facts)
    world.trackers.search.return_value = _UNANSWERED
    world.engine().run_search()
    world.trackers.search.assert_called_once()
    world.acquire.wanted.set_status(row, "available")
    world.engine().run()
    world.trackers.grab.assert_called_once()


def test_a_follow_whose_torrent_was_given_up_is_asked_again(world: World) -> None:
    """The detection reads the journey's end too."""
    world.follow("movie")
    world.by_hand("movie", TunnelState.DONE)
    assert world.detect() == [("movie", None, None)]


@pytest.mark.parametrize("filed", [True, False], ids=["filed, its Plex check owed", "given up, still in the staging"])
def test_a_replacement_asked_on_purpose_goes(world: World, filed: bool) -> None:
    """The copy to replace is a journey's own: it holds back no replacement of itself."""
    row = world.ask("movie", found=True)
    request = world.acquire.wanted.get(row)
    assert request is not None
    if filed:
        world.acquire.follow.set_replace_owned(request.followed_id)
        world.by_hand("movie", rung=Rung.PLEX, filed_path="/library/Nebula (2026)")
    else:
        world.acquire.wanted.append_tried_hash(row, HASH)
        world.by_hand("movie")
    world.engine().run()
    world.trackers.grab.assert_called_once()


@pytest.mark.parametrize("kind", KINDS)
def test_journeys_nobody_can_read_open_search_and_take_nothing(
    world: World, kind: WantedKind, caplog: pytest.LogCaptureFixture
) -> None:
    """Unreadable journeys are no « nothing is coming »: said in the log, and asked again once they answer."""
    followed = world.follow(kind)
    file = world.root / "app.db"
    world.app.close()
    whole = file.read_bytes()
    file.write_bytes(b"not a database" * 100)
    with caplog.at_level("WARNING"):
        assert world.detect() == []
    assert "acquire.arriving.unread" in caplog.text
    row = world.acquire.wanted.add(_request(kind, followed))
    world.trackers.search.return_value = _UNANSWERED
    world.engine().run_search()
    world.trackers.search.assert_not_called()
    file.write_bytes(whole)
    world.engine().run_search()
    world.trackers.search.assert_called_once()
    file.write_bytes(b"not a database" * 100)
    world.acquire.wanted.set_status(row, "available")
    world.engine().run()
    world.trackers.grab.assert_not_called()
