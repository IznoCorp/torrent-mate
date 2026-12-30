"""Tests for ``clean_item`` and ``cleanup_item`` — clean and cleanup on one medium (K4b P5b).

``clean_item`` runs the archive extraction, the sample strip and the reclean on
one medium folder; ``cleanup_item`` removes the empty directories under one
folder. The batch ``reclean_folders`` calls ``reclean_folder`` once per medium,
and ``run_cleanup`` calls ``cleanup_item`` once per category directory it sweeps.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.fuzzy import FuzzyMatchConfig
from personalscraper.conf.staging import find_by_file_type, find_ingest_dir, folder_name
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.process import reclean as reclean_module
from personalscraper.process import run as run_module
from personalscraper.process.run import clean_item, cleanup_item, run_clean, run_cleanup
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS


def _config(tmp_path: Path) -> MagicMock:
    """Config mock: staging at ``tmp_path``, no disk to propagate renames to, default fuzzy match.

    Args:
        tmp_path: Staging root.

    Returns:
        The config mock.
    """
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    config.disks = []
    config.fuzzy_match = FuzzyMatchConfig()
    return config


def _polluted_movie(tmp_path: Path, release: str) -> Path:
    """Create a staged movie under its release name, with a scene ``Sample/`` directory.

    Args:
        tmp_path: Staging root.
        release: The release folder name.

    Returns:
        The movie folder.
    """
    folder = tmp_path / "001-MOVIES" / release
    (folder / "Sample").mkdir(parents=True)
    (folder / "Sample" / "clip.mkv").write_bytes(b"\x00")
    (folder / "movie.mkv").write_bytes(b"\x00" * 16)
    return folder


def test_clean_on_one_medium_leaves_the_other_untouched(tmp_path: Path) -> None:
    """``clean_item(A)`` strips A's sample and renames A; B keeps its name and its sample."""
    first = _polluted_movie(tmp_path, "Movie.Alpha.2024.1080p.BluRay.x264-GROUP")
    second = _polluted_movie(tmp_path, "Movie.Beta.2023.1080p.BluRay.x264-GROUP")
    bus = EventBus()
    items: list[str] = []
    bus.subscribe(ItemProgressed, lambda event: items.append(event.item))

    cleaned = clean_item(first, _config(tmp_path), dry_run=False, event_bus=bus, journal=RecordingJournal())

    assert not first.exists()
    assert cleaned.folder.parent == first.parent
    assert cleaned.folder.name == "Movie Alpha (2024)"
    assert (cleaned.folder / "movie.mkv").exists()
    assert not (cleaned.folder / "Sample").exists()
    assert cleaned.report.renames == {"Movie Alpha (2024)": first.name}
    assert (second / "Sample" / "clip.mkv").exists()
    assert set(items) == {first.name}


@pytest.mark.parametrize("batch", [False, True])
def test_the_clean_brings_a_releases_bonuses_up(tmp_path: Path, batch: bool) -> None:
    """A show's are named after its season, a film's are not: « Open Season 2 » is a title."""
    show = tmp_path / "002-TVSHOWS" / "Dark (2017)"
    film = tmp_path / "001-MOVIES" / "Open Season 2 (2008)"
    for folder, release in ((show, "Dark.Saison.1.FRENCH-GRP"), (film, "Open.Season.2.2008.1080p-GRP")):
        (folder / release / "Bonus").mkdir(parents=True)
        (folder / release / "Bonus" / "Making.of.mkv").write_bytes(b"bonus")
    config, bus, journal = _config(tmp_path), EventBus(), RecordingJournal()
    if batch:
        run_clean(MagicMock(), config, event_bus=bus, journal=journal)
    else:
        for folder in (show, film):
            clean_item(folder, config, event_bus=bus, journal=journal)
    assert (show / "Bonus" / "S01 - Making.of.mkv").is_file()
    assert (film / "Bonus" / "Making.of.mkv").is_file()


def test_the_batch_reclean_calls_the_kernel_once_per_medium(tmp_path: Path) -> None:
    """``run_clean`` over two polluted media hands each one to ``reclean_folder`` once."""
    first = _polluted_movie(tmp_path, "Movie.Alpha.2024.1080p.BluRay.x264-GROUP")
    second = _polluted_movie(tmp_path, "Movie.Beta.2023.1080p.BluRay.x264-GROUP")

    with patch.object(reclean_module, "reclean_folder", wraps=reclean_module.reclean_folder) as spy:
        report = run_clean(
            MagicMock(), _config(tmp_path), dry_run=False, event_bus=EventBus(), journal=RecordingJournal()
        )

    assert [call.args[0] for call in spy.call_args_list] == [first, second]
    assert report.renames == {"Movie Alpha (2024)": first.name, "Movie Beta (2023)": second.name}


def test_cleanup_on_one_medium_leaves_the_other_untouched(tmp_path: Path) -> None:
    """``cleanup_item(A)`` removes A's empty directories; B keeps its own."""
    first = tmp_path / "001-MOVIES" / "Alpha (2024)"
    second = tmp_path / "001-MOVIES" / "Beta (2023)"
    for folder in (first, second):
        (folder / "empty" / "deeper").mkdir(parents=True)
        (folder / "movie.mkv").write_bytes(b"\x00")

    report = cleanup_item(
        first, config=_config(tmp_path), dry_run=False, event_bus=EventBus(), journal=RecordingJournal()
    )

    assert report.success_count == 2
    assert not (first / "empty").exists()
    assert first.exists()
    assert (second / "empty" / "deeper").exists()


def test_the_batch_cleanup_calls_the_kernel_once_per_swept_directory(tmp_path: Path) -> None:
    """``run_cleanup`` hands each directory it sweeps to ``cleanup_item`` once."""
    config = _config(tmp_path)

    with patch.object(run_module, "cleanup_item", wraps=run_module.cleanup_item) as spy:
        run_cleanup(MagicMock(), config, dry_run=False, event_bus=EventBus(), journal=RecordingJournal())

    swept = [
        folder_name(find_by_file_type(config, FileType.MOVIE)),
        folder_name(find_by_file_type(config, FileType.TVSHOW)),
        folder_name(find_ingest_dir(config)),
        folder_name(find_by_file_type(config, FileType.OTHER)),
    ]
    assert [call.args[0] for call in spy.call_args_list] == [tmp_path / name for name in swept]
