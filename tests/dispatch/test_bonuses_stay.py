"""A staged bonus never takes the place of another one of the library that bears its name."""

from __future__ import annotations

from pathlib import Path

from personalscraper.dispatch.bonuses import part_bonuses


def _write(folder: Path, files: dict[str, str]) -> Path:
    """Write files below a folder, and return it."""
    for name, held in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(held)
    return folder


def _files(folder: Path) -> dict[str, str]:
    """What a folder holds, by path."""
    return {one.relative_to(folder).as_posix(): one.read_text() for one in folder.rglob("*") if one.is_file()}


def test_a_bonus_of_the_librarys_name_and_another_content_takes_a_number(tmp_path: Path) -> None:
    """The merge writes over the same path: what differs is numbered, with its subtitles, and the same file is not."""
    dest = _write(
        tmp_path / "library",
        {"Bonus/Making.of.mkv": "one", "Bonus/Same.mkv": "same", "Bonus/VIDEO.mkv": "x", "Extras/DVD/a.IFO": "one"},
    )
    source = _write(
        tmp_path / "staged",
        {
            "Bonus/Making.of.mkv": "two",
            "Bonus/Making.of.fr.srt": "sub",
            "Bonus/Same.mkv": "same",
            "Extras/DVD/a.IFO": "two",
        },
    )
    part_bonuses(source, dest, frozenset())
    named = {
        "Bonus/Making.of (2).mkv": "two",
        "Bonus/Making.of (2).fr.srt": "sub",
        "Bonus/Same.mkv": "same",
        "Extras/DVD (2)/a.IFO": "two",
    }
    assert _files(source) == named
    # Asked again under the folder's lock, it changes nothing.
    part_bonuses(source, dest, frozenset())
    assert _files(source) == named
