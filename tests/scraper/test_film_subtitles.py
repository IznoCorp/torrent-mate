"""A staged film's subtitle bears its video's name, as Plex reads it, and nothing else is touched.

The replay of 2026-12-28 filed « Rashomon.1950…SBH.fr.srt » beside « Rashōmon.mkv »: Plex attached nothing. The
scrape's own write is run here over a folder on the disk, automatic, forced (a corrected identity) and already done.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._film_subtitles import name_film_subtitles
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.orchestrator import Scraper
from tests._destruction_journal import RecordingJournal

_RELEASE = "Copper.Meridian.1950.1080p.BluRay.x264-SBH"
_FILM: dict[str, Any] = {
    "id": 900001,
    "title": "Méridien de cuivre",  # french-ok: the localized title a provider answers
    "original_title": "Copper Meridian",
    "overview": "Plot.",
    "genres": [{"name": "Drama"}],
    "release_date": "1950-08-25",
    "credits": {"cast": [], "crew": []},
    "images": {"posters": [], "backdrops": []},
    "external_ids": {},
    "release_dates": {"results": []},
}
_NAME = "Méridien de cuivre"  # french-ok: the same title, as the files bear it

Scrape = Callable[..., tuple[Path, ScrapeResult]]


@pytest.fixture
def scrape(mock_registry: Any, test_config: Config) -> Scrape:
    """Write a film's identity over a folder that holds the files named.

    Args:
        mock_registry: The providers.
        test_config: The tests' configuration, whose staging the folder is in.

    Returns:
        What does it: ``(files, folder=…, root=…, dry_run=…)`` to the film's folder and the result.
    """

    def run(
        files: list[str],
        *,
        folder: str = "Copper Meridian (1950)",
        root: Path | None = None,
        dry_run: bool = False,
        fail: str | None = None,
        links: tuple[str, ...] = (),
    ) -> tuple[Path, ScrapeResult]:
        settings = MagicMock(tmdb_api_key="fake-key", tvdb_api_key="fake-key")
        with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
            scraper = Scraper(
                settings,
                NamingPatterns(),
                event_bus=EventBus(),
                registry=mock_registry,
                journal=RecordingJournal(),
                config=test_config,
                dry_run=dry_run,
            )
        place = (root or test_config.paths.staging_dir / "001-MOVIES") / folder
        place.mkdir(parents=True)
        for name in files:
            (place / name).parent.mkdir(exist_ok=True)
            (place / name).write_bytes(name.encode())
        for name in links:
            (place / name).symlink_to("/nowhere/at/all.srt")
        plain = Path.rename

        def rename(source: Path, dest: Path) -> Path:
            if fail is not None and str(dest).endswith(fail):
                raise PermissionError("held")
            return plain(source, dest)

        with (
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=_FILM),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch.object(scraper, "_classify_item", return_value="movies"),
            patch.object(Path, "rename", rename),
        ):
            result = scraper.scrape_movie_forced(place, 900001)
        named = place.parent / f"{_NAME} (1950)"
        return (named if named.is_dir() else place), result

    return run


def _subtitles(folder: Path) -> dict[str, str]:
    """Every subtitle of a folder and what it holds: the name it was put under.

    Args:
        folder: The folder.

    Returns:
        Them, by the name they have now.
    """
    return {
        str(one.relative_to(folder)): one.read_bytes().decode()
        for one in sorted(folder.rglob("*"))
        if one.suffix.lower() in {".srt", ".idx", ".sub", ".ass", ".vtt"}
    }


@pytest.mark.parametrize(
    ("found", "named"),
    [
        (f"{_RELEASE}.fr.srt", ".fr.srt"),
        (f"{_RELEASE}.srt", ".srt"),
        (f"{_RELEASE}.fr.forced.srt", ".fr.forced.srt"),
        (f"{_RELEASE}.forced.fr.srt", ".fr.forced.srt"),
        (f"{_RELEASE}.en.sdh.srt", ".en.sdh.srt"),
        (f"{_RELEASE}.en.hi.srt", ".en.hi.srt"),
        (f"{_RELEASE}.hi.srt", ".hi.srt"),
        (f"{_RELEASE}.pt-BR.srt", ".pt-BR.srt"),
        (f"{_RELEASE}_French.SRT", ".fr.srt"),
        (f"{_RELEASE}.Commentary.en.srt", ".Commentary.en.srt"),
        # Named after the film, or after its language alone, beside its only video.
        ("Copper.Meridian.1950.MULTi.WEB-OTHER.fr.srt", ".fr.srt"),
        ("Copper.Meridian.1951.VOSTFR.WEB-OTHER.srt", ".fr.srt"),
        ("Copper Meridian.fr.srt", ".fr.srt"),
        ("2_English.srt", ".en.srt"),
        ("fr.forced.ass", ".fr.forced.ass"),
    ],
)
def test_a_subtitle_is_named_after_the_video(scrape: Scrape, found: str, named: str) -> None:
    """Its language and its marks are kept, where Plex reads them."""
    folder, result = scrape([f"{_RELEASE}.mkv", found])

    assert result.action == "scraped", result.error
    assert (folder / f"{_NAME}.mkv").is_file()
    assert _subtitles(folder) == {f"{_NAME}{named}": found}


def test_a_subtitle_follows_a_corrected_identity(scrape: Scrape) -> None:
    """A film taken for another had its video and its subtitles named after it: both are named again."""
    files = ["Wrong Film.mkv", "Wrong Film.fr.srt", "Wrong Film.2.fr.srt", "Wrong Film.en.forced.srt"]
    folder, _result = scrape(files, folder="Wrong Film (1987)")

    assert _subtitles(folder) == {
        f"{_NAME}.fr.srt": "Wrong Film.fr.srt",
        f"{_NAME}.2.fr.srt": "Wrong Film.2.fr.srt",
        f"{_NAME}.en.forced.srt": "Wrong Film.en.forced.srt",
    }


def test_a_subtitle_left_by_an_earlier_scrape_is_named(scrape: Scrape) -> None:
    """The video bears its name already: the release's subtitle beside it is named too."""
    folder, _result = scrape([f"{_NAME}.mkv", f"{_RELEASE}.fr.srt"], folder=f"{_NAME} (1950)")

    assert _subtitles(folder) == {f"{_NAME}.fr.srt": f"{_RELEASE}.fr.srt"}


def test_several_of_one_language_are_kept_apart(scrape: Scrape) -> None:
    """None is written over another, nor over one named already."""
    files = [
        f"{_RELEASE}.mkv",
        f"{_NAME}.fr.srt",
        f"{_RELEASE}.fr.srt",
        f"{_RELEASE}.VFF.srt",
        "French.ass",
        f"{_RELEASE}.fr.forced.srt",
    ]
    folder, _result = scrape(files)

    held = _subtitles(folder)
    assert sorted(held.values()) == sorted(files[1:])
    assert held[f"{_NAME}.fr.srt"] == f"{_NAME}.fr.srt"
    assert set(held) == {
        f"{_NAME}.fr.srt",
        f"{_NAME}.2.fr.ass",
        f"{_NAME}.3.fr.srt",
        f"{_NAME}.4.fr.srt",
        f"{_NAME}.fr.forced.srt",
    }


def test_an_index_and_its_images_go_together(scrape: Scrape) -> None:
    """The pair takes one name, never the other's of a text subtitle of the same language."""
    files = [f"{_RELEASE}.mkv", f"{_RELEASE}.fr.idx", f"{_RELEASE}.fr.sub", "Copper Meridian.fr.sub"]
    folder, _result = scrape(files)

    assert _subtitles(folder) == {
        f"{_NAME}.fr.sub": "Copper Meridian.fr.sub",
        f"{_NAME}.2.fr.idx": f"{_RELEASE}.fr.idx",
        f"{_NAME}.2.fr.sub": f"{_RELEASE}.fr.sub",
    }


def test_a_pair_half_renamed_is_put_back(scrape: Scrape) -> None:
    """An index without its images reads as nothing: a refusal of the second leaves both, and is said."""
    files = [f"{_RELEASE}.mkv", f"{_RELEASE}.fr.idx", f"{_RELEASE}.fr.sub"]
    folder, result = scrape(files, fail=".fr.sub")

    assert set(_subtitles(folder)) == set(files[1:])
    assert [one.code for one in result.reasons] == [StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED]


@pytest.mark.parametrize(
    "other",
    [
        "Copper.Meridian.1950.Directors.Cut.BluRay-SBH.fr.srt",
        "Copper.Meridian.1950.Extended.fr.srt",
        f"{_RELEASE}.Extended.fr.srt",
        "Copper.Meridian.1950.CD1.fr.srt",
        "Copper.Meridian.1987.fr.srt",
        "Copper.Meridian.Returns.fr.srt",
        "Another.Film.1950.fr.srt",
        f"{_RELEASE}-sample.srt",
        f"{_RELEASE}-sample.fr.srt",
        "Copper Meridian-trailer.fr.srt",
        "English subtitles by someone.srt",
    ],
)
def test_a_subtitle_of_another_cut_or_film_is_left(scrape: Scrape, other: str) -> None:
    """What its name does not say to be this film's keeps it."""
    folder, _result = scrape([f"{_RELEASE}.mkv", other])

    assert (folder / f"{_NAME}.mkv").is_file()
    assert _subtitles(folder) == {other: other}


def test_the_cut_of_the_video_is_its_own(scrape: Scrape) -> None:
    """A subtitle of the very cut the video is, by another release, is its."""
    folder, _result = scrape(
        ["Copper.Meridian.1950.Extended.1080p-SBH.mkv", "Copper.Meridian.1950.Extended.WEB-OTHER.fr.srt"]
    )

    assert set(_subtitles(folder)) == {f"{_NAME}.fr.srt"}


def test_nothing_is_named_beside_several_videos(scrape: Scrape) -> None:
    """Whose a subtitle is would be a guess."""
    files = ["Copper.Meridian.1950.A.mkv", "Copper.Meridian.1950.B.mkv", "Copper.Meridian.1950.A.fr.srt"]
    folder, _result = scrape(files)

    assert set(_subtitles(folder)) == {files[2]}


def test_a_library_film_keeps_its_subtitles(scrape: Scrape, tmp_path: Path) -> None:
    """A filed film is not this act's: its files stay under their names."""
    name = f"{_RELEASE}.fr.srt"
    folder, _result = scrape([f"{_RELEASE}.mkv", name], folder=f"{_NAME} (1950)", root=tmp_path / "library")

    assert (folder / f"{_NAME}.mkv").is_file()
    assert set(_subtitles(folder)) == {name}


def test_a_name_held_by_what_is_no_file_is_never_written_over(scrape: Scrape) -> None:
    """A link to a disk that is absent reads as no file, and a rename would take its place."""
    link = f"{_NAME}.fr.srt"
    folder, result = scrape([f"{_RELEASE}.mkv", f"{_RELEASE}.fr.srt"], links=(link,))

    assert (folder / link).is_symlink()
    assert (folder / f"{_RELEASE}.fr.srt").is_file()
    assert [one.code for one in result.reasons] == [StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED]


def test_a_dry_run_names_nothing(scrape: Scrape) -> None:
    """It is said only."""
    files = [f"{_RELEASE}.mkv", f"{_RELEASE}.fr.srt"]
    folder, _result = scrape(files, dry_run=True)

    assert set(_subtitles(folder)) == {files[1]}


def test_a_subtitle_of_a_video_in_its_release_folder_goes_up_with_it(scrape: Scrape) -> None:
    """The video leaves its release's folder for the film's: its subtitle would be left alone below."""
    folder, _result = scrape([f"{_RELEASE}/{_RELEASE}.mkv", f"{_RELEASE}/{_RELEASE}.fr.srt"])

    assert set(_subtitles(folder)) == {f"{_NAME}.fr.srt"}


_SAID = [
    *("", ".fr", ".fr.forced", ".forced.fr", ".en.sdh", ".en.hi", ".hi", ".pt-BR", "_French", ".VOSTFR", ".2", ".2.en"),
    *(".Commentary", ".Commentary.en", ".Commentary.en.forced", ".Commentary_English", ".English.Commentary"),
    *(".Director's.Commentary.en", ".2.Commentary.en", ".Commentary.2.en", ".Commentary.3.Track.pt-BR.sdh"),
]


@pytest.mark.parametrize("said", _SAID)
@pytest.mark.parametrize("title", [f"{_NAME} (1950)", _NAME], ids=["with its year", "bare"])
def test_a_name_given_once_is_never_changed_again(tmp_path: Path, title: str, said: str) -> None:
    """« Film.Commentary.en » became « Film.Commentary.2.en » and back, « repaired » at each scrape."""
    folder = tmp_path / "Copper Meridian (1950)"
    folder.mkdir()
    # Two of one kind, then the same beside a video named already: every number is given.
    files = [f"{_RELEASE}{said}.srt", f"{_RELEASE}{said}.ass.srt", f"{title}{said}.srt", f"{_RELEASE}{said}.vtt"]
    for name in files:
        (folder / name).write_bytes(name.encode())
    video = folder / f"{title}.mkv"
    video.write_bytes(b"x")

    def scraped(former: str) -> dict[str, str]:
        result = ScrapeResult(media_path=folder, media_type="movie")
        name_film_subtitles(
            folder,
            video,
            result,
            former=folder / former,
            titles=(_NAME, "Copper Meridian"),
            years=(1950,),
            dry_run=False,
        )
        assert result.reasons == []
        return _subtitles(folder)

    first = scraped(f"{_RELEASE}.mkv")
    again = [scraped(video.name) for _ in range(3)]

    assert sorted(first.values()) == sorted(files)
    assert again == [first, first, first]


def test_a_film_scraped_already_has_its_subtitles_named(
    mock_registry: Any, test_config: Config, tmp_path: Path
) -> None:
    """In the staging, its sheet complete: the pass that skips it names what an earlier one left."""
    settings = MagicMock(tmdb_api_key="fake-key", tvdb_api_key="fake-key")
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        scraper = Scraper(
            settings,
            NamingPatterns(),
            event_bus=EventBus(),
            registry=mock_registry,
            journal=RecordingJournal(),
            config=test_config,
        )
    names = {}
    staging = test_config.paths.staging_dir / "001-MOVIES"
    for place, videos in ((staging, 1), (staging.parent / "002-OTHER", 2), (tmp_path / "library", 1)):
        folder = place / "Copper Meridian (1950)"
        folder.mkdir(parents=True)
        for name in ("Copper Meridian.mkv", f"{_RELEASE}.fr.srt", "Copper.Meridian.B.mkv")[: videos + 1]:
            (folder / name).write_bytes(b"\x00")
        with (
            patch("personalscraper.scraper.movie_service._is_nfo_complete", return_value=True),
            patch.object(scraper, "_check_missing_movie_artwork", return_value=[]),
        ):
            result = scraper.scrape_movie(folder)
        names[place.name] = (result.action, *_subtitles(folder))

    assert names == {
        "001-MOVIES": ("repaired", "Copper Meridian.fr.srt"),
        "002-OTHER": ("skipped_already_done", f"{_RELEASE}.fr.srt"),
        "library": ("skipped_already_done", f"{_RELEASE}.fr.srt"),
    }
