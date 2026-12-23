"""The contract's ``EpisodeCompleteness``: a kept episode says so, the others carry no key (row 866)."""

from __future__ import annotations

from personalscraper.app.acquisition.completeness import EpisodeCompleteness
from personalscraper.http_v1.models.acquisition import EpisodeCompletenessModel


def _episode(*, kept: bool) -> EpisodeCompleteness:
    """An acquiring episode, kept or not.

    Args:
        kept: Whether its torrent is kept for seeding only.

    Returns:
        The fact.
    """
    return EpisodeCompleteness(
        season=1, episode=2, title=None, air_date=None, state="acquiring", last_search_outcome=None, kept=kept
    )


def test_a_kept_episode_serves_kept() -> None:
    """The follow's sheet words it « gardé pour le partage seul » off this key."""
    body = EpisodeCompletenessModel.from_fact(_episode(kept=True)).model_dump(by_alias=True, exclude_unset=True)

    assert body["kept"] is True
    assert body["state"] == "acquiring"


def test_an_episode_not_kept_serves_no_key() -> None:
    """Served only when true: every other episode's body is unchanged."""
    body = EpisodeCompletenessModel.from_fact(_episode(kept=False)).model_dump(by_alias=True, exclude_unset=True)

    assert "kept" not in body
