"""The follow of a show that is OVER ends as a film's does, once Plex holds it (the operator, 2026-12-29).

« Une série terminée, c'est une série annoncée terminée. Une série à jour, c'est une série où j'ai juste récupéré le
dernier épisode annoncé. Si la série n'a pas été annoncée comme terminée, alors elle n'est pas retirée. »

Over a ``tmp_path`` ``app.db``, acquire store and ``library.db``; the detection and the end of a journey are the real
ones, the provider's poll and the Plex server are faked. Every « it stays » case differs by ONE fact from the show that
leaves, so each holds the condition it names.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.events import SeriesUnfollowed
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.plex import PlexItem
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.follow_repository import FollowRepository
from personalscraper.app.acquisition.model import FollowId, Via
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.events import TunnelDone, identity_of
from personalscraper.app.tunnels.film_ending import FilmJourneys, FollowEnding
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.remarks import follow_remark_of
from personalscraper.app.tunnels.show_ending import EndedShows
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.ownership import IndexerOwnershipChecker
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests._aired import listed, seed_aired, seed_status
from tests.unit.app.library.world import FixtureIndex

_REF = MediaRef(tvdb_id=20_001)
_TODAY = date.today()
_LONG_AGO = _TODAY - timedelta(days=900)
_FOLDER = "series/Nebula"


@dataclass
class _Plex:
    """The Plex server: the episode files it lists, under the show's id, and what it was asked."""

    files: set[str] = field(default_factory=set)
    guids: list[str] = field(default_factory=lambda: ["tvdb://20001"])
    asked: list[Path] = field(default_factory=list)

    def show_under(self, folder: Path) -> tuple[PlexItem, frozenset[str]] | None:
        """Find the show under a folder.

        Args:
            folder: The folder.

        Returns:
            The show and its files; ``None`` when none is listed, as when Plex does not answer.
        """
        self.asked.append(folder)
        under = frozenset(name for name in self.files if name.startswith(f"{folder}/"))
        return (PlexItem("1", "Nebula", self.guids, [], []), under) if under else None


class _World:
    """A followed show, ended, whose two seasons of two episodes are held and listed by Plex."""

    def __init__(self, tmp_path: Path) -> None:
        """Build the stores and the show that leaves.

        Args:
            tmp_path: The test's directory.
        """
        self.app = AppStore(tmp_path / "app.db")
        self.config = AcquireConfig(db_path=tmp_path / "acquire.db")
        self.acquire: ConcreteAcquireStore = build_acquire_store(self.config)
        self.index = FixtureIndex(tmp_path / "library.db")
        self.item = self.index.item("Nebula", kind="show", tvdb="20001")
        for season in (1, 2):
            self.index.episodes(self.item, season, (1, 2), folder=f"{_FOLDER}/Saison {season:02d}")
        self.plex: _Plex | None = _Plex(
            {f"/d1/{_FOLDER}/Saison 0{season}/s{season}e{one}.mkv" for season in (1, 2) for one in (1, 2)}
        )
        self.status: str | None = "Ended"
        self.episodes: list[tuple[int, int, date | None]] = [
            (season, one, _LONG_AGO) for season in (1, 2) for one in (1, 2)
        ]
        self.undated: tuple[int, ...] = ()
        self.unread: tuple[int, ...] = ()
        self.answers = True
        self.bus = EventBus()
        self.said: list[SeriesUnfollowed] = []
        self.bus.subscribe(SeriesUnfollowed, self.said.append)
        self.follow = self.acquire.follow.add(FollowedSeries(media_ref=_REF, title="Nebula", added_at=1, kind="show"))
        self.ended = EndedShows(
            app_db=tmp_path / "app.db",
            index_db=tmp_path / "library.db",
            plex=lambda: self.plex,  # type: ignore[arg-type,return-value]
        )
        self.app_db, self.index_db = tmp_path / "app.db", tmp_path / "library.db"
        # ANOTHER SHOW'S JOURNEY, passed: ``app.db`` exists, as everywhere, and says nothing of this show.
        other = Tunnel(id=TunnelId("other"), created_at=1, updated_at=1, info_hash="c" * 40, media_key="tvdb:999")
        other.kind = TunnelKind.EPISODE
        other.advance(Rung.DISPATCH, 2)
        other.filed_path = "/d1/series/Other"
        other.advance(Rung.PLEX, 2)
        other.done(3)
        self.app.tunnels.save(other)

    def close(self) -> None:
        """Close the stores."""
        self.acquire.close()
        self.app.close()
        self.index.conn.close()

    def detect(self, *, dry_run: bool = False) -> list[DetectOutcome]:
        """Run one detection.

        Args:
            dry_run: Whether it writes nothing.

        Returns:
            What it decided.
        """
        service = DetectService(
            store=self.acquire,
            ownership=IndexerOwnershipChecker(self.index_db),
            registry=MagicMock(),
            event_bus=self.bus,
            config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
            journeys=FilmJourneys(self.app_db),
            ended_shows=self.ended,
        )
        catalog = SeriesCatalog(
            followed_id=self.follow,
            media_ref=_REF,
            series_status=self.status,
            episodes=[AiredEpisode(_REF, season, one, aired, "") for season, one, aired in self.episodes],
            undated_seasons=self.undated,
            unread_seasons=self.unread,
        )
        with patch("personalscraper.acquire.detect.poll_catalog", return_value=[catalog] if self.answers else []):
            result = service.run(series=None, dry_run=dry_run, today=_TODAY, now=int(time.time()))
        return [action.outcome for action in result.actions]

    @property
    def followed(self) -> bool:
        """Whether the show is still followed."""
        row = self.acquire.follow.get(self.follow)
        return row is not None and row.removed_at is None

    def journey(self, name: str = "tunnel-1", *, carried: bool = True) -> Tunnel:
        """Save a journey that filed the last episode and runs its Plex check.

        Args:
            name: Its id.
            carried: Whether it names the follow; else it is a torrent added by hand.

        Returns:
            The journey.
        """
        tunnel = Tunnel(
            id=TunnelId(name), created_at=1, updated_at=1, info_hash=name.rjust(40, "d"), media_key="tvdb:20001"
        )
        tunnel.kind = TunnelKind.EPISODE
        tunnel.season, tunnel.episode = 2, 2
        tunnel.followed_id = self.follow if carried else None
        tunnel.advance(Rung.DISPATCH, 2)
        tunnel.filed_path = f"/d1/{_FOLDER}"
        tunnel.advance(Rung.PLEX, 2)
        self.app.tunnels.save(tunnel)
        return tunnel

    def end(self, tunnel: Tunnel) -> None:
        """Pass a journey's last rung, as the rung runner does, what ends the follows listening.

        Args:
            tunnel: The journey.
        """
        FollowEnding(
            self.app.tunnels,
            lambda: build_acquire_store(self.config),
            FilmJourneys(self.app_db).on_their_way,
            self.ended,
            self.app_db.parent,
        ).subscribe(self.bus)
        tunnel.done(3)
        self.app.tunnels.save(tunnel)
        self.bus.emit(TunnelDone(**identity_of(tunnel)))

    def known(self, *, age_s: int = 0) -> None:
        """Keep the catalogue as a detection of some time ago wrote it.

        Args:
            age_s: How long ago, in seconds.
        """
        seed_aired(
            self.acquire,
            self.follow,
            [(season, one, None, aired.isoformat() if aired else "") for season, one, aired in self.episodes],
            now=int(time.time()) - age_s,
            undated_seasons=self.undated,
        )
        if self.status is not None:
            seed_status(self.acquire, self.follow, self.status)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """The show that leaves.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    built = _World(tmp_path)
    try:
        yield built
    finally:
        built.close()


@pytest.mark.parametrize("status", ["Ended", "Canceled"])
def test_a_show_already_over_and_in_plex_leaves_at_the_ordinary_pass(world: _World, status: str) -> None:
    """Filed long ago, with no journey: Plex lists every episode, the follow ends and it is said once."""
    world.status = status

    assert DetectOutcome.SHOW_ENDED in world.detect()

    assert not world.followed
    assert [event.media_ref for event in world.said] == [_REF]
    held = world.index.conn.execute("SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL").fetchone()
    assert held == (4,), "no file is touched"
    world.detect()
    assert len(world.said) == 1


def test_a_dry_run_says_the_show_would_leave_and_ends_nothing(world: _World) -> None:
    """The preview decides on the catalogue it has just read, none being kept yet, and writes nothing."""
    assert DetectOutcome.SHOW_ENDED in world.detect(dry_run=True)

    assert world.followed
    assert world.said == []
    assert listed(world.acquire, world.follow) == []


@pytest.mark.parametrize("reason", ["not over", "not in Plex", "a file gone", "an ask open", "a season asked"])
def test_a_dry_run_and_the_pass_after_it_keep_the_same_shows(world: _World, reason: str) -> None:
    """What keeps a show at the real pass keeps it in the preview."""
    if reason == "not over":
        _last_aired(world, 3)
    elif reason == "not in Plex":
        world.plex = _Plex(set())
    elif reason == "a file gone":
        world.index.conn.execute("UPDATE media_file SET deleted_at = 1 WHERE id = 1")
        world.index.conn.commit()
    else:
        one_episode = reason == "an ask open"
        world.acquire.wanted.add(
            WantedItem(
                media_ref=_REF,
                kind="episode" if one_episode else "season",
                season=3 if one_episode else 0,
                episode=1 if one_episode else None,
                status="pending",
                enqueued_at=1,
                followed_id=world.follow,
            )
        )

    assert DetectOutcome.SHOW_ENDED not in world.detect(dry_run=True)
    assert DetectOutcome.SHOW_ENDED not in world.detect()
    assert world.followed


def test_an_ask_the_library_answered_hides_nothing_in_a_dry_run(world: _World) -> None:
    """The real pass closes that ask first and ends the show: the preview says so too."""
    world.acquire.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="episode",
            season=1,
            episode=1,
            status="pending",
            enqueued_at=1,
            followed_id=world.follow,
        )
    )

    assert DetectOutcome.SHOW_ENDED in world.detect(dry_run=True)
    assert DetectOutcome.SHOW_ENDED in world.detect()


def _last_aired(world: _World, days: int) -> None:
    """Make the show a running one whose last episode aired some days ago (ahead when negative)."""
    world.status = "Continuing"
    world.episodes[-1] = (2, 2, _TODAY - timedelta(days=days))


@pytest.mark.parametrize("status", ["Continuing", "Returning Series"])
def test_a_show_between_two_seasons_leaves_after_a_month(world: _World, status: str) -> None:
    """A month with no episode, and none announced (the operator, 2027-01-02)."""
    _last_aired(world, 30)
    world.status = status

    assert DetectOutcome.SHOW_ENDED in world.detect(dry_run=True)
    assert DetectOutcome.SHOW_ENDED in world.detect()

    assert not world.followed
    assert len(world.said) == 1


@pytest.mark.parametrize("days", [29, 0, -1, -200])
def test_a_show_that_aired_lately_or_is_announced_stays(world: _World, days: int) -> None:
    """Less than a month of silence, or an episode dated ahead."""
    _last_aired(world, days)

    assert DetectOutcome.SHOW_ENDED not in world.detect(dry_run=True)
    world.detect()

    assert world.followed


def test_a_running_show_whose_next_season_has_no_date_stays(world: _World) -> None:
    """A season listed without a date is announced."""
    _last_aired(world, 400)
    world.undated = (3,)

    world.detect()

    assert world.followed


@pytest.mark.parametrize("status", [None, ""])
def test_a_show_whose_status_is_not_said_stays(world: _World, status: str | None) -> None:
    """Everything owned and in Plex, nothing announced for years: what the provider does not say proves nothing."""
    world.status = status

    assert DetectOutcome.SHOW_ENDED not in world.detect()

    assert world.followed
    assert world.said == []


def _joined(world: _World, *, account: str = "account-a", via: Via = Via.FOLLOW, at: int | None = None) -> None:
    """Follow the show as a person does in the application, the row it had kept."""
    follows = FollowRepository(world.acquire)
    follow = follows.get_by_id(FollowId(world.follow))
    assert follow is not None
    now = int(time.time()) - 60 if at is None else at
    owner = AccountId("account-owner")
    joined = (
        follow.followed_by(AccountId(account), now, owner=owner)
        if via is Via.FOLLOW
        else follow.with_requester(AccountId(account), via, now, owner=owner)
    )
    follows.save(joined, joined.in_force(lambda *_: True))


def _brought(world: _World, *, at: int) -> None:
    """An episode was asked for and came."""
    world.acquire.wanted.add(
        WantedItem(
            media_ref=_REF, kind="episode", season=1, episode=1, status="done", enqueued_at=at, followed_id=world.follow
        )
    )


def test_a_show_followed_again_for_its_next_season_stays(world: _World) -> None:
    """It left by itself; followed again whole, it can only be for what comes next, and its row is the former one."""
    _last_aired(world, 40)
    _joined(world, at=1)
    _brought(world, at=5)
    world.detect()
    assert not world.followed

    _joined(world)

    assert DetectOutcome.SHOW_ENDED not in world.detect(dry_run=True)
    world.detect()
    assert world.followed


def test_a_follow_joined_after_the_last_episode_stays_for_both(world: _World) -> None:
    """A has followed for years, B has come for the next season: the follow is one."""
    _last_aired(world, 40)
    _joined(world, at=1)
    _joined(world, account="account-b")

    world.detect()

    assert world.followed


def test_a_request_turned_into_a_follow_stays(world: _World) -> None:
    """A season asked once came, then the show was followed: the request's own asks count for nothing."""
    _last_aired(world, 400)
    world.acquire._ensure_open().execute("UPDATE followed_series SET scope = 'request', added_at = 2")
    _joined(world, via=Via.REQUEST, at=2)
    _brought(world, at=5)

    _joined(world)
    world.detect()

    assert world.followed


@pytest.mark.parametrize("undated", [(2,), (1, 2)])
def test_a_running_season_on_a_break_stays(world: _World, undated: tuple[int, ...]) -> None:
    """Its last episodes are listed without a date: they are announced."""
    _last_aired(world, 40)
    world.undated = undated

    assert DetectOutcome.SHOW_ENDED not in world.detect(dry_run=True)
    world.detect()

    assert world.followed


def test_a_show_followed_for_its_past_seasons_leaves_once_they_are_there(world: _World) -> None:
    """Followed after its last episode too, but to bring what was missing: it was brought."""
    _last_aired(world, 400)
    since = int(time.time()) - 86_400
    world.acquire._ensure_open().execute("UPDATE followed_series SET added_at = ?", (since,))
    world.acquire.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="episode",
            season=1,
            episode=1,
            status="done",
            enqueued_at=since + 60,
            followed_id=world.follow,
        )
    )

    world.detect()

    assert not world.followed


def test_a_status_the_provider_no_longer_says_keeps_the_show(world: _World) -> None:
    """« Ended » kept from an earlier pass is no word of this one: the provider names no status now, the show stays."""
    world.known()
    world.status = None

    world.detect()

    assert world.followed


def _dated_season(world: _World) -> None:
    """A new season is announced with its date, and its first episode came early."""
    world.index.episodes(world.item, 3, (1,), folder=f"{_FOLDER}/Saison 03")
    assert world.plex is not None
    world.plex.files.add(f"/d1/{_FOLDER}/Saison 03/s3e1.mkv")
    world.episodes.append((3, 1, _TODAY + timedelta(days=60)))


def _undated_season(world: _World) -> None:
    """A new season is listed, without a date."""
    world.undated = (3,)


def _unread_season(world: _World) -> None:
    """One season could not be read at the provider, after a pass that read them all."""
    world.known()
    world.unread = (2,)


def _silent_provider(world: _World) -> None:
    """The provider does not answer; the catalogue kept says the show over."""
    world.known()
    world.answers = False


def _missing_episode(world: _World) -> None:
    """The library lacks an aired episode."""
    world.episodes.append((2, 3, _LONG_AGO))


def _missing_undated_episode(world: _World) -> None:
    """The library lacks an episode the provider forgot to date."""
    world.episodes.append((2, 3, None))
    world.undated = (2,)


def _missing_episode_set_aside(world: _World) -> None:
    """The library lacks an aired episode a person stopped waiting for."""
    _missing_episode(world)
    world.acquire.set_aside.mark(world.follow, 2, 3, at=1, account_id="account-1")


def _deleted_file(world: _World) -> None:
    """An episode's file left the library."""
    world.index.conn.execute("UPDATE media_file SET deleted_at = 1 WHERE filename = 's1e1.mkv'")


def _open_ask(world: _World) -> None:
    """A release is on its way for a season held already."""
    row = world.acquire.wanted.add(
        WantedItem(media_ref=_REF, kind="season", status="pending", enqueued_at=1, followed_id=world.follow, season=0)
    )
    world.acquire.wanted.mark_grabbed(row, "e" * 40)


def _no_plex(world: _World) -> None:
    """No Plex server is wired."""
    world.ended = EndedShows(app_db=world.app_db, index_db=world.index_db, plex=lambda: None)


def _silent_plex(world: _World) -> None:
    """Plex does not answer, or does not know the folder."""
    assert world.plex is not None
    world.plex.files.clear()


def _episode_unseen(world: _World) -> None:
    """Plex has not taken the last episode in."""
    assert world.plex is not None
    world.plex.files.remove(f"/d1/{_FOLDER}/Saison 02/s2e2.mkv")


def _another_show(world: _World) -> None:
    """Plex took the folder for another show."""
    assert world.plex is not None
    world.plex.guids = ["tvdb://99"]


def _unreadable_index(world: _World) -> None:
    """``library.db`` cannot be read by the rule."""
    world.ended = EndedShows(
        app_db=world.app_db,
        index_db=world.index_db.with_name("absent.db"),
        plex=lambda: world.plex,  # type: ignore[arg-type,return-value]
    )


def _unreadable_journeys(world: _World) -> None:
    """``app.db`` cannot be read by the rule."""
    broken = world.app_db.with_name("broken.db")
    broken.write_text("no database")
    world.ended = EndedShows(
        app_db=broken,
        index_db=world.index_db,
        plex=lambda: world.plex,  # type: ignore[arg-type,return-value]
    )


def _journey_open(world: _World) -> None:
    """A journey still carries an episode to its Plex check, though Plex lists it."""
    world.journey()


def _journey_blocked(world: _World) -> None:
    """The last episode's Plex check waits for a person."""
    tunnel = world.journey(carried=False)
    tunnel.block(BlockReason.PLEX_MATCH, {}, 3)
    world.app.tunnels.save(tunnel)


def _paused(world: _World) -> None:
    """The follow is paused: the detection passes over it, as over a film's."""
    world.acquire.follow.set_active(world.follow, False)


@pytest.mark.parametrize(
    "change",
    [
        _dated_season,
        _undated_season,
        _unread_season,
        _silent_provider,
        _missing_episode,
        _missing_undated_episode,
        _missing_episode_set_aside,
        _deleted_file,
        _open_ask,
        _no_plex,
        _silent_plex,
        _episode_unseen,
        _another_show,
        _unreadable_index,
        _unreadable_journeys,
        _journey_open,
        _journey_blocked,
        _paused,
    ],
    ids=lambda change: change.__name__.strip("_"),
)
def test_an_ended_show_stays_on_any_doubt(world: _World, change) -> None:  # type: ignore[no-untyped-def]
    """One fact missing keeps the follow, and nothing is said."""
    change(world)

    assert DetectOutcome.SHOW_ENDED not in world.detect()

    assert world.followed
    assert world.said == []


@pytest.mark.parametrize("undated", [(0,), (1,), (2,), (0, 1, 2)])
def test_an_old_undated_episode_does_not_hold_an_ended_show(world: _World, undated: tuple[int, ...]) -> None:
    """A special, or an episode forgotten without a date in a season that aired, announces no new season."""
    world.undated = undated

    assert DetectOutcome.SHOW_ENDED in world.detect()


@pytest.mark.parametrize("carried", [True, False], ids=["its own request", "a torrent added by hand"])
def test_the_last_episode_s_passed_plex_check_ends_the_follow(world: _World, carried: bool) -> None:
    """As a film's: the end of the journey removes the follow, on its own Plex check, Plex not asked again."""
    world.known()

    world.end(world.journey(carried=carried))

    assert not world.followed
    assert len(world.said) == 1
    assert world.plex is not None and world.plex.asked == []


def test_a_show_whose_forgotten_episode_is_held_leaves_at_the_end_of_its_journey(world: _World) -> None:
    """Its catalogue dates neither episode of its last season: both have aired, both are held."""
    world.episodes[2:] = [(2, 1, None), (2, 2, None)]
    world.known()

    world.end(world.journey())

    assert not world.followed


def test_a_paused_show_leaves_at_the_end_of_its_own_journey(world: _World) -> None:
    """As a film's: the pass skips a paused follow, but the journey that carries it still ends it."""
    world.known()
    _paused(world)

    world.end(world.journey())

    assert not world.followed


def test_a_journey_ending_while_another_runs_keeps_the_follow(world: _World) -> None:
    """The last of two journeys ends it."""
    world.known()
    first, second = world.journey("tunnel-1"), world.journey("tunnel-2")

    world.end(first)
    assert world.followed

    second.done(4)
    world.app.tunnels.save(second)
    world.bus.emit(TunnelDone(**identity_of(second)))
    assert not world.followed


def test_a_journey_ends_no_show_on_an_old_catalogue(world: _World) -> None:
    """The provider is not asked at a journey's end: a catalogue of last week may ignore a new season."""
    world.known(age_s=7 * 86_400)

    world.end(world.journey())

    assert world.followed


def test_a_running_show_stays_at_the_end_of_its_journey(world: _World) -> None:
    """Up to date is not over, at the end of a journey either."""
    _last_aired(world, 3)
    world.known()

    world.end(world.journey())

    assert world.followed


def test_a_journey_abandoned_at_its_check_proves_nothing(world: _World) -> None:
    """A filed journey closed without its Plex check: Plex itself is asked, and decides."""
    tunnel = world.journey()
    tunnel.close(ClosureReason.FILES_ABSENT, None, 3)
    world.app.tunnels.save(tunnel)
    _episode_unseen(world)

    world.detect()
    assert world.followed

    assert world.plex is not None
    world.plex.files.add(f"/d1/{_FOLDER}/Saison 02/s2e2.mkv")
    assert DetectOutcome.SHOW_ENDED in world.detect()


def test_what_a_person_asks_while_plex_answers_stands(world: _World) -> None:
    """An ask opened between the reading and the removal keeps the follow."""
    plex = world.plex
    assert plex is not None
    answer = plex.show_under

    def slowly(folder: Path) -> tuple[PlexItem, frozenset[str]] | None:
        _open_ask(world)
        return answer(folder)

    plex.show_under = slowly  # type: ignore[method-assign]

    world.detect()

    assert world.followed


def test_a_show_that_comes_back_is_followed_again(world: _World) -> None:
    """Followed again by hand once a season is announced, it stands and is not taken out."""
    world.detect()
    assert not world.followed
    _dated_season(world)
    world.follow = world.acquire.follow.add(FollowedSeries(media_ref=_REF, title="Nebula", added_at=2, kind="show"))

    world.detect()

    assert world.followed


def test_a_journey_that_ended_a_show_s_follow_keeps_it_to_say(world: _World) -> None:
    """Only the log said it (the replay of 2026-12-29): the journey's line in the history names the show."""
    world.known()

    world.end(world.journey())

    said = follow_remark_of(world.app_db.parent, TunnelId("tunnel-1"))
    assert said == (StepReason(StepReasonCode.FOLLOW_SHOW_ENDED, {"name": "Nebula"}),)


def test_a_journey_that_ends_no_follow_has_nothing_to_say(world: _World) -> None:
    """A running show stays: saying it left would be false."""
    _last_aired(world, 3)
    world.known()

    world.end(world.journey())

    assert follow_remark_of(world.app_db.parent, TunnelId("tunnel-1")) == ()


@pytest.mark.parametrize("other_leaves", [False, True])
def test_a_show_somebody_keeps_stays_until_a_new_episode(world: _World, other_leaves: bool) -> None:
    """« Garder » holds the follow through the detection, whatever else kept it until then, and no longer than asked."""
    world.status = "Continuing"
    _joined(world, account="alice", at=1)
    if other_leaves:
        _joined(world, account="bob")
    world.acquire.long_waits.keep(world.follow, "alice", _LONG_AGO, at=int(time.time()) - 60)
    if other_leaves:
        world.acquire.requesters.delete(world.follow, "bob")

    assert DetectOutcome.SHOW_ENDED not in world.detect(dry_run=True)
    world.detect()
    assert world.followed

    world.episodes[-1] = (2, 2, _LONG_AGO + timedelta(days=100))
    world.detect()
    assert not world.followed


@pytest.mark.parametrize("case", ["ended", "left", "followed again since"])
def test_an_answer_that_no_longer_speaks_holds_nothing(world: _World, case: str) -> None:
    """An ended show leaves as ever; the answer of who left, or given before following again, is not one."""
    world.status = "Ended" if case == "ended" else "Continuing"
    # Since before the last episode, which alone would keep the follow.
    since = int(time.time()) - 950 * 86_400
    _joined(world, account="alice", at=since)
    at = since - 60 if case == "followed again since" else int(time.time()) - 60
    world.acquire.long_waits.keep(world.follow, "bob" if case == "left" else "alice", _LONG_AGO, at=at)

    world.detect()

    assert not world.followed
