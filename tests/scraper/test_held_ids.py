"""What the scrape knows of the library when it judges a name (``_build_held_ids``), and what it writes of it."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.core.ownership import LiveTitles
from personalscraper.http_v1.models.decisions import DecisionCandidateModel
from personalscraper.indexer.ownership import IndexerOwnershipChecker
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.run import _build_held_ids, _candidate_row

_IDS = frozenset({("show", "tvdb", "78846"), ("show", "imdb", "tt0377260"), ("movie", "tmdb", "854")})
_READ = {"movie": frozenset({("tmdb", 854)}), "tvshow": frozenset({("tvdb", 78846)})}


@pytest.mark.parametrize(
    ("library", "expected"),
    [
        (LiveTitles(_IDS), _READ),
        (LiveTitles(_IDS, unknown="disks_unfinished"), _READ),
        (LiveTitles(unknown="index_missing"), {"movie": frozenset(), "tvshow": frozenset()}),
        (LiveTitles(unknown="unreadable"), {"movie": None, "tvshow": None}),
    ],
    ids=["read", "a disk unscanned", "no index yet", "unreadable"],
)
def test_the_library_s_ids_are_read_by_kind(
    library: LiveTitles, expected: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An index that cannot be read is told from one that holds nothing."""
    monkeypatch.setattr(IndexerOwnershipChecker, "live_titles", lambda _self: library)

    held = _build_held_ids(SimpleNamespace(indexer=SimpleNamespace(db_path=tmp_path / "library.db")))  # type: ignore[arg-type]

    assert held == expected


def test_a_library_file_that_is_no_database_is_unread(tmp_path: Path) -> None:
    """The real reader, on a damaged file."""
    damaged = tmp_path / "library.db"
    damaged.write_text("not a database" * 100)

    held = _build_held_ids(SimpleNamespace(indexer=SimpleNamespace(db_path=damaged)))  # type: ignore[arg-type]

    assert held == {"movie": None, "tvshow": None}


def test_a_candidate_says_it_is_held_only_when_it_is() -> None:
    """Stored and served: the key is left out otherwise, for a version without it refuses the candidate."""
    stranger = DecisionCandidate(provider="tvdb", provider_id=161511, title="Shameless (US)", year=2011, score=1.0)
    held = stranger.model_copy(update={"provider_id": 78846, "held": True})

    assert "held" not in _candidate_row(stranger)
    assert _candidate_row(held)["held"] is True
    assert DecisionCandidate.model_validate(_candidate_row(held)).held is True
    assert DecisionCandidateModel.from_candidate(held).held is True
    assert DecisionCandidateModel.from_candidate(stranger).held is None
