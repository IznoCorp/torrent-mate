"""A year-like word of a film's title is a distinct word (row 861).

With no wanted year, the movie guard asks a release's title to be one known title
word for word, articles and years aside (row 851). Dropping every 19xx / 20xx word on
BOTH sides let a sequel named with a number keep its first film: wanted « Glass Runner
2049 » kept ``Glass.Runner.1982…``. A year-like word may now be left out of a known
title only when it equals the release's parsed year (the « Title (2009) » spelling
against ``Title.2009…``), and never out of the release's parsed title.

Every title and group below is invented.
"""

from __future__ import annotations

import pytest

from personalscraper.acquire.orchestrator import filter_to_movie
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.core.units import ByteSize


def _result(title: str) -> TrackerResult:
    """A release with only the field the guard reads, its name.

    Args:
        title: The release's name.

    Returns:
        The release.
    """
    return TrackerResult(
        provider="c411", tracker_id=title[:8], title=title, size=ByteSize(4_000_000_000), seeders=10, leechers=0
    )


def _kept(wanted: str, release: str) -> bool:
    """Tell whether the undated film *wanted* keeps *release*.

    Args:
        wanted: The film's known title.
        release: The release's name.

    Returns:
        ``True`` when the guard keeps the release.
    """
    result = _result(release)
    return filter_to_movie([result], [wanted], None) == [result]


class TestYearWordIsDistinct:
    """A sequel named with a number does not keep its first film, nor the reverse."""

    @pytest.mark.parametrize(
        ("wanted", "release"),
        [
            ("Glass Runner 2049", "Glass.Runner.1982.1080p.BluRay-GRP"),
            ("Glass Runner 2049", "Glass.Runner.1080p.BluRay-GRP"),
            ("Glass Runner", "Glass.Runner.2049.2017.1080p.BluRay-GRP"),
            ("Wonder Lady 1984", "Wonder.Lady.2017.MULTi.1080p.BluRay-GRP"),
        ],
    )
    def test_refused(self, wanted: str, release: str) -> None:
        """The year-like word of one title is missing from the other: another film."""
        assert not _kept(wanted, release)


class TestControlsKept:
    """The right film is still kept."""

    @pytest.mark.parametrize(
        ("wanted", "release"),
        [
            ("Glass Runner 2049", "Glass.Runner.2049.2017.1080p.BluRay-GRP"),
            ("Glass Runner 2049", "Glass.Runner.2049.1080p.BluRay-GRP"),
            ("Invented Saga (2009)", "Invented.Saga.2009.1080p.BluRay-GRP"),
            ("Wonder Lady 1984", "Wonder.Lady.1984.2020.MULTi.1080p.BluRay-GRP"),
        ],
    )
    def test_kept(self, wanted: str, release: str) -> None:
        """The same words on both sides, or the known title's year equal to the release's: kept."""
        assert _kept(wanted, release)
