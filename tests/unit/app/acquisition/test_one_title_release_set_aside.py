"""One title per medium, a film's awaited release, and an episode set aside by hand (rows 811, 813, § 3).

Three defects of what the follows say and do, driven through the real :class:`FollowService` on a real
acquire store, ``app.db`` and supervisor queue (:class:`FollowWorld`):

* row 811: a follow said its provider's title while the library said its folder's, for one medium;
* row 813: a film not released yet said no date, and read « unverified » or « pending »;
* § 3: a followed show's episode whose complete download is never filed had no act, and closing its row
  alone was undone by the next detection.

All titles are invented; the providers and the library index are fakes.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.app.acquisition.completeness import FollowCompleteness
from personalscraper.app.acquisition.follows import PAUSED_STATUS, FollowService, FollowView
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest, AppForbidden
from personalscraper.app.library.one_title import NO_LIBRARY_TITLES, OneTitle
from personalscraper.app.supervisor.model import JobKind
from personalscraper.app.trackers.media import follow_title, say_library_titles
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.follow_world import (
    ALICE,
    BOB,
    CADENCE,
    CAROL,
    OWNER,
    SEER,
    SYSTEM,
    TODAY,
    FollowWorld,
    actor,
)

SHOW = AcquisitionKey.parse("tvdb:990072")
FILM = AcquisitionKey.parse("tmdb:990813")
AHEAD = (TODAY + timedelta(days=80)).isoformat()


class _Index:
    """A library index holding the rows the test gives it; ``broken`` makes every read fail."""

    def __init__(self, *items: SimpleNamespace) -> None:
        self.items = list(items)
        self.broken = False
        self.reads = 0

    def reader(self) -> AbstractContextManager[_Index]:
        """Open a reader: the index itself."""
        if self.broken:
            raise RuntimeError("the index cannot be read")
        return nullcontext(self)

    def live_items(self) -> list[SimpleNamespace]:
        """The live rows, the most recently added first."""
        self.reads += 1
        return list(self.items)


def _held(kind: str, title: str, poster: bool = False, year: int | None = None, **ids: int | str) -> SimpleNamespace:
    """One row of the library index, its folder holding a poster file or not."""
    return SimpleNamespace(kind=kind, title=title, ids=ids, has_local_poster=poster, year=year)


class _Tmdb:
    """A TMDB fake answering one film's release."""

    def __init__(self, release_date: str | None, status: str | None) -> None:
        self.release_date = release_date
        self.status = status

    def get_movie(self, provider_id: int) -> object:
        """Answer the film's details."""
        return SimpleNamespace(
            title="Invented Sequel",
            year=None,
            overview=None,
            images=[],
            original_language=None,
            release_date=self.release_date,
            release_status=self.status,
        )


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store, the seeded roster and an empty queue."""
    built = FollowWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()
        say_library_titles(None)


def _service(world: FollowWorld, *, titles: OneTitle | None = None, tmdb: _Tmdb | None = None) -> FollowService:
    """The world's follow service, with the library's titles and the provider given."""
    return FollowService(
        never_taken=world._never_taken,
        open_store=world.open_store,
        open_ownership=lambda: world.ownership,
        app_store=world.app_store,
        runs=world.runs,
        owner=lambda: OWNER,
        system=lambda: SYSTEM,
        bus=world.bus,
        clock=lambda: world.clock,
        today=lambda: TODAY,
        cadence=CADENCE,
        titles=titles,
        clients=None if tmdb is None else (lambda: nullcontext((tmdb, object()))),
    )


def _only(views: list[FollowView]) -> FollowView:
    """The one follow read."""
    assert len(views) == 1
    return views[0]


def _followed_id(world: FollowWorld, key: AcquisitionKey, kind: str) -> int:
    """The rowid of the follow a key names."""
    rows = world.store.follow.find_all_by_ref(key.ref(), kind=kind)  # type: ignore[arg-type]
    assert len(rows) == 1 and rows[0].id is not None
    return rows[0].id


# ── row 811: one medium, one title ────────────────────────────────────────────────────────────────


class TestOneTitle:
    """A medium the library holds is said with the library's title wherever a read composes it."""

    def test_a_follow_the_library_holds_reads_the_librarys_title(self, world: FollowWorld) -> None:
        """« Pinky and the Brain » in Suivis, « Minus et Cortex » in the library: Suivis says the library's."""
        titles = OneTitle(_Index(_held("show", "Invented Mice (library)", tvdb=990072)), kept_s=0)
        follows = _service(world, titles=titles)

        created = follows.create(actor(ALICE), SHOW, title="Invented Mice (provider)", kind="show", year=None)

        assert created.title == "Invented Mice (library)"
        assert _only(follows.read_follows(actor(ALICE))).title == "Invented Mice (library)"
        # No stored row is rewritten: the trackers are still searched under the follow's own title.
        assert world.row(_followed_id(world, SHOW, "show")).title == "Invented Mice (provider)"

    def test_a_follow_the_library_holds_reads_the_librarys_year_and_keeps_its_own(self, world: FollowWorld) -> None:
        """Its sheet and its card say one year; the one a tracker's releases are told apart by is not rewritten."""
        key = AcquisitionKey.parse("tvdb:990072")
        titles = OneTitle(_Index(_held("show", "Invented Mice", year=1997, tvdb=990072)), kept_s=0)
        follows = _service(world, titles=titles)

        follows.create(actor(ALICE), key, title="Invented Mice", kind="show", year=1998, prime=False)

        assert _only(follows.read_follows(actor(ALICE))).year == 1997
        assert world.store.follow.get(_followed_id(world, key, "show")).year == 1998

    def test_a_follow_the_library_does_not_hold_keeps_its_own_title(self, world: FollowWorld) -> None:
        """Another medium's row, or a film of the same number, names nothing."""
        index = _Index(_held("show", "Another Show", tvdb=1), _held("movie", "A Film", tvdb=990072))
        follows = _service(world, titles=OneTitle(index, kept_s=0))

        created = follows.create(actor(ALICE), SHOW, title="Invented Mice (provider)", kind="show", year=None)

        assert created.title == "Invented Mice (provider)"

    def test_an_index_that_cannot_be_read_hides_no_follow(self, world: FollowWorld) -> None:
        """The follow's own title is said, and the next read asks the index again."""
        index = _Index(_held("show", "Invented Mice (library)", tvdb=990072))
        index.broken = True
        titles = OneTitle(index, kept_s=30)
        follows = _service(world, titles=titles)

        created = follows.create(actor(ALICE), SHOW, title="Invented Mice (provider)", kind="show", year=None)
        assert created.title == "Invented Mice (provider)"

        index.broken = False
        assert _only(follows.read_follows(actor(ALICE))).title == "Invented Mice (library)"

    def test_a_follow_draws_its_folders_poster_once_it_holds_one(self, world: FollowWorld) -> None:
        """The follow kept the French address; the folder holds another file, the one Plex shows: it draws that one."""
        index = _Index(_held("show", "Invented Mice", poster=False, tvdb=990072))
        follows = _service(world, titles=OneTitle(index, kept_s=0))
        follows.create(actor(ALICE), SHOW, title="Invented Mice", kind="show", year=None)
        kept = "https://img.test/kept.jpg"
        world.store.follow.merge_metadata(_followed_id(world, SHOW, "show"), poster_url=kept, overview=None, year=None)
        assert _only(follows.read_follows(actor(ALICE))).poster == kept

        index.items = [_held("show", "Invented Mice", poster=True, tvdb=990072, tmdb=5)]

        assert _only(follows.read_follows(actor(ALICE))).poster == "/api/v1/media/tvdb/990072/poster?kind=show"

    def test_the_torrents_reads_say_the_same_title(self, world: FollowWorld) -> None:
        """``follow_title``, which every read of the trackers package names a follow through, says the library's."""
        world.follows.create(actor(ALICE), SHOW, title="Invented Mice (provider)", kind="show", year=None)
        fid = _followed_id(world, SHOW, "show")
        assert follow_title(world.store, fid) == "Invented Mice (provider)"

        say_library_titles(OneTitle(_Index(_held("show", "Invented Mice (library)", tvdb=990072)), kept_s=0))

        assert follow_title(world.store, fid) == "Invented Mice (library)"

    def test_the_completeness_says_the_same_title(self, world: FollowWorld) -> None:
        """The follow's sheet reads the library's title too."""
        world.follows.create(actor(ALICE), SHOW, title="Invented Mice (provider)", kind="show", year=None)
        completeness = FollowCompleteness(
            open_store=world.open_store,
            open_ownership=lambda: world.ownership,
            owner=lambda: OWNER,
            today=lambda: TODAY,
            titles=OneTitle(_Index(_held("show", "Invented Mice (library)", tvdb=990072)), kept_s=0),
        )

        assert completeness.read(actor(ALICE), SHOW).title == "Invented Mice (library)"

    def test_one_read_of_the_library_serves_a_whole_queue(self) -> None:
        """Within the kept time the index is read once; a kind not named tries a show, then a film."""
        index = _Index(_held("movie", "A Film", tmdb=7), _held("show", "A Show", tvdb=7))
        clock = [0.0]
        titles = OneTitle(index, kept_s=30, clock=lambda: clock[0])

        first = titles.book()
        clock[0] = 29.0
        assert titles.book() is first
        clock[0] = 31.0
        assert titles.book() is not first
        assert index.reads == 2
        assert first.of(MediaRef(tvdb_id=7), None, "fallback") == "A Show"
        assert first.of(MediaRef(tmdb_id=7), "movie", "fallback") == "A Film"
        assert first.of(MediaRef(tmdb_id=8), "movie", "fallback") == "fallback"
        assert NO_LIBRARY_TITLES.of(None, None, "fallback") == "fallback"


# ── row 813: a film not released yet ─────────────────────────────────────────────────────────────


class TestFilmRelease:
    """A film's release is read at the follow, kept, served, and read as « announced »."""

    def test_a_film_followed_before_its_release_says_its_date(self, world: FollowWorld) -> None:
        """The release is kept at the follow; the card reads « announced », its date, and no next search."""
        follows = _service(world, tmdb=_Tmdb(AHEAD, "Post Production"))

        follows.create(actor(ALICE), FILM, title="Invented Sequel", kind="movie", year=None)
        # Its amorce run: the card no longer reads « vérification en cours ».
        world.settle_all()
        read = _only(follows.read_follows(actor(ALICE)))

        card = world.store.follow.card(_followed_id(world, FILM, "movie"))
        assert card is not None
        assert (card.release_date, card.unreleased) == (AHEAD, True)
        assert (read.status, read.release_date, read.release_undated) == ("announced", AHEAD, False)
        assert read.next_search_at is None

    def test_a_paused_film_keeps_its_date(self, world: FollowWorld) -> None:
        """Paused, it lost its date and announced a next search: the date is the film's, not the follow's."""
        follows = _service(world, tmdb=_Tmdb(AHEAD, "Post Production"))
        follows.create(actor(ALICE), FILM, title="Invented Sequel", kind="movie", year=None)
        world.settle_all()

        follows.set_pause(actor(ALICE), FILM, PAUSED_STATUS)
        read = _only(follows.read_follows(actor(ALICE)))

        assert (read.status, read.release_date, read.next_search_at) == (PAUSED_STATUS, AHEAD, None)

    def test_a_film_announced_with_no_date_says_so(self, world: FollowWorld) -> None:
        """The provider names no date and says the film is not released: « annoncé, date inconnue »."""
        follows = _service(world, tmdb=_Tmdb(None, "Planned"))

        follows.create(actor(ALICE), FILM, title="Invented Sequel", kind="movie", year=None)
        world.settle_all()
        read = _only(follows.read_follows(actor(ALICE)))

        assert (read.status, read.release_date, read.release_undated) == ("announced", None, True)

    def test_a_film_that_is_out_reads_as_before(self, world: FollowWorld) -> None:
        """A date that is past is a film that is out: no date is said, its own status stands."""
        follows = _service(world, tmdb=_Tmdb("1999-10-27", "Released"))

        follows.create(actor(ALICE), FILM, title="Invented Sequel", kind="movie", year=None)
        world.settle_all()
        read = _only(follows.read_follows(actor(ALICE)))

        assert read.status != "announced"
        assert (read.release_date, read.release_undated) == (None, False)

    def test_on_its_release_day_the_film_is_no_longer_announced(self, world: FollowWorld) -> None:
        """The date reached, the card says its own status again and a search is due."""
        follows = _service(world, tmdb=_Tmdb(TODAY.isoformat(), "Post Production"))

        follows.create(actor(ALICE), FILM, title="Invented Sequel", kind="movie", year=None)
        world.settle_all()
        read = _only(follows.read_follows(actor(ALICE)))

        assert read.status != "announced"
        assert read.release_date is None

    def test_a_provider_that_does_not_answer_leaves_the_follow_made(self, world: FollowWorld) -> None:
        """The release unread, the follow stands and the next detection reads it."""

        class _Down:
            def get_movie(self, provider_id: int) -> object:
                raise RuntimeError("provider has no answer")

        follows = _service(world, tmdb=_Down())  # type: ignore[arg-type]

        created = follows.create(actor(ALICE), FILM, title="Invented Sequel", kind="movie", year=None)

        card = world.store.follow.card(_followed_id(world, FILM, "movie"))
        assert card is not None and card.release_read_at is None
        assert created.release_date is None


# ── § 3: an episode set aside by hand ────────────────────────────────────────────────────────────


class TestEpisodeSetAside:
    """« Ne plus attendre cet épisode » ends one episode's request for good; « Reprendre » takes it back."""

    def _show(self, world: FollowWorld) -> int:
        """Alice's followed show, its queue settled; return its rowid."""
        world.follows.create(actor(ALICE), SHOW, title="Invented Show", kind="show", year=None)
        world.settle_all()
        return _followed_id(world, SHOW, "show")

    def test_the_stranded_episode_is_closed_marked_and_its_torrent_left(self, world: FollowWorld) -> None:
        """The row whose complete download is never filed is closed; the mark stands; no other row moves."""
        fid = self._show(world)
        stranded = world.episode(fid, 2, 5, "grabbed")
        other = world.episode(fid, 2, 6, "pending")
        world.never_taken = {f"{stranded:040x}"}

        world.follows.set_episode_aside(actor(ALICE), SHOW, 2, 5)

        assert world.status(stranded) == "abandoned"
        assert world.status(other) == "pending"
        assert world.store.set_aside.holds(fid, 2, 5) is True
        assert world.store.set_aside.holds(fid, 2, 6) is False
        # The torrent is the client's: the row keeps its hash, and nothing was asked but one read of the client.
        row = world.store.wanted.get(stranded)
        assert row is not None and row.grabbed_hash == f"{stranded:040x}"
        assert world.row(fid).removed_at is None

    def test_a_download_still_in_flight_is_left_to_land(self, world: FollowWorld) -> None:
        """A grabbed row the watch will still take is not closed: it lands and is filed."""
        fid = self._show(world)
        in_flight = world.episode(fid, 2, 5, "grabbed")

        world.follows.set_episode_aside(actor(ALICE), SHOW, 2, 5)

        assert world.status(in_flight) == "grabbed"
        assert world.store.set_aside.holds(fid, 2, 5) is True

    def test_neither_pass_claims_the_episode_until_it_is_resumed(self, world: FollowWorld) -> None:
        """A waiting row of the marked episode is not claimed for a search; resumed, it is."""
        fid = self._show(world)
        world.follows.set_episode_aside(actor(ALICE), SHOW, 2, 5)
        # What a detection that ignored the mark would have left: a waiting row of that episode.
        waiting = world.episode(fid, 2, 5, "pending")

        assert world.store.wanted.claim_for_search(waiting, int(world.clock)) is False

        world.follows.resume_season(actor(ALICE), SHOW, 2)

        assert world.store.set_aside.holds(fid, 2, 5) is False
        assert world.store.wanted.claim_for_search(waiting, int(world.clock)) is True

    def test_resuming_primes_the_follow_and_resuming_nothing_does_not(self, world: FollowWorld) -> None:
        """« Reprendre » asks the follow's prime when a mark was lifted, and nothing otherwise."""
        fid = self._show(world)
        world.follows.resume_season(actor(ALICE), SHOW, 2)
        assert world.primes() == []

        world.follows.set_episode_aside(actor(ALICE), SHOW, 2, 5)
        world.follows.resume_season(actor(ALICE), SHOW, 2)

        assert world.primes() == [fid]
        queued = world.runs.queue_view().acquisition_queued
        assert [request.job.kind for request in queued] == [JobKind.PRIME]

    def test_a_whole_season_is_set_aside_with_no_episode(self, world: FollowWorld) -> None:
        """No episode named: the season's own row is closed and every episode of it is covered."""
        fid = self._show(world)
        season = world.season_row(fid, 3)

        world.follows.set_episode_aside(actor(ALICE), SHOW, 3, None)

        assert world.status(season) == "abandoned"
        assert world.store.set_aside.holds(fid, 3, 9) is True

    def test_only_a_requester_or_a_pilot_of_every_acquisition_sets_aside(self, world: FollowWorld) -> None:
        """Bob did not ask for the show: refused, nothing written. Carol pilots every acquisition: taken."""
        fid = self._show(world)

        with pytest.raises(AppForbidden):
            world.follows.set_episode_aside(actor(BOB, role=SEER), SHOW, 2, 5)
        assert world.store.set_aside.holds(fid, 2, 5) is False

        world.follows.set_episode_aside(actor(CAROL), SHOW, 2, 5)
        assert world.store.set_aside.holds(fid, 2, 5) is True

    def test_a_film_has_no_episode_to_set_aside(self, world: FollowWorld) -> None:
        """A film's request ends by its own act: the episode act names the kind it refuses."""
        world.follows.create(actor(ALICE), FILM, title="Invented Film", kind="movie", year=2020)

        with pytest.raises(AppBadRequest):
            world.follows.set_episode_aside(actor(ALICE), FILM, 1, 1)

    def test_asking_the_season_whole_takes_its_marks_back(self, world: FollowWorld) -> None:
        """The person's newer word: a season asked by hand is no longer set aside."""
        from personalscraper.app.acquisition.seasons import HeldShow

        fid = self._show(world)
        world.follows.set_episode_aside(actor(ALICE), SHOW, 2, 5)
        world.shows.shows["tvdb:990072"] = HeldShow(
            title="Invented Show", year=2020, ref=SHOW.ref(), aired=frozenset({(2, 5)}), owned=frozenset()
        )

        world.seasons.ask(actor(ALICE), SHOW, 2)

        assert world.store.set_aside.holds(fid, 2, None) is False
