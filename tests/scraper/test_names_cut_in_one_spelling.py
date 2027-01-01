"""A file named after a video keeps every letter of its own, whatever Unicode form each of the two names is in.

An accented name is longer decomposed (NFD, as an HFS+ disk lists it) than composed (NFC, as a scrape writes it). A
companion cut by the other's length lost letters: « …Générale.French.srt » became « …Générale.ench.srt ». Real files
in a temporary folder, which keeps each name in the form it was written.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from personalscraper.app.library.copies import french_subtitle_among
from personalscraper.app.tunnels.real_audio import _subtitled_beside, with_companions
from personalscraper.bonus_files import units_of
from personalscraper.core.path_forms import after_prefix
from personalscraper.scraper._film_subtitles import NamesGiven, name_film_subtitles
from personalscraper.scraper._loose_subtitles import attach_episode_subtitles
from personalscraper.scraper._pieces import name_parts
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.episode_manager import _rename_subtitles

_FORMS = [("NFD", "NFC"), ("NFC", "NFD")]

# french-ok: invented titles whose last letter before the cut is accented
_FILM = "Le Mécano de la Générale (1926)"
_ACCENT_LAST = "Un Été Passé"  # french-ok: the accent is the last letter before the cut


def _as(form: str, name: str) -> str:
    """A name in one Unicode form."""
    return unicodedata.normalize(form, name)  # type: ignore[arg-type]


def _names(folder: Path) -> dict[str, bytes]:
    """The subtitles of a folder, by composed name, with what each holds."""
    return {_as("NFC", one.name): one.read_bytes() for one in folder.iterdir() if one.suffix == ".srt"}


@pytest.mark.parametrize(
    ("name", "prefix", "any_case", "rest"),
    [
        ("Générale.French.srt", "Générale", False, ".French.srt"),
        (_as("NFD", "Été.fr.srt"), "Été", False, ".fr.srt"),
        ("Été.fr.srt", _as("NFD", "Été"), False, ".fr.srt"),
        ("Straße.en.srt", "STRASSE", True, ".en.srt"),
        ("İstanbul.fr.srt", "İSTANBUL", True, ".fr.srt"),
        (_as("NFD", "Café.srt"), "Cafe", False, None),
        ("Straße.srt", "Stras", True, None),
        ("Film.fr.srt", "film", False, None),
        ("Film.fr.srt", "film", True, ".fr.srt"),
        ("Film", "Film", False, ""),
        ("Other.srt", "Film", False, None),
    ],
)
def test_what_follows_a_prefix_is_kept_as_it_is_written(
    name: str, prefix: str, any_case: bool, rest: str | None
) -> None:
    """The rest is the name's own characters; a letter is never parted from its mark."""
    assert after_prefix(name, prefix, any_case=any_case) == rest


@pytest.mark.parametrize(("video_form", "file_form"), _FORMS)
@pytest.mark.parametrize("title", [_FILM, _ACCENT_LAST])
@pytest.mark.parametrize("said", [".French", ".English", ".fr", ".fr.forced", ".en.fr"])
def test_a_filed_films_subtitle_keeps_its_letters_through_a_correction_and_back(
    tmp_path: Path, video_form: str, file_form: str, title: str, said: str
) -> None:
    """Corrected, then corrected back: the same name, the same content."""
    former = tmp_path / f"{_as(video_form, title)}.mkv"
    former.write_bytes(b"video")
    (tmp_path / f"{_as(file_form, title)}{said}.srt").write_bytes(b"lines")
    other = "Another Film (1926)"

    def correct(source: Path, wanted: str) -> Path:
        """Rename the video as a correction does, its subtitles before it."""
        video = tmp_path / f"{wanted}.mkv"
        with NamesGiven() as filed:
            name_film_subtitles(
                tmp_path,
                video,
                ScrapeResult(media_path=tmp_path, media_type="movie"),
                former=source,
                titles=(title, other),
                years=(1926,),
                dry_run=False,
                filed=filed,
            )
            filed.keep()
        source.rename(video)
        return video

    # A language written in full takes its code; a name Plex reads already is kept to the letter.
    named = {".French": ".fr", ".English": ".en"}.get(said, said)

    corrected = correct(former, other)
    assert _names(tmp_path) == {f"{other}{named}.srt": b"lines"}
    correct(corrected, _as("NFC", title))
    assert _names(tmp_path) == {f"{title}{named}.srt": b"lines"}


@pytest.mark.parametrize(("video_form", "file_form"), _FORMS)
@pytest.mark.parametrize("said", [".French", ".fr.forced"])
def test_a_shows_subtitle_beside_its_episode_keeps_its_letters(
    tmp_path: Path, video_form: str, file_form: str, said: str
) -> None:
    """The episode's title ends on the accent."""
    season = tmp_path / "Saison 01"
    season.mkdir()
    episode = f"S01E01 - {_ACCENT_LAST}"
    (season / f"{_as(video_form, episode)}.mkv").write_bytes(b"video")
    (season / f"{_as(file_form, episode)}{said}.srt").write_bytes(b"lines")

    attach_episode_subtitles(tmp_path, ScrapeResult(media_path=tmp_path, media_type="tvshow"), found=())

    named = {".French": ".fr", ".fr.forced": ".fr.forced"}[said]
    assert _names(season) == {f"{episode}{named}.srt": b"lines"}


@pytest.mark.parametrize(("video_form", "file_form"), _FORMS)
def test_the_subtitle_of_a_renamed_episode_goes_with_it(tmp_path: Path, video_form: str, file_form: str) -> None:
    """It was left behind where the two names differed in form."""
    video = tmp_path / f"{_as(video_form, _ACCENT_LAST)}.mkv"
    video.write_bytes(b"video")
    (tmp_path / f"{_as(file_form, _ACCENT_LAST)}.fr.forced.srt").write_bytes(b"lines")

    _rename_subtitles(video, "S01E01 - Pilot", tmp_path, dry_run=False)

    assert _names(tmp_path) == {"S01E01 - Pilot.fr.forced.srt": b"lines"}


@pytest.mark.parametrize(("video_form", "file_form"), _FORMS)
def test_a_parts_subtitle_takes_the_parts_name_whole(tmp_path: Path, video_form: str, file_form: str) -> None:
    """Two parts of a film, each with its own."""
    parts = []
    for number in (1, 2):
        stem = f"{_ACCENT_LAST} CD{number}É"
        parts.append(tmp_path / f"{_as(video_form, stem)}.mkv")
        parts[-1].write_bytes(b"video")
        (tmp_path / f"{_as(file_form, stem)}.fr.srt").write_bytes(str(number).encode())

    name_parts(parts, "Film", ScrapeResult(media_path=tmp_path, media_type="movie"), dry_run=False)

    assert _names(tmp_path) == {"Film - cd1.fr.srt": b"1", "Film - cd2.fr.srt": b"2"}


@pytest.mark.parametrize(("video_form", "file_form"), _FORMS)
def test_what_goes_with_a_video_is_found_in_either_form(tmp_path: Path, video_form: str, file_form: str) -> None:
    """A bonus and its subtitle move together; a removal and a French subtitle see the companion."""
    video = tmp_path / f"{_as(video_form, _ACCENT_LAST)}.mkv"
    video.write_bytes(b"video")
    subtitle = tmp_path / f"{_as(file_form, _ACCENT_LAST)}.fr.srt"
    subtitle.write_bytes(b"lines")

    [unit] = units_of(tmp_path)

    assert {one.name for one in unit.entries} == {video.name, subtitle.name}
    assert sorted(_as("NFC", to.name) for _one, to in unit.placed(tmp_path / "Extras", "S01 - ")) == [
        f"S01 - {_ACCENT_LAST}.fr.srt",
        f"S01 - {_ACCENT_LAST}.mkv",
    ]
    assert _subtitled_beside(video)
    assert {_as("NFC", str(one)) for one in with_companions(tmp_path, Path(video.name))} == {
        f"{_ACCENT_LAST}.fr.srt",
        f"{_ACCENT_LAST}.mkv",
    }
    kept = tmp_path / "Kept.mkv"
    # The copy kept has the same French subtitle beside it: nothing French would be lost.
    assert french_subtitle_among([subtitle], video.name, [tmp_path / "Kept.fr.srt"], kept.name) is None


def test_a_staged_films_video_listed_decomposed_is_not_a_second_video(tmp_path: Path) -> None:
    """An HFS+ disk lists decomposed the name the scrape built composed: nothing was renamed, and nothing said."""
    (tmp_path / f"{_as('NFD', _ACCENT_LAST)}.mkv").write_bytes(b"video")
    (tmp_path / "Release.French.srt").write_bytes(b"lines")

    name_film_subtitles(
        tmp_path,
        tmp_path / f"{_as('NFC', _ACCENT_LAST)}.mkv",
        ScrapeResult(media_path=tmp_path, media_type="movie"),
        former=tmp_path / "Release.mkv",
        titles=(_ACCENT_LAST,),
        years=(2001,),
        dry_run=False,
    )

    assert _names(tmp_path) == {f"{_ACCENT_LAST}.fr.srt": b"lines"}
