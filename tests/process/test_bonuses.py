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
    assert bring_bonuses_up(show, show=True, journal=RecordingJournal()) == 3
    assert _files(show) == {
        f"{_PACK}/Dark.S01E01.mkv": f"{_PACK}/Dark.S01E01.mkv",
        "Featurettes/Dark.S01E01.Behind.the.Scenes.mkv": f"{_PACK}/Featurettes/Dark.S01E01.Behind.the.Scenes.mkv",
        "Featurettes/S01 - Making.of.mkv": f"{_PACK}/Featurettes/Making.of.mkv",
        "Featurettes/S01 - Making.of.fr.srt": f"{_PACK}/Featurettes/Making.of.fr.srt",
    }


def test_no_bonus_takes_the_place_of_another(tmp_path: Path) -> None:
    """The season is read however it is written; where nothing tells two bonuses apart, the second takes a number."""
    show = _show(
        tmp_path,
        "Show.Saison.1.FRENCH-A/Bonus/Making.of.mkv",
        "Show.Saison.2.FRENCH-A/Bonus/Making.of.mkv",
        "Show.Integrale.FRENCH-B/Bonus/Interview.mkv",
        "Show.Integrale.FRENCH-C/Bonus/Interview.mkv",
        "Show.Integrale.FRENCH-C/Bonus/Interview.fr.srt",
        "Show.S01-S05-GRP/Season 3/Bonus/Making.of.mkv",
    )
    assert bring_bonuses_up(show, show=True, journal=RecordingJournal()) == 6
    assert _files(show) == {
        "Bonus/S01 - Making.of.mkv": "Show.Saison.1.FRENCH-A/Bonus/Making.of.mkv",
        "Bonus/S02 - Making.of.mkv": "Show.Saison.2.FRENCH-A/Bonus/Making.of.mkv",
        "Bonus/Interview.mkv": "Show.Integrale.FRENCH-B/Bonus/Interview.mkv",
        "Bonus/Interview (2).mkv": "Show.Integrale.FRENCH-C/Bonus/Interview.mkv",
        "Bonus/Interview (2).fr.srt": "Show.Integrale.FRENCH-C/Bonus/Interview.fr.srt",
        "Bonus/S03 - Making.of.mkv": "Show.S01-S05-GRP/Season 3/Bonus/Making.of.mkv",
    }


def test_a_bonus_disc_moves_whole_under_its_own_names(tmp_path: Path) -> None:
    """« VIDEO_TS.IFO » under another name is no disc any more."""
    disc = ("VIDEO_TS/VIDEO_TS.IFO", "VIDEO_TS/VTS_01_1.VOB")
    discs = [f"{folder}/{one}" for folder in (f"{_PACK}/Extras/DVD 1", "A.Pack/Bonus") for one in disc]
    show = _show(tmp_path, *discs, f"{_PACK}/Bonus/Making.of.mkv")
    bring_bonuses_up(show, show=True, journal=RecordingJournal())
    assert set(_files(show)) == {
        *(f"{folder}/{one}" for folder in ("Extras/S01 - DVD 1", "Bonus/Disc") for one in disc),
        "Bonus/S01 - Making.of.mkv",
    }


def test_a_name_too_long_for_its_season_is_shortened(tmp_path: Path) -> None:
    """Eight bytes more and the disk refused it: the clean of every medium after it stopped."""
    show = _show(tmp_path, f"{_PACK}/Bonus/{'a' * 251}.mkv")
    assert bring_bonuses_up(show, show=True, journal=RecordingJournal()) == 1
    assert set(_files(show)) == {f"Bonus/S01 - {'a' * 245}.mkv"}


def test_what_is_in_place_is_left_alone(tmp_path: Path) -> None:
    """The medium's own bonus folder, a season's, and the trailers of a release do not move; nor in a dry run."""
    show = _show(tmp_path, "Featurettes/One.mkv", "Saison 01/Featurettes/Two.mkv", f"{_PACK}/Trailers/Three.mkv")
    before = _files(show)
    assert bring_bonuses_up(show, show=True, journal=RecordingJournal()) == 0
    assert _files(show) == before
    show = _show(tmp_path, f"{_PACK}/Featurettes/Four.mkv")
    assert bring_bonuses_up(show, show=True, journal=RecordingJournal(), dry_run=True) == 1
    assert f"{_PACK}/Featurettes/Four.mkv" in _files(show)
