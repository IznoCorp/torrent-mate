"""``RankingPreview.known_trackers``: the configured trackers a tracker-keyed criterion is offered."""

from __future__ import annotations

from personalscraper.app.acquisition.ranking import RankingPreview


def test_the_known_trackers_are_the_configured_ones_sorted() -> None:
    """The names come back sorted, whatever order the configuration listed them in."""
    preview = RankingPreview(standing_of=lambda _tracker: None, known_trackers=["draupnirr", "c411"])

    assert preview.known_trackers == ("c411", "draupnirr")


def test_no_configured_tracker_is_an_empty_roster() -> None:
    """With none configured the roster is empty, never missing."""
    assert RankingPreview(standing_of=lambda _tracker: None).known_trackers == ()


def test_no_sample_title_carries_an_english_aside() -> None:
    """Journeys of 2026-12-25: three sample titles ended in « (low seed) », « (leech trap) », « (FL low seed) ».

    A sample's title is a release name and its tracker, drawn as served in a French interface: what makes the
    sample telling is in its figures, which the preview words.
    """
    from personalscraper.app.acquisition import ranking  # noqa: PLC0415

    assert [sample.title for sample in ranking._SAMPLES if "(" in sample.title] == []
