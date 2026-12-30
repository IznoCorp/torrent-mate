"""A followed film keeps its release date, and is not searched before it (row 813).

No store held a film's release date: a film followed before its release read « cherché, rien trouvé » and
every pass searched the trackers for a film none can hold. The provider's answer is now kept on the
follow's row (migration 052), read by the detection for the rows that never had it and again while the
film is ahead, and the search pass leaves a film whose date is ahead alone, unless a person asks the
search of that one acquisition in its last month. These tests drive a real store, a real
:class:`DetectService` and a real :class:`AcquisitionService`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, create_autospec, patch

import pytest

from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import FollowCard, FollowedSeries, WantedItem
from personalscraper.acquire.film_release import Awaited, FilmRelease, awaited_of, film_release_of
from personalscraper.acquire.orchestrator import GrabOrchestrator, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.metadata._tmdb_parsers import parse_media_details
from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_TMDB_ID = 990_001
_REF = MediaRef(tmdb_id=_TMDB_ID)
_TODAY = date(2026, 12, 26)
#: The passes' clock: noon of :data:`_TODAY`, local time.
_NOW = 1_798_282_800
_DAY = 24 * 3600


class _Ownership:
    """Ownership stub: the library holds nothing."""

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Answer « not owned » for everything."""
        return False


class _Tmdb:
    """TMDB stand-in: answers one film's release and records each call."""

    def __init__(self, release_date: str | None, status: str | None) -> None:
        self.release_date = release_date
        self.status = status
        self.calls = 0

    def get_movie(self, movie_id: int) -> SimpleNamespace:
        """Answer the film's details."""
        self.calls += 1
        return SimpleNamespace(
            original_title="Invented", year=None, original_language="fr",
            release_date=self.release_date, release_status=self.status,
        )  # fmt: skip


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _follow(store: ConcreteAcquireStore) -> int:
    """Add the followed film, its original title and language healed; return its rowid."""
    fid = store.follow.add(
        FollowedSeries(
            media_ref=_REF,
            title="Invented Film",
            added_at=1,
            kind="movie",
            original_title="Invented",
            original_language="fr",
        )  # fmt: skip
    )
    return fid


def _detect(store: ConcreteAcquireStore, tmdb: _Tmdb, *, now: int = _NOW, today: date = _TODAY) -> None:
    """Run one detect pass whose registry serves *tmdb*."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: tmdb
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        DetectService(
            store=store,
            ownership=_Ownership(),
            registry=registry,
            event_bus=EventBus(),
            config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),
        ).run(series=None, dry_run=False, today=today, now=now)


def _card(store: ConcreteAcquireStore, fid: int) -> FollowCard:
    """The follow's card facts."""
    card = store.follow.card(fid)
    assert card is not None
    return card


def _search_service(store: ConcreteAcquireStore) -> tuple[AcquisitionService, MagicMock]:
    """Build an acquisition service over a mock orchestrator whose search finds nothing."""
    orch = MagicMock(spec=GrabOrchestrator)
    orch.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    config = MagicMock()
    config.acquire = AcquireConfig()
    return AcquisitionService(store=store, orchestrator=orch, event_bus=MagicMock(), config=config), orch  # type: ignore[arg-type]


def _want(store: ConcreteAcquireStore, fid: int) -> int:
    """Add the film's pending wanted row."""
    return store.wanted.add(
        WantedItem(media_ref=_REF, kind="movie", status="pending", enqueued_at=_NOW - 3600, followed_id=fid)
    )


# --- what the provider answers -------------------------------------------------


def test_tmdb_details_carry_a_films_release_date_and_status() -> None:
    """The parser keeps TMDB's ``release_date`` and ``status`` of a film; a show keeps neither."""
    film = parse_media_details(
        {"id": 1, "title": "F", "release_date": "2027-03-12", "status": "Post Production"}, "tmdb"
    )
    show = parse_media_details({"id": 2, "name": "S", "first_air_date": "2020-01-01", "status": "Ended"}, "tmdb")

    assert (film.release_date, film.release_status) == ("2027-03-12", "Post Production")
    assert (show.release_date, show.release_status) == (None, None)


def test_a_release_is_read_from_the_details() -> None:
    """A date that parses is kept; a status other than « Released » is a film not released."""
    assert film_release_of(SimpleNamespace(release_date="2027-03-12", release_status="Post Production")) == FilmRelease(
        "2027-03-12", True
    )
    assert film_release_of(SimpleNamespace(release_date="", release_status="Planned")) == FilmRelease(None, True)
    assert film_release_of(SimpleNamespace(release_date="1999-10-27", release_status="Released")) == FilmRelease(
        "1999-10-27", False
    )
    assert film_release_of(SimpleNamespace(release_date="not a date", release_status=None)) == FilmRelease(None, False)
    assert film_release_of(object()) == FilmRelease(None, False)
    # No status beside a date: the date alone tells.
    assert film_release_of(SimpleNamespace(release_date="2027-03-12", release_status=None)) == FilmRelease(
        "2027-03-12", True
    )


# --- the detection keeps it ----------------------------------------------------


def test_detection_reads_the_release_of_a_film_that_never_had_it(store: ConcreteAcquireStore) -> None:
    """An existing film follow has its release date read at its next detection, and kept."""
    fid = _follow(store)
    assert _card(store, fid).release_read_at is None

    _detect(store, _Tmdb("2027-03-12", "Post Production"))

    card = _card(store, fid)
    assert (card.release_date, card.unreleased, card.release_read_at) == ("2027-03-12", True, _NOW)
    assert awaited_of(card.release_date, card.unreleased, _TODAY) == Awaited("2027-03-12")


def test_a_released_film_is_read_once(store: ConcreteAcquireStore) -> None:
    """A film that is out is not asked about again, a day or a year later."""
    fid = _follow(store)
    tmdb = _Tmdb("1999-10-27", "Released")
    _detect(store, tmdb)

    _detect(store, tmdb, now=_NOW + 400 * _DAY)

    assert tmdb.calls == 1
    card = _card(store, fid)
    assert awaited_of(card.release_date, card.unreleased, _TODAY) is None


def test_an_unreleased_film_is_read_again_a_day_later_and_its_new_date_kept(store: ConcreteAcquireStore) -> None:
    """A date moves: within the day the provider is not asked, a day later its answer replaces the date kept."""
    fid = _follow(store)
    tmdb = _Tmdb("2027-03-12", "Post Production")
    _detect(store, tmdb)
    _detect(store, tmdb, now=_NOW + 3600)
    assert tmdb.calls == 1

    tmdb.release_date = "2027-06-01"
    _detect(store, tmdb, now=_NOW + _DAY)

    assert tmdb.calls == 2
    assert _card(store, fid).release_date == "2027-06-01"


def test_a_film_announced_with_no_date_reads_announced_undated(store: ConcreteAcquireStore) -> None:
    """The provider announces the film and names no date: that is kept apart from an old film with no date."""
    fid = _follow(store)

    _detect(store, _Tmdb(None, "Planned"))

    card = _card(store, fid)
    assert awaited_of(card.release_date, card.unreleased, _TODAY) == Awaited(None)


def test_a_provider_that_fails_leaves_the_film_to_the_next_pass(store: ConcreteAcquireStore) -> None:
    """A failed read is no answer: nothing is written and the next pass asks again."""
    fid = _follow(store)
    tmdb = create_autospec(TMDBClient, instance=True)
    tmdb.get_movie.side_effect = RuntimeError("provider has no answer")

    _detect(store, tmdb)

    assert _card(store, fid).release_read_at is None


# --- the search pass waits for it ------------------------------------------------


def test_the_search_pass_does_not_search_a_film_before_its_release(store: ConcreteAcquireStore) -> None:
    """A film whose date is ahead keeps its row waiting, unclaimed: no tracker is asked for it."""
    fid = _follow(store)
    wid = _want(store, fid)
    store.follow.set_release(fid, release_date="2027-03-12", unreleased=True, read_at=_NOW)
    service, orch = _search_service(store)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        summary = service.run_search()

    orch.search.assert_not_called()
    row = store.wanted.get(wid)
    assert row is not None
    assert (row.status, row.attempts, row.last_search_at) == ("pending", 0, None)
    assert summary.skipped == 1


def test_the_search_a_person_asks_runs_before_the_release(store: ConcreteAcquireStore) -> None:
    """« Chercher maintenant » on a film out within the month searches it: another country may have it first."""
    fid = _follow(store)
    _want(store, fid)
    store.follow.set_release(fid, release_date="2027-01-12", unreleased=True, read_at=_NOW)
    service, orch = _search_service(store)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        service.run_search(followed_id=fid, before_release=True)

    orch.search.assert_called_once()


def test_the_search_pass_takes_the_film_on_its_release_day(store: ConcreteAcquireStore) -> None:
    """On the date, and with no date at all, the film is searched as any other row."""
    fid = _follow(store)
    _want(store, fid)
    store.follow.set_release(fid, release_date=_TODAY.isoformat(), unreleased=True, read_at=_NOW)
    service, orch = _search_service(store)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        service.run_search()

    orch.search.assert_called_once()


@pytest.mark.parametrize(("out_for", "searched"), [(40, True), (200, False)], ids=["just out", "long out"])
def test_a_film_asked_long_ago_is_searched_every_day_the_months_after_its_release(
    store: ConcreteAcquireStore, out_for: int, searched: bool
) -> None:
    """Asked eight months ago, searched yesterday: its copies are appearing, whatever the age of the request."""
    fid = _follow(store)
    released = _TODAY - timedelta(days=out_for)
    store.follow.set_release(fid, release_date=released.isoformat(), unreleased=False, read_at=_NOW)
    store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="movie",
            status="pending",
            enqueued_at=_NOW - 240 * _DAY,
            last_search_at=_NOW - _DAY + 20,
            followed_id=fid,
        )
    )
    service, orch = _search_service(store)

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        service.run_search()

    assert orch.search.called is searched
