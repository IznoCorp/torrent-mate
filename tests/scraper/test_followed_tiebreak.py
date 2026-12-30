"""A tie the operator's follow already settles is not asked (prod, The Odyssey 2026-12-12).

TMDB returned three « The Odyssey » 2026 films all scored 1.0; the scrape queued an
« ambiguous » decision and the download never reached Plex, although the operator
FOLLOWS TMDB 1368337. The follow's id must win the tie before the scrape asks, and
must never override a clear match nor degrade the decision the operator gets.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.scraper import tv_service
from personalscraper.scraper._match_score import MatchResult
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.movie_service import MovieServiceMixin
from personalscraper.scraper.run import _build_followed_ids
from personalscraper.scraper.tv_service import TvServiceMixin
from tests._follows import follow_of

FOLLOWED = 1368337
OTHER_A = 1698863
OTHER_B = 1756234


def _candidate(provider_id: int, score: float, provider: str = "tmdb") -> DecisionCandidate:
    """Build one scored « The Odyssey » 2026 candidate."""
    return DecisionCandidate(provider=provider, provider_id=provider_id, title="The Odyssey", year=2026, score=score)  # type: ignore[arg-type]


def _top_match(candidates: list[DecisionCandidate]) -> MatchResult:
    """The match the provider chain returns: the first candidate."""
    top = candidates[0]
    return MatchResult(
        api_id=top.provider_id, api_title=top.title, api_year=top.year, confidence=top.score, source=top.provider
    )


def _ids(db: Path) -> dict[str, frozenset[tuple[str, int]]]:
    """Run the real builder over the acquire store at *db*."""
    return _build_followed_ids(SimpleNamespace(acquire=AcquireConfig(db_path=db)))  # type: ignore[arg-type]


def _follow_movie(db: Path, tmdb_id: int = FOLLOWED, *, active: bool = True) -> dict[str, frozenset[tuple[str, int]]]:
    """Follow a movie in a real acquire store at *db*, then read the followed ids."""
    store = build_acquire_store(AcquireConfig(db_path=db))
    try:
        followed_id = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=tmdb_id), title="The Odyssey", added_at=1, kind="movie")
        )
        if not active:
            store.follow.set_active(followed_id, False)
    finally:
        store.close()
    return _ids(db)


def _scrape_movie(candidates: list[DecisionCandidate], ids: Any, tmp_path: Path) -> tuple[bool, ScrapeResult]:
    """Run the movie triage on *candidates* with the followed *ids*."""
    result = ScrapeResult(media_path=tmp_path / "The Odyssey (2026)", media_type="movie")
    accepted = MovieServiceMixin._select_best_candidate(
        SimpleNamespace(_followed_ids=ids, _held_ids={}),  # type: ignore[arg-type]
        _top_match(candidates),
        "The Odyssey",
        2026,
        result,
        candidates,
    )
    return accepted, result


class _MatchDecided(Exception):
    """Raised by the patched chain at the details fetch: the match is decided by then."""


def _scrape_show(candidates: list[DecisionCandidate], ids: Any, tmp_path: Path) -> ScrapeResult:
    """Run the TV lookup on *candidates* with the followed *ids*, up to the details fetch."""
    result = ScrapeResult(media_path=tmp_path / "The Rookie", media_type="tvshow")
    calls = {"n": 0}

    def _fake_chain(*_args: Any, **_kwargs: Any) -> tuple[MatchResult, list[DecisionCandidate]]:
        calls["n"] += 1
        if calls["n"] == 1:
            return _top_match(candidates), candidates
        raise _MatchDecided

    scraper = SimpleNamespace(_followed_ids=ids, _held_ids={}, _registry=None)
    with mock.patch.object(tv_service, "run_chain", _fake_chain):
        try:
            TvServiceMixin._lookup_series(scraper, "The Rookie", None, set(), result)  # type: ignore[arg-type]
        except _MatchDecided:
            pass
    return result


def test_followed_movie_wins_an_ambiguous_tie(tmp_path: Path) -> None:
    """An active follow's TMDB id settles a 1.0/1.0 tie: matched, not queued."""
    ids = _follow_movie(tmp_path / "acquire.db")
    candidates = [_candidate(OTHER_A, 1.0), _candidate(FOLLOWED, 1.0), _candidate(OTHER_B, 1.0)]

    accepted, result = _scrape_movie(candidates, ids, tmp_path)

    assert accepted is True
    assert result.action != "queued_for_decision"
    assert result.match is not None
    assert (result.match.source, result.match.api_id) == ("tmdb", FOLLOWED)


@pytest.mark.parametrize(
    ("scores", "followed_ids", "expected_match", "expected_trigger"),
    [
        # A clear non-followed winner is kept: the follow never overrides it.
        ([(OTHER_A, 1.0), (FOLLOWED, 0.93)], {FOLLOWED}, OTHER_A, None),
        # Set aside by its year alone, one year off, the followed film is still the one asked for.
        ([(OTHER_A, 1.0), (FOLLOWED, 0.94)], {FOLLOWED}, FOLLOWED, None),
        # A follow below the 1.0/1.0 tie is not in the tie: the tie is asked.
        ([(OTHER_A, 1.0), (OTHER_B, 1.0), (FOLLOWED, 0.90)], {FOLLOWED}, OTHER_A, "ambiguous"),
        # Two followed candidates in the tie: the operator picks.
        ([(OTHER_A, 1.0), (FOLLOWED, 1.0), (OTHER_B, 0.60)], {FOLLOWED, OTHER_A}, OTHER_A, "ambiguous"),
        # A followed winner under the high-confidence bar stays an ambiguous tie, every candidate kept.
        ([(OTHER_A, 0.82), (FOLLOWED, 0.78), (OTHER_B, 0.60)], {FOLLOWED}, OTHER_A, "ambiguous"),
    ],
    ids=[
        "clear-winner-kept",
        "set-aside-by-the-year",
        "follow-outside-tie",
        "two-followed",
        "followed-under-high-confidence",
    ],
)
def test_follow_never_makes_a_wrong_pick(
    tmp_path: Path,
    scores: list[tuple[int, float]],
    followed_ids: set[int],
    expected_match: int,
    expected_trigger: str | None,
) -> None:
    """The follow settles only a tie it alone sits in, above the high-confidence bar."""
    candidates = [_candidate(provider_id, score) for provider_id, score in scores]
    ids = {"movie": frozenset(("tmdb", provider_id) for provider_id in followed_ids)}

    accepted, result = _scrape_movie(candidates, ids, tmp_path)

    assert result.match is not None
    assert result.match.api_id == expected_match
    assert result.decision_trigger == expected_trigger
    assert accepted is (expected_trigger is None)
    if expected_trigger is not None:
        assert result.decision_candidates == candidates


def test_inactive_follow_is_ignored(tmp_path: Path) -> None:
    """An unfollowed movie's id does not settle the tie: it is asked."""
    ids = _follow_movie(tmp_path / "acquire.db", active=False)
    candidates = [_candidate(OTHER_A, 1.0), _candidate(FOLLOWED, 1.0), _candidate(OTHER_B, 1.0)]

    accepted, result = _scrape_movie(candidates, ids, tmp_path)

    assert ("tmdb", FOLLOWED) not in ids["movie"]
    assert accepted is False
    assert result.decision_trigger == "ambiguous"


def test_grabbed_episode_settles_a_show_tie(tmp_path: Path) -> None:
    """A grabbed wanted episode's TVDB id settles a tvshow tie; an abandoned row does not count."""
    db = tmp_path / "acquire.db"
    store = build_acquire_store(AcquireConfig(db_path=db))
    try:
        for tvdb_id, status in ((350665, "grabbed"), (999001, "abandoned")):
            # The follow a wanted row belongs to is paused: the active follows speak for their own
            # ids, and this test is about what the wanted rows alone settle.
            follow = follow_of(store, MediaRef(tvdb_id=tvdb_id))
            store.follow.set_active(follow, False)
            store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=tvdb_id),
                    kind="episode",
                    status=status,
                    enqueued_at=1,
                    followed_id=follow,
                )  # type: ignore[arg-type]
            )
    finally:
        store.close()
    ids = _ids(db)
    candidates = [
        _candidate(999001, 1.0, provider="tvdb"),
        _candidate(350665, 1.0, provider="tvdb"),
        _candidate(123456, 1.0, provider="tvdb"),
    ]

    result = _scrape_show(candidates, ids, tmp_path)

    assert ids["tvshow"] == frozenset({("tvdb", 350665)})
    assert result.action != "queued_for_decision"
    assert result.match is not None
    assert (result.match.source, result.match.api_id) == ("tvdb", 350665)
