"""A release's bonus videos are kept directly under the medium, never in a folder bearing the release's name."""

from __future__ import annotations

from pathlib import Path

from personalscraper.process.bonuses import bring_bonuses_up
from tests._destruction_journal import RecordingJournal

_PACK = "Dark.S01.MULTi.1080p.BluRay.x264-SEiGHT"


def _show(tmp_path: Path, *files: str) -> Path:
    """Write the files of a staged show, each holding its own path.

    Args:
        tmp_path: The test's folder.
        files: Their paths below the show's folder.

    Returns:
        The show's folder.
    """
    show = tmp_path / "Dark (2017)"
    for name in files:
        (show / name).parent.mkdir(parents=True, exist_ok=True)
        (show / name).write_text(name)
    return show


def _files(show: Path) -> dict[str, str]:
    """Read each file of a show by its path, with what it holds."""
    return {one.relative_to(show).as_posix(): one.read_text() for one in show.rglob("*") if one.is_file()}


def test_a_packs_featurettes_come_up_under_the_show(tmp_path: Path) -> None:
    """They keep their subtitles and say their season; the episodes stay where the scrape takes them."""
    show = _show(
        tmp_path,
        f"{_PACK}/Dark.S01E01.mkv",
        f"{_PACK}/Featurettes/Dark.S01E01.Behind.the.Scenes.mkv",
        f"{_PACK}/Featurettes/Making.of.mkv",
        f"{_PACK}/Featurettes/Making.of.fr.srt",
    )
    assert bring_bonuses_up(show, journal=RecordingJournal()) == 3
    assert _files(show) == {
        f"{_PACK}/Dark.S01E01.mkv": f"{_PACK}/Dark.S01E01.mkv",
        "Featurettes/Dark.S01E01.Behind.the.Scenes.mkv": f"{_PACK}/Featurettes/Dark.S01E01.Behind.the.Scenes.mkv",
        "Featurettes/S01 - Making.of.mkv": f"{_PACK}/Featurettes/Making.of.mkv",
        "Featurettes/S01 - Making.of.fr.srt": f"{_PACK}/Featurettes/Making.of.fr.srt",
    }


def test_a_bonus_whose_place_is_taken_stays(tmp_path: Path) -> None:
    """Nothing is written over: the second release's bonus of the same name stays in its folder."""
    second = "Dark.S01.FRENCH.720p-OTHER"
    show = _show(tmp_path, f"{_PACK}/Bonus/Interview.mkv", f"{second}/Bonus/Interview.mkv")
    assert bring_bonuses_up(show, journal=RecordingJournal()) == 1
    held = _files(show)
    assert sorted(held.values()) == sorted([f"{_PACK}/Bonus/Interview.mkv", f"{second}/Bonus/Interview.mkv"])
    assert len(held) == 2


def test_what_is_in_place_is_left_alone(tmp_path: Path) -> None:
    """The medium's own bonus folder, a season's, and the trailers of a release do not move; nor in a dry run."""
    show = _show(tmp_path, "Featurettes/One.mkv", "Saison 01/Featurettes/Two.mkv", f"{_PACK}/Trailers/Three.mkv")
    before = _files(show)
    assert bring_bonuses_up(show, journal=RecordingJournal()) == 0
    assert _files(show) == before
    show = _show(tmp_path, f"{_PACK}/Featurettes/Four.mkv")
    assert bring_bonuses_up(show, journal=RecordingJournal(), dry_run=True) == 1
    assert f"{_PACK}/Featurettes/Four.mkv" in _files(show)
