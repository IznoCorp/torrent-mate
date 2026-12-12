"""A tie the operator's follow already settles is not asked (prod, L'Odyssée 2026-12-12).

TMDB returned three « The Odyssey » 2026 films all scored 1.0; the scrape queued an
« ambiguous » decision and the download never reached Plex, although the operator
FOLLOWS TMDB 1368337. The follow's id must win the tie before the scrape asks.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.scraper._match_score import MatchResult
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.movie_service import MovieServiceMixin
from personalscraper.scraper.run import _build_followed_ids


def test_followed_movie_wins_an_ambiguous_tie(tmp_path: Path) -> None:
    """An active follow's TMDB id settles a 1.0/1.0 tie: matched, not queued."""
    db = tmp_path / "acquire.db"
    store = build_acquire_store(AcquireConfig(db_path=db))
    try:
        store.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=1368337), title="L'Odyssée", added_at=1, kind="movie")
        )
    finally:
        store.close()
    followed_ids = _build_followed_ids(SimpleNamespace(acquire=AcquireConfig(db_path=db)))  # type: ignore[arg-type]

    candidates = [
        DecisionCandidate(provider="tmdb", provider_id=1698863, title="The Odyssey", year=2026, score=1.0),
        DecisionCandidate(provider="tmdb", provider_id=1368337, title="L'Odyssée", year=2026, score=1.0),
        DecisionCandidate(provider="tmdb", provider_id=1756234, title="The Odyssey", year=2026, score=1.0),
    ]
    top = MatchResult(api_id=1698863, api_title="The Odyssey", api_year=2026, confidence=1.0, source="tmdb")
    result = ScrapeResult(media_path=tmp_path / "The Odyssey (2026)", media_type="movie")
    scraper = SimpleNamespace(_followed_ids=followed_ids)

    accepted = MovieServiceMixin._select_best_candidate(
        scraper,  # type: ignore[arg-type]
        top,
        "The Odyssey",
        2026,
        result,
        candidates,
    )

    assert accepted is True
    assert result.action != "queued_for_decision"
    assert result.match is not None
    assert (result.match.source, result.match.api_id) == ("tmdb", 1368337)
