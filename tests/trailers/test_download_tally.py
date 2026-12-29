"""The ERROR line told when most of the last trailers were refused."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from personalscraper.trailers.discovery import download_tally
from personalscraper.trailers.discovery.download_tally import DownloadTally


def _told(folder: Path, outcomes: str) -> int:
    """How many times it was told over the outcomes (``+`` came, ``-`` refused), each from a new process."""
    with patch.object(download_tally, "log") as log:
        for outcome in outcomes:
            tally = DownloadTally(folder / "tally.json")
            if outcome == "+":
                tally.came()
            else:
                tally.refused("http_error")
    return int(log.error.call_count)


def test_most_refused_is_told_once_a_day(tmp_path: Path) -> None:
    """The eighth medium says it; the next ones do not repeat it.

    Design: docs/reference/trailers.md#keeping-yt-dlp-current
    Contract: Under 60 % of trailers obtained over 7 days, one ERROR line a day.
    """
    assert _told(tmp_path, "+--+----") == 1
    assert _told(tmp_path, "-----") == 0


def test_a_few_refusals_are_not(tmp_path: Path) -> None:
    """Too few media to tell, or most of them served."""
    assert _told(tmp_path, "-------") == 0
    assert _told(tmp_path / "other", "++++++---") == 0


def test_another_shape_starts_again(tmp_path: Path) -> None:
    """A broken file costs its history, never a trailer."""
    (tmp_path / "tally.json").write_text("nope", encoding="utf-8")
    assert _told(tmp_path, "-") == 0
