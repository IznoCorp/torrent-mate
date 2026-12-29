"""The pause of the trailers once YouTube refuses the machine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from personalscraper.trailers.discovery.youtube_pause import YoutubePause

_NOW = datetime(2126, 1, 1, tzinfo=UTC)


class _Clock(datetime):
    """``datetime`` whose now is set by the test."""

    at = _NOW

    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        """The test's instant."""
        return cls.at


def test_each_refusal_in_a_row_lasts_longer(tmp_path: Path) -> None:
    """A quarter of an hour, an hour, six, a day, then a day again.

    Design: docs/reference/trailers.md#refusals
    Contract: A refusal of the machine pauses every trailer, longer each time it lasts.
    """
    lasted = []
    with patch("personalscraper.trailers.discovery.youtube_pause.datetime", _Clock):
        _Clock.at = _NOW
        for _ in range(5):
            until = YoutubePause(tmp_path / "p.json").refused()
            lasted.append(until - _Clock.at)
            assert YoutubePause(tmp_path / "p.json").until() == until
            _Clock.at = until
            assert YoutubePause(tmp_path / "p.json").until() is None
    hours = timedelta(hours=1)
    assert lasted == [hours / 4, hours, 6 * hours, 24 * hours, 24 * hours]


def test_a_burst_is_one_refusal(tmp_path: Path) -> None:
    """Several trailers refused at once (one process each) do not climb the ladder."""
    first = YoutubePause(tmp_path / "p.json").refused()
    assert YoutubePause(tmp_path / "p.json").refused() == first


def test_a_trailer_that_comes_ends_it(tmp_path: Path) -> None:
    """The next refusal starts from the first step."""
    pause = YoutubePause(tmp_path / "p.json")
    pause.refused()
    pause.answered()
    assert pause.until() is None
    assert pause.refused() - datetime.now(UTC) < timedelta(minutes=16)


def test_an_unreadable_file_pauses_nothing(tmp_path: Path) -> None:
    """A broken file never stops the trailers."""
    (tmp_path / "p.json").write_text("not json", encoding="utf-8")
    assert YoutubePause(tmp_path / "p.json").until() is None
