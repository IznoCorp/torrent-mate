"""The detect back-fill takes the least recently attempted follows first (row 950).

The back-fill heals at most ``_ORIGINAL_TITLE_BACKFILL_CAP`` follows per pass. A follow whose provider call
fails for good used to be retaken at every pass, so as many dead rows as the cap held every row behind them
out for ever. Each attempt, answered or failed, now stamps its row, and the rows are taken never-tried first,
then the longest untried. These tests drive a real store and a real :class:`DetectService`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire import detect as detect_module
from personalscraper.acquire.detect import DetectService, DetectStatus
from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

#: TMDB ids of the invented films; ``_tmdb_id(n)`` is the id of the n-th follow.
_FIRST_TMDB_ID = 880_000


def _tmdb_id(number: int) -> int:
    """Return the TMDB id of the *number*-th invented follow."""
    return _FIRST_TMDB_ID + number


class _Ownership:
    """Ownership stub: owns nothing."""

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        return False


class _Tmdb:
    """TMDB stand-in: answers ``fr`` for the ids it knows, fails for the others, and records each call."""

    def __init__(self, live: set[int], store: ConcreteAcquireStore | None = None) -> None:
        self._live = live
        self._store = store
        self.calls: list[int] = []
        #: The stamp the row held at the moment each call was made, by call.
        self.stamps_at_call: list[int | None] = []

    def get_movie(self, movie_id: int) -> SimpleNamespace:
        self.calls.append(movie_id)
        if self._store is not None:
            row = next(f for f in self._store.follow.list_active() if f.media_ref.tmdb_id == movie_id)
            self.stamps_at_call.append(row.original_backfill_attempted_at)
        if movie_id not in self._live:
            raise RuntimeError("provider has no answer")
        return SimpleNamespace(original_title="Original", year=None, original_language="fr")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _follow_films(store: ConcreteAcquireStore, count: int) -> list[int]:
    """Persist *count* active film follows with no original title nor language; return their ids in order."""
    return [
        store.follow.add(
            FollowedSeries(
                media_ref=MediaRef(tmdb_id=_tmdb_id(n)), title=f"Invented Film {n}", added_at=1, kind="movie"
            )
        )
        for n in range(1, count + 1)
    ]


def _detect(store: ConcreteAcquireStore, client: object, *, now: int) -> None:
    """Run one detect pass whose registry serves *client* as TMDB and as TVDB."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: (
        client if name in {"tmdb", "tvdb"} else (_ for _ in ()).throw(KeyError(name))
    )
    config = SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        result = DetectService(
            store=store, ownership=_Ownership(), registry=registry, event_bus=EventBus(), config=config
        ).run(series=None, dry_run=False, today=date(2024, 1, 1), now=now)
    assert result.status is DetectStatus.OK


def _row(store: ConcreteAcquireStore, followed_id: int) -> FollowedSeries:
    """Read a follow through the active list, the reader the back-fill is fed from."""
    return next(f for f in store.follow.list_active() if f.id == followed_id)


def test_a_live_row_behind_the_cap_of_dead_ones_is_healed_by_the_second_pass(store: ConcreteAcquireStore) -> None:
    """26 dead follows and a live one behind them: the cap of 25 held the live one out for ever before row 950."""
    ids = _follow_films(store, 27)
    live = ids[-1]
    tmdb = _Tmdb(live={_tmdb_id(27)})

    _detect(store, tmdb, now=100)
    assert _row(store, live).original_language is None, "the first pass spends its 25 places on the first 25 rows"

    _detect(store, tmdb, now=200)

    assert _row(store, live).original_language == "fr", "the second pass takes the rows the first never tried"
    stamps = [_row(store, followed_id).original_backfill_attempted_at for followed_id in ids]
    assert len(tmdb.calls) == 50, "each pass asks at most the cap of 25"
    assert stamps == [200] * 23 + [100, 100, 200, 200], "the never-tried two first, then the 23 first of the older ones"


def test_the_rows_are_taken_never_tried_first_then_the_longest_untried(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One place per pass: never tried, then the oldest stamp, a tie in id order."""
    monkeypatch.setattr(detect_module, "_ORIGINAL_TITLE_BACKFILL_CAP", 1)
    first, second, _third, fourth = _follow_films(store, 4)
    store.follow.mark_original_backfill_attempt(first, at=300)
    store.follow.mark_original_backfill_attempt(second, at=100)
    store.follow.mark_original_backfill_attempt(fourth, at=300)
    tmdb = _Tmdb(live=set())

    for now in range(1000, 1005):
        _detect(store, tmdb, now=now)

    assert tmdb.calls == [_tmdb_id(n) for n in (3, 2, 1, 4, 3)]


def test_a_failed_attempt_writes_the_stamp(store: ConcreteAcquireStore) -> None:
    """A provider with no answer leaves the language empty and stamps the attempt with the run's clock."""
    (dead,) = _follow_films(store, 1)

    _detect(store, _Tmdb(live=set()), now=100)

    row = _row(store, dead)
    assert row.original_language is None
    assert row.original_backfill_attempted_at == 100


def test_a_success_writes_the_language_and_the_stamp_and_a_healed_row_is_left_unstamped(
    store: ConcreteAcquireStore,
) -> None:
    """The answered row holds its language and its stamp; a row already healed is not asked, so not stamped."""
    asked, healed = _follow_films(store, 2)
    store.follow.merge_metadata(
        healed, poster_url=None, overview=None, year=None, original_title="Kept", original_language="en"
    )

    _detect(store, _Tmdb(live={_tmdb_id(1)}), now=100)

    assert (_row(store, asked).original_language, _row(store, asked).original_backfill_attempted_at) == ("fr", 100)
    assert _row(store, healed).original_backfill_attempted_at is None


def test_the_stamp_is_written_before_the_provider_is_asked(store: ConcreteAcquireStore) -> None:
    """A call that never returns still counts as an attempt: the row already holds the stamp when asked."""
    _follow_films(store, 1)
    tmdb = _Tmdb(live=set(), store=store)

    _detect(store, tmdb, now=100)

    assert tmdb.stamps_at_call == [100]


def test_a_stamp_that_cannot_be_written_does_not_abort_detect(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stamp is best-effort like the heal: a write failure logs, and the row is healed all the same."""
    (live,) = _follow_films(store, 1)

    def refuse(followed_id: int, *, at: int) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store.follow, "mark_original_backfill_attempt", refuse)

    _detect(store, _Tmdb(live={_tmdb_id(1)}), now=100)

    assert _row(store, live).original_language == "fr"


def test_a_tvdb_only_show_that_fails_is_stamped_and_the_next_pass_takes_the_other(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The TVDB-only path has its own cap: its dead show goes to the back of the line too."""
    monkeypatch.setattr(detect_module, "_ORIGINAL_TITLE_BACKFILL_CAP", 1)
    dead, live = (
        store.follow.add(
            FollowedSeries(media_ref=MediaRef(tvdb_id=770_000 + n), title=f"Invented Show {n}", added_at=1)
        )
        for n in (1, 2)
    )
    asked: list[int] = []

    class _Tvdb:
        def get_tv(self, tv_id: int) -> SimpleNamespace:
            asked.append(tv_id)
            if tv_id == 770_001:
                raise RuntimeError("provider has no answer")
            return SimpleNamespace(title="Invented Show 2", original_title="", original_language="fr")

    _detect(store, _Tvdb(), now=100)
    assert _row(store, dead).original_backfill_attempted_at == 100
    assert _row(store, live).original_language is None

    _detect(store, _Tvdb(), now=200)

    assert asked == [770_001, 770_002]
    assert _row(store, live).original_language == "fr"


def test_a_one_off_request_carries_its_stamp(store: ConcreteAcquireStore) -> None:
    """``list_requests`` feeds the back-fill too: it reads the stamp like ``list_active``."""
    (request,) = _follow_films(store, 1)
    store._ensure_open().execute(  # noqa: SLF001 — no public writer of the request scope exists
        "UPDATE followed_series SET scope = 'request' WHERE id = ?", (request,)
    )
    store.follow.mark_original_backfill_attempt(request, at=42)

    assert [r.original_backfill_attempted_at for r in store.follow.list_requests()] == [42]
