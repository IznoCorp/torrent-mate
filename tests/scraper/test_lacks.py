"""What a folder lacks, read on the names an earlier version and other tools gave (production's disks, 2026-12-30)."""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from personalscraper.reports.reasons import MissingPart
from personalscraper.scraper.held_images import images_showing
from personalscraper.scraper.lacks import lacks_of_folder
from tests._images import jpeg


def _show(tmp_path: Path, *names: str) -> Path:
    """A show of one season, holding its own images and the files named.

    Args:
        tmp_path: The test's folder.
        names: The files, by path in the folder.

    Returns:
        The folder.
    """
    folder = tmp_path / "Farscape (1999)"
    for name in ("poster.jpg", "landscape.jpg", *names):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(jpeg() if path.suffix == ".jpg" else b"x")
    return folder


def _parts(folder: Path) -> list[tuple[object, object]]:
    """The parts it lacks.

    Args:
        folder: The show's folder.

    Returns:
        Each with its episode.
    """
    return [(one.params["part"], one.params.get("episode")) for one in lacks_of_folder(folder, show=True)]


@pytest.mark.parametrize("poster", ["Saison01-poster.jpg", "saison01-poster.jpg", "Saison 01/saison01-poster.jpg"])
def test_a_season_s_poster_named_in_french_is_there(tmp_path: Path, poster: str) -> None:
    """47 posters of 29 shows were read as lacking, and would have been asked for again."""
    folder = _show(
        tmp_path,
        poster,
        "Saison 01/S01E10 - Un.avi",
        "Saison 01/S01E10 - Un.nfo",
        "Saison 01/S01E10 - Un-thumb.jpg",
    )

    assert _parts(folder) == []


@pytest.mark.parametrize(
    ("videos", "sheets", "image"),
    [
        (
            ["S01E10 - Chacun son Secret.avi"],
            ["S01E10 - Chacun son secret.nfo"],
            "S01E10 - Chacun son secret-thumb.jpg",
        ),
        (
            ["S01E10 - Zéro.avi"],
            [unicodedata.normalize("NFD", "S01E10 - Zéro.nfo")],
            unicodedata.normalize("NFD", "S01E10 - Zéro.jpg"),
        ),
        (["S01E10 - Le Bateau-part1.mp4", "S01E10 - Le Bateau-part2.mp4"], ["S01E10 - Le Bateau-part2.nfo"], None),
        (["S01E10 - OAV - pt1.mkv", "S01E10 - OAV - pt2.mkv"], ["S01E10 - OAV.nfo"], None),
    ],
    ids=["case", "accent", "part", "whole"],
)
def test_an_episode_s_sheet_is_its_own_whatever_its_spelling(
    tmp_path: Path, videos: list[str], sheets: list[str], image: str | None
) -> None:
    """178 sheets of 9 shows were said missing, and no repair could ever write them."""
    names = [*videos, *sheets, image or "S01E10-thumb.jpg"]
    folder = _show(tmp_path, "season01-poster.jpg", *(f"Saison 01/{name}" for name in names))

    assert _parts(folder) == []
    assert [one.name for one in images_showing(folder, MissingPart.EPISODE_NFO, 1, 10) or []] == sheets


@pytest.mark.parametrize("sheet", ["S01E10 - Un autre titre.nfo", "S01E11 - Un.nfo", "S01E10 - Un part.nfo"])
def test_the_sheet_of_another_name_is_not_the_episode_s(tmp_path: Path, sheet: str) -> None:
    """A former title's, another episode's: the episode still lacks its own."""
    folder = _show(
        tmp_path, "season01-poster.jpg", "Saison 01/S01E10 - Un.avi", "Saison 01/S01E10-thumb.jpg", f"Saison 01/{sheet}"
    )

    assert _parts(folder) == [("episode_nfo", 10)]
