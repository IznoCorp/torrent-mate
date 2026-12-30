"""A medium titled with a word that names a clip (« Extras », « Proof », « Trailers ») is read like any other.

Only what lies BELOW a medium's folder says that a file is a sample, a trailer or a bonus: neither the medium's own
title nor the place its disk or its staging is mounted at says so. Each reader of such a word is asked here, on a
staged release and on a filed medium.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path, PurePath
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._filters import _is_only_extras
from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.core.completeness import _main_video
from personalscraper.core.media_types import (
    find_trailer_in_media_dir,
    in_trailers_folder,
    is_extras_path,
    is_sample_path,
    is_trailer_path,
)
from personalscraper.indexer import episode_files
from personalscraper.indexer.scanner._modes import _resolve_item_root_dir
from personalscraper.process.extract import _find_rar_entrypoints, _has_real_video, strip_sample_artifacts
from personalscraper.scraper._loose_subtitles import _read_tree
from personalscraper.scraper._shared import _find_video_file
from personalscraper.scraper.existing_validator_drift import _local_show_seasons
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.tv_service import _recover_title_from_episodes
from personalscraper.sorter.file_type import FileType, detect_dir_type
from personalscraper.verify.unplaced import episode_videos
from personalscraper.written_files import _medium_folder
from tests._destruction_journal import RecordingJournal
from tests.scraper.test_existing_validator_extra import _make_validator, _write_show_nfo
from tests.scraper.test_tv_service_write_collisions import _scrape, scraper  # noqa: F401 — a fixture

#: The show the operator's library may hold, the other words, and a plain title under a storage named with one.
SHOWS = ["Extras", "Extras (2005)", "Proof", "Sample", "Samples (2012)", "Trailers", "Proof/Show"]


def _put(folder: Path, name: str) -> Path:
    """Write a small file, its folders with it."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"\x00" * 64)
    return folder / name


def _season_one() -> SeasonDetails:
    """A season of one episode, as TMDB answers it."""
    episodes = [EpisodeInfo(season_number=1, episode_number=1, title="Pilot")]
    return SeasonDetails(season_number=1, tv_id="42", episodes=episodes, provider="tmdb")


@pytest.mark.parametrize("title", SHOWS)
def test_a_staged_release_has_its_episodes_filed(scraper: Scraper, tmp_path: Path, title: str) -> None:  # noqa: F811
    """« Extras.S01E01.FRENCH… » staged as « Extras »: the scrape names its episode and files it in its season."""
    show = tmp_path / title
    _put(show / "Extras.S01E01.FRENCH.1080p.WEB.x264-GRP", "Extras.S01E01.FRENCH.1080p.WEB.x264-GRP.mkv")

    result = _scrape(scraper, show)

    assert result.media_path is not None
    assert [one.name for one in result.media_path.rglob("*.mkv")] == ["S01E01 - The End.mkv"]


@pytest.mark.parametrize("title", SHOWS)
def test_a_whole_season_file_names_its_season(scraper: Scraper, tmp_path: Path, title: str) -> None:  # noqa: F811
    """A file of a whole season says which one to ask the provider for."""
    show = tmp_path / title
    _put(show, "Integrale.S01.FRENCH.mkv")
    scraper.config = MagicMock()
    scraper.config.metadata.season_pack_policy.enabled = True
    match = SimpleNamespace(source="tmdb", api_id=42)
    scraper.config.metadata.episode_scraping_policy.lock_to_series_provider = False
    with (
        patch.object(scraper, "_ordered_episode_providers", return_value=[("tmdb", MagicMock())]),
        patch.object(scraper, "_fetch_season_with_fallback", return_value={}) as asked,
    ):
        scraper._build_episode_map(show, match, 42, "Episode")

    assert [one.args[0] for one in asked.call_args_list] == [1]


@pytest.mark.parametrize("title", SHOWS)
@pytest.mark.parametrize("place", ["", "Extras.S01.FRENCH-GRP"])
def test_a_repair_files_the_episodes_left_out(tmp_path: Path, title: str, place: str) -> None:
    """An episode at the show's root, or in its release's folder, goes to its season."""
    show = tmp_path / title
    _put(show / place, "Extras.S01E01.mkv")
    _write_show_nfo(show / "tvshow.nfo", tvdb_id=None, tmdb_id=42)
    validator = _make_validator()
    validator._tmdb.get_tv.return_value = {"id": 42, "name": "Extras"}
    validator._tmdb.get_tv_season.return_value = _season_one()

    assert validator._repair_artwork(show) if place else validator._repair_episode_files(show, organized=set())


@pytest.mark.parametrize("title", SHOWS)
def test_a_fresher_copy_at_the_root_replaces_the_filed_episode(tmp_path: Path, title: str) -> None:
    """The copy left at the show's root is seen."""
    show = tmp_path / title
    _put(show / "Saison 01", "S01E01 - Pilot.mkv")
    fresher = _put(show, "Extras.S01E01.mkv")
    fresher.write_bytes(b"fresher")

    assert _make_validator()._repair_season_dir(show) == ({(1, 1)}, True)


@pytest.mark.parametrize("title", SHOWS)
def test_a_title_lost_is_recovered_from_its_episodes(tmp_path: Path, title: str) -> None:
    """The title of a folder that names only a season is read in its videos."""
    show = tmp_path / title
    _put(show / "S01", "Extras.S01E01.FRENCH.mkv")
    assert _recover_title_from_episodes(show) == "Extras"


@pytest.mark.parametrize("folder", ["Proof (2005)", "Proof", "Trailers", "Sample", "Extras", "Proof/Film"])
def test_a_film_is_found(tmp_path: Path, folder: str) -> None:
    """The film itself is found, its trailer and its sample aside, and its archives are extracted."""
    film = tmp_path / folder
    video = _put(film, "Film.mkv")
    _put(film, "Film-trailer.mkv")
    _put(film / "Sample", "clip.mkv")
    archive = _put(film, "film.rar")
    _put(film / "Proof", "proof.rar")

    assert _find_video_file(film) == video
    assert _has_real_video(film)
    assert _find_rar_entrypoints(film.parent) == [archive]
    assert _find_rar_entrypoints(film, holds_media=False) == [archive]


@pytest.mark.parametrize("name", ["Sample", "The Long-trailer"])
def test_a_film_named_as_its_folder_is_no_clip(tmp_path: Path, name: str) -> None:
    """« Sample (2019)/Sample.mkv » is the film."""
    film = _put(tmp_path / f"{name} (2019)", f"{name}.mkv")
    assert _find_video_file(film.parent) == film


def test_the_trailer_park_has_its_video(tmp_path: Path) -> None:
    """A title that holds the word « trailer » is no trailer; its trailer still is."""
    film = _put(tmp_path / "Trailer Park (2008)", "Trailer Park.mkv")
    (film.parent / "Trailer Park-trailer.mkv").write_bytes(b"\x00" * 128)
    assert _main_video(film.parent) == film


def test_a_loose_sample_goes_from_a_film_titled_proof(tmp_path: Path) -> None:
    """The film « Proof » loses its sample like any other, and keeps its video."""
    film = _put(tmp_path / "001-MOVIES" / "Proof", "Proof.mkv")
    sample = _put(film.parent, "grp-proof-sample.mkv")

    strip_sample_artifacts(tmp_path / "001-MOVIES", journal=RecordingJournal())

    assert (film.exists(), sample.exists()) == (True, False)


@pytest.mark.parametrize("title", SHOWS)
def test_a_journey_knows_the_videos_it_brought(tmp_path: Path, title: str) -> None:
    """The videos of the release are remembered before its sort."""
    show = tmp_path / title
    _put(show, "Extras.S01E01.mkv")
    _put(show / "Sample", "clip.mkv")
    assert len(videos_brought(show)) == 1


@pytest.mark.parametrize("title", ["Extras", "Extras (2005)", "Proof", "Sample", "Trailers"])
def test_the_index_says_the_episodes_no_number_places(title: str) -> None:
    """A show's video under its release's name is listed; its trailer, its sample and its bonus are not."""
    conn = MagicMock(spec=sqlite3.Connection)
    folders = {"": "Extras.mkv", "Trailers": "a.mkv", "Sample": "b.mkv", "Extras": "c.mkv"}
    conn.execute.return_value = [
        (number, 1, name, 1, f"series/{title}/{below}".rstrip("/"), "Disk")
        for number, (below, name) in enumerate(folders.items())
    ]
    assert [one.name for one in episode_files.unplaced_files(conn)] == ["Extras.mkv"]


@pytest.mark.parametrize("title", ["Extras", "Trailers", "Films", "Show"])
def test_the_index_reads_the_sheet_of_the_medium_s_own_folder(tmp_path: Path, title: str) -> None:
    """The medium's folder holds its sheet and its images whatever its title; its bonus folder does not."""
    media = tmp_path / title
    assert _resolve_item_root_dir(media / "tvshow.nfo", media) == media
    assert _resolve_item_root_dir(media / "Saison 01" / "S01E01.mkv", media) == media
    assert _resolve_item_root_dir(media / "Extras" / "bonus.mkv", media) is None


def test_what_is_written_for_the_medium_trailers_is_its_own(tmp_path: Path) -> None:
    """The sheet of the show « Trailers » is recorded for it, and its trailer as any show's."""
    show = tmp_path / "Trailers"
    sheet = _put(show, "tvshow.nfo")
    trailer = _put(show / "Trailers", "Trailers.mp4")

    assert _medium_folder(sheet) == _medium_folder(trailer) == show
    assert find_trailer_in_media_dir(show) == trailer


@pytest.mark.parametrize("name", ["Extras.INTEGRALE.FRENCH.DVDRip", "Extras.S01E01.FRENCH", "Extras.S01.FRENCH"])
def test_a_release_of_the_show_extras_is_no_bonus_disc(name: str) -> None:
    """The first word of a release's name is its title's."""
    assert not _is_only_extras(name)
    assert _is_only_extras("Dune.2021.BONUS.VOSTFR")


@pytest.mark.parametrize("title", SHOWS)
def test_the_readers_that_were_right_stay_so(tmp_path: Path, title: str) -> None:
    """The sort, the seasons read on the disk, the verification and the subtitles already looked below the folder."""
    show = tmp_path / title
    episode = _put(show / "Extras.S01.FRENCH-GRP", "Extras.S01E01.mkv")
    _put(show / "Sample", "Extras.S09E01.mkv")
    below = episode.relative_to(show)

    assert detect_dir_type(episode.parent) is FileType.TVSHOW
    assert _local_show_seasons(show) == {1}
    assert episode_videos(show) == [below]
    assert _read_tree(show).videos == [below]


@pytest.mark.parametrize("reader", [is_sample_path, is_extras_path, is_trailer_path, in_trailers_folder])
def test_a_path_of_another_root_is_refused(reader: Any) -> None:
    """A caller that gives an absolute path without its medium's folder fails, in place of a wrong answer."""
    with pytest.raises(ValueError):
        reader(PurePath(), Path("/disk/Proof/S01E01.mkv"))
    with pytest.raises(ValueError):
        reader(Path("/disk/Show"), Path("S01E01.mkv"))
