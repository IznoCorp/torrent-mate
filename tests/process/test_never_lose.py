"""Regression tests: the clean and cleanup steps never lose a staged or library file (row 660, group A).

Each test drives one destroying path of ``process/`` on a real ``tmp_path`` tree and asserts what is
left on disk (report-audit4-destroying-paths.md N-1, N-2, N-4, N-7, N-9).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper._fs_utils import is_apple_double
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.fuzzy import FuzzyMatchConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.core.destruction_port import require_destruction
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, PARTIAL_PREFIX
from personalscraper.process import cleanup, extract
from personalscraper.process._journal import merge_failure
from personalscraper.process.cleanup import cleanup_empty_dirs
from personalscraper.process.dedup import dedup_folders
from personalscraper.process.extract import strip_sample_artifacts
from personalscraper.process.reclean import is_title_polluted, reclean_folder
from personalscraper.process.run import clean_item, run_clean
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.rename_service import _merge_dirs
from personalscraper.sorter.cleaner import NameCleaner
from tests._archives import listed
from tests._destruction_journal import RecordingJournal
from tests._provider_ids import same_identity, write_id_nfo
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_PART_1 = "Harry Potter and the Deathly Hallows Part 1 (2010)"
_PART_2 = "Harry Potter and the Deathly Hallows Part 2 (2011)"


def _staged_film(category: Path, name: str, video: str) -> Path:
    """Stage one film folder holding one video.

    Args:
        category: The staging category directory.
        name: The folder name.
        video: The video file name.

    Returns:
        The folder.
    """
    folder = category / name
    folder.mkdir(parents=True)
    (folder / video).write_bytes(b"video")
    return folder


@pytest.mark.parametrize("ids", ["different", "none"])
def test_dedup_never_merges_two_films_whose_identity_is_not_proven(tmp_path: Path, ids: str) -> None:
    """N-1: two parts of a film score above the fuzzy threshold; without equal ids both stay apart."""
    movies = tmp_path / "001-MOVIES"
    part_1 = _staged_film(movies, _PART_1, "part1.mkv")
    part_2 = _staged_film(movies, _PART_2, "part2.mkv")
    if ids == "different":
        write_id_nfo(part_1, "movie", "12444")
        write_id_nfo(part_2, "movie", "12445")

    reasons: list[StepReason] = []
    merged, _failed = dedup_folders(movies, journal=RecordingJournal(), media_type="movie", reasons=reasons)

    assert merged == 0
    assert reasons == [
        StepReason(StepReasonCode.CLEAN_MERGE_IDENTITY_UNVERIFIED, {"name": _PART_1, "newName": _PART_2})
    ]
    assert (part_1 / "part1.mkv").is_file()
    assert (part_2 / "part2.mkv").is_file()


def test_sample_strip_never_removes_a_media_folder_named_proof(tmp_path: Path) -> None:
    """N-2: the show « Proof » sits directly under its category; it is a medium, not a sample."""
    tvshows = tmp_path / "002-TVSHOWS"
    episode = tvshows / "Proof" / "Saison 01" / "Proof - S01E01.mkv"
    episode.parent.mkdir(parents=True)
    episode.write_bytes(b"episode")

    strip_sample_artifacts(tvshows, journal=RecordingJournal())

    assert episode.is_file()


def test_sample_strip_keeps_a_full_size_video_whose_name_ends_in_sample(tmp_path: Path) -> None:
    """N-7: an episode titled « The Sample » is a full video, not a preview clip."""
    tvshows = tmp_path / "002-TVSHOWS"
    episode = tvshows / "Show" / "Saison 02" / "Show.S02E03.The.Sample.mkv"
    episode.parent.mkdir(parents=True)
    with episode.open("wb") as handle:
        handle.truncate(200 * 1024 * 1024)  # sparse: the size counts, not the bytes

    strip_sample_artifacts(tvshows, journal=RecordingJournal())

    assert episode.is_file()


@pytest.mark.parametrize("name", ["Charlotte's Web (2006)", "Dark Web (2019)", "Cam (2018)", "Dolby"])
def test_reclean_never_renames_on_a_title_word_alone(tmp_path: Path, name: str) -> None:
    """N-4: a real title holding one word guessit reads as a source or codec is not release debris."""
    folder = tmp_path / "001-MOVIES" / name
    folder.mkdir(parents=True)

    result = reclean_folder(folder, NameCleaner(), journal=RecordingJournal(), media_type="movie")

    assert result.folder == folder
    assert folder.is_dir()


def test_reclean_never_spills_a_medium_into_its_category_on_an_empty_clean_name(tmp_path: Path) -> None:
    """N-4: a release name with no title left once cleaned is never renamed to the category itself."""
    movies = tmp_path / "001-MOVIES"
    folder = movies / "WEB.DTS.x264-GRP"
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_bytes(b"video")

    result = reclean_folder(folder, NameCleaner(), journal=RecordingJournal(), media_type="movie")

    assert result.folder == folder
    assert (folder / "movie.mkv").is_file()
    assert not (movies / "movie.mkv").exists()


def test_cleanup_never_unlinks_a_file_that_landed_after_the_emptiness_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """N-9: only what the cleanup listed and judged junk is removed; a file copied in meanwhile stays."""
    category = tmp_path / "001-MOVIES"
    folder = category / "Arriving"
    folder.mkdir(parents=True)
    (folder / ".DS_Store").write_bytes(b"junk")
    late = folder / "late.mkv"
    judge = cleanup._is_effectively_empty

    def judge_then_a_copy_lands(*args: object) -> bool:
        """Answer as the cleanup does, then let a hand copy land in the folder."""
        answer = judge(*args)  # type: ignore[arg-type]
        late.write_bytes(b"video")
        return answer

    monkeypatch.setattr(cleanup, "_is_effectively_empty", judge_then_a_copy_lands)

    cleanup_empty_dirs(category, journal=RecordingJournal())

    assert late.is_file()


def _config(staging: Path) -> MagicMock:
    """Config mock: staging at *staging*, the canonical staging layout, default fuzzy match.

    Args:
        staging: Staging root.

    Returns:
        The config mock.
    """
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = staging
    config.disks = []
    config.fuzzy_match = FuzzyMatchConfig()
    return config


def test_reclean_never_merges_into_a_folder_whose_identity_is_not_proven(tmp_path: Path) -> None:
    """N-1 in reclean: the cleaned name exists beside it, neither has an id: nothing is merged, it asks."""
    movies = tmp_path / "001-MOVIES"
    polluted = _staged_film(movies, "Movie.Beta.2023.1080p.BluRay.x264-GROUP", "movie.mkv")
    existing = _staged_film(movies, "Movie Beta (2023)", "other.mkv")

    result = reclean_folder(polluted, NameCleaner(), journal=RecordingJournal(), media_type="movie")

    assert result.folder == polluted
    assert (polluted / "movie.mkv").is_file()
    assert sorted(p.name for p in existing.iterdir()) == ["other.mkv"]
    assert result.report.reasons == [
        StepReason(
            StepReasonCode.CLEAN_MERGE_IDENTITY_UNVERIFIED,
            {"name": "Movie.Beta.2023.1080p.BluRay.x264-GROUP", "newName": "Movie Beta (2023)"},
        )
    ]


def test_batch_clean_merges_two_shows_proven_one_by_their_tvshow_nfo(tmp_path: Path) -> None:
    """N-1: the shows' category reads ``tvshow.nfo``; equal ids there let the dedup merge, journaled."""
    tvshows = tmp_path / "002-TVSHOWS"
    sparse = _staged_film(tvshows, "Shrinking", "S01E01.mkv")
    full = _staged_film(tvshows, "Shrinking (2023)", "S01E02.mkv")
    same_identity("show", sparse, full)
    (full / "poster.jpg").write_bytes(b"poster")
    journal = RecordingJournal()

    run_clean(MagicMock(), _config(tmp_path), event_bus=EventBus(), journal=journal)

    assert not sparse.exists()
    assert (full / "S01E01.mkv").is_file()
    assert [(row["op"], row["path"], row["detail"]) for row in journal.rows] == [
        ("overwrite", str(full), f"{INTENT_PREFIX}dedup merge of Shrinking"),
        ("overwrite", str(full), "dedup merge of Shrinking"),
    ]


def test_tunnel_clean_merges_a_show_into_its_clean_name_on_its_tvshow_nfo(tmp_path: Path) -> None:
    """N-1: a tunnel's medium under the shows' category is proven by ``tvshow.nfo``, its merge journaled."""
    tvshows = tmp_path / "002-TVSHOWS"
    polluted = _staged_film(tvshows, "Shrinking.S01.1080p.WEB.x264-GRP", "S01E01.mkv")
    existing = _staged_film(tvshows, "Shrinking S01", "S01E02.mkv")
    same_identity("show", polluted, existing)
    journal = RecordingJournal()

    cleaned = clean_item(polluted, _config(tmp_path), event_bus=EventBus(), journal=journal)

    assert cleaned.folder == existing
    assert (existing / "S01E01.mkv").is_file()
    assert [row["detail"] for row in journal.rows] == [
        f"{INTENT_PREFIX}reclean merge of Shrinking.S01.1080p.WEB.x264-GRP",
        "reclean merge of Shrinking.S01.1080p.WEB.x264-GRP",
    ]


@pytest.mark.parametrize(("name", "polluted"), [("Movie.2020.WEB", True), ("Jury.Duty", False)])
def test_a_release_written_name_with_one_source_word_is_debris(name: str, polluted: bool) -> None:
    """N-4: a source word in a dotted release name is debris; a dotted name with no release token is not."""
    assert is_title_polluted(name) is polluted


@pytest.mark.parametrize(
    ("name", "clean_name"),
    [
        # Releases written with spaces: the source word stands after the year, debris.
        ("Dune 2021 BluRay", "Dune (2021)"),
        ("Film (2020) WEB", "Film (2020)"),
        ("Dune 2021 BluRay WEB", "Dune (2021)"),
        # Real titles: a film, a film, a 2018 film, a series — never judged polluted.
        ("Charlotte's Web", None),
        ("Extra Ordinary (2019)", None),
        ("Cam.2018", None),
        ("Web_Therapy", None),
    ],
)
def test_reclean_tells_a_release_s_source_word_from_a_title_word(
    tmp_path: Path, name: str, clean_name: str | None
) -> None:
    """N-4 and its review: a source word after the year is debris, however written; before it, a title word."""
    movies = tmp_path / "001-MOVIES"
    folder = _staged_film(movies, name, "movie.mkv")

    result = reclean_folder(folder, NameCleaner(), journal=RecordingJournal(), media_type="movie")

    assert is_title_polluted(name) is (clean_name is not None)
    assert result.folder == (folder if clean_name is None else movies / clean_name)
    assert (result.folder / "movie.mkv").is_file()


@pytest.mark.parametrize(
    ("step", "source_name", "target_name"),
    [("dedup", "Shrinking", "Shrinking (2023)"), ("reclean", "Shrinking.S01.1080p.WEB.x264-GRP", "Shrinking S01")],
)
def test_a_merge_whose_second_move_fails_is_journaled_failed_and_loses_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, source_name: str, target_name: str
) -> None:
    """R-5 and its review: the move comes before any unlink; a partial merge closes its intent ``failed``."""
    tvshows = tmp_path / "002-TVSHOWS"
    source = _staged_film(tvshows, source_name, "a.mkv")
    (source / "b.mkv").write_bytes(b"new b")
    target = _staged_film(tvshows, target_name, "b.mkv")  # the target's own copy, which the merge replaces
    (target / "poster.jpg").write_bytes(b"poster")
    (target / "fanart.jpg").write_bytes(b"fanart")
    same_identity("show", source, target)
    journal = RecordingJournal()
    move = shutil.move

    def refuse_b(src: str, dst: str) -> object:
        """Move every item but ``b.mkv``, whose move the filesystem refuses."""
        if Path(src).name == "b.mkv":
            raise PermissionError(f"refused: {src}")
        return move(src, dst)

    monkeypatch.setattr(shutil, "move", refuse_b)

    if step == "dedup":
        dedup_folders(tvshows, journal=journal, media_type="tvshow")
    else:
        reclean_folder(source, NameCleaner(), journal=journal, media_type="tvshow")

    assert (target / "a.mkv").is_file()
    assert (source / "b.mkv").read_bytes() == b"new b"
    assert (target / "b.mkv").read_bytes() == b"video"
    detail = f"{step} merge of {source_name}"
    assert [row["detail"] for row in journal.rows] == [
        f"{INTENT_PREFIX}{detail}",
        f"{PARTIAL_PREFIX}{detail}: moved a.mkv, tvshow.nfo; stayed b.mkv",
    ]


def test_a_merge_that_moved_nothing_closes_failed_and_one_that_moved_some_closes_partial(tmp_path: Path) -> None:
    """R-5 control: ``partial`` only when something reached the target, else ``failed`` (nothing destroyed)."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.mkv").write_bytes(b"a")
    (source / "b.mkv").write_bytes(b"b")
    undone = merge_failure(source)

    assert undone((0, 2)) == (FAILED_PREFIX, "moved ; stayed a.mkv, b.mkv")
    (source / "a.mkv").unlink()  # the merge moved a.mkv away
    assert undone((1, 1)) == (PARTIAL_PREFIX, "moved a.mkv; stayed b.mkv")
    assert undone((2, 0)) is None


def test_a_merge_stopped_before_its_landing_is_renamed_leaves_no_apple_double(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R-5 control: an item named « _… » stopped between the unlink and the rename is no sidecar."""
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "_extras.mkv").write_bytes(b"the only copy")
    (target / "_extras.mkv").write_bytes(b"replaced")
    rename = Path.rename

    def stop_on_landing(self: Path, dest: Path) -> Path:
        """Stop the process when the landed item is renamed onto its place."""
        if Path(dest).name == "_extras.mkv":
            raise KeyboardInterrupt
        return rename(self, dest)

    monkeypatch.setattr(Path, "rename", stop_on_landing)

    with pytest.raises(KeyboardInterrupt):
        _merge_dirs(source, target)

    (left,) = [entry for entry in target.iterdir()]
    assert left.read_bytes() == b"the only copy"
    assert not is_apple_double(left.name)


def test_a_sample_named_file_whose_size_cannot_be_read_is_not_a_clip(tmp_path: Path) -> None:
    """N-7: an unknown size is kept, never read as a clip's."""
    assert extract._is_sample_clip(tmp_path / "gone-sample.mkv") is False


def test_cleanup_journals_each_removal_before_and_after_it(tmp_path: Path) -> None:
    """R-5: the intent row first, then the act's row."""
    category = tmp_path / "001-MOVIES"
    empty = category / "Empty"
    empty.mkdir(parents=True)
    journal = RecordingJournal()

    cleanup_empty_dirs(category, journal=journal)

    assert [(row["op"], row["path"], row["actor"], row["detail"]) for row in journal.rows] == [
        ("delete", str(empty), "cleanup", f"{INTENT_PREFIX}empty staging directory removed"),
        ("delete", str(empty), "cleanup", "empty staging directory removed"),
    ]


def test_a_removal_that_fails_closes_its_intent_with_a_failed_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R-5: a refused ``rmdir`` leaves the intent row closed by a ``failed`` row, never by the act's."""
    category = tmp_path / "001-MOVIES"
    empty = category / "Empty"
    empty.mkdir(parents=True)
    journal = RecordingJournal()

    def refuse(self: Path) -> None:
        """Refuse every directory removal."""
        raise PermissionError(f"refused: {self}")

    monkeypatch.setattr(Path, "rmdir", refuse)

    cleanup_empty_dirs(category, journal=journal)

    assert empty.is_dir()
    assert [row["detail"] for row in journal.rows] == [
        f"{INTENT_PREFIX}empty staging directory removed",
        f"{FAILED_PREFIX}empty staging directory removed",
    ]


def test_sample_strip_journals_the_directory_and_the_clip(tmp_path: Path) -> None:
    """R-5: a stripped ``Sample/`` directory and a stripped clip each get their two rows."""
    movies = tmp_path / "001-MOVIES"
    sample_dir = movies / "Movie (2020)" / "Sample"
    sample_dir.mkdir(parents=True)
    clip = movies / "Movie (2020)" / "movie-sample.mkv"
    clip.write_bytes(b"clip")
    journal = RecordingJournal()

    strip_sample_artifacts(movies, journal=journal)

    assert [(row["path"], row["detail"]) for row in journal.rows] == [
        (str(sample_dir), f"{INTENT_PREFIX}sample directory stripped"),
        (str(sample_dir), "sample directory stripped"),
        (str(clip), f"{INTENT_PREFIX}sample clip stripped"),
        (str(clip), "sample clip stripped"),
    ]


def test_extraction_journals_each_consumed_volume(tmp_path: Path) -> None:
    """R-5: each archive volume removed after a good extraction gets its two rows."""
    release = tmp_path / "001-MOVIES" / "Movie.2020.1080p.BluRay.x264-GRP"
    release.mkdir(parents=True)
    volume = release / "movie.rar"
    volume.write_bytes(b"rar")

    class _Rar:
        """One archive of one volume, extracting one video."""

        def __init__(self, path: str) -> None:
            """Hold nothing."""

        def __enter__(self) -> _Rar:
            """Open."""
            return self

        def __exit__(self, *exc: object) -> None:
            """Close."""

        def infolist(self) -> list[object]:
            """The video."""
            return [listed("movie.mkv", b"video")]

        def volumelist(self) -> list[str]:
            """The one volume."""
            return [str(volume)]

        def extractall(self, path: str) -> None:
            """Write the video."""
            (Path(path) / "movie.mkv").write_bytes(b"video")

    journal = RecordingJournal()
    with patch("rarfile.RarFile", _Rar):
        extract.extract_release_archives(tmp_path / "001-MOVIES", journal=journal)

    assert not volume.exists()
    assert [(row["path"], row["detail"]) for row in journal.rows] == [
        (str(volume), f"{INTENT_PREFIX}extracted archive volume removed"),
        (str(volume), "extracted archive volume removed"),
    ]


def test_a_destroying_step_refuses_to_run_without_a_journal() -> None:
    """R-5: the port is required; a composition root that wired none stops the step before any act."""
    journal = RecordingJournal()

    assert require_destruction(journal) is journal
    with pytest.raises(RuntimeError, match="no destructive journal"):
        require_destruction(None)


def _config_with_disk(tmp_path: Path, disk: Path) -> Config:
    """Build a Config with one mounted disk holding a ``001-MOVIES`` category.

    Args:
        tmp_path: The test's root.
        disk: The disk's mount point.

    Returns:
        The config.
    """
    return Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "torrents",
            staging_dir=tmp_path / "staging",
            data_dir=tmp_path / ".data",
        ),
        disks=[DiskConfig(id="disk_0", path=disk, categories=["movies"])],
        categories={"movies": CategoryConfig(folder_name="001-MOVIES")},
        staging_dirs=CANONICAL_STAGING_DIRS,
    )


def test_reclean_never_renames_a_library_folder(tmp_path: Path) -> None:
    """N-4: re-cleaning a staged name leaves the library folder of the same name where it is."""
    release = "Movie.Beta.2023.1080p.BluRay.x264-GROUP"
    staged = tmp_path / "staging" / "001-MOVIES" / release
    staged.mkdir(parents=True)
    disk = tmp_path / "disk"
    library = disk / "001-MOVIES" / release
    library.mkdir(parents=True)
    (library / "movie.mkv").write_bytes(b"video")

    clean_item(staged, _config_with_disk(tmp_path, disk), event_bus=EventBus(), journal=RecordingJournal())

    assert (library / "movie.mkv").is_file()


@pytest.mark.parametrize(
    "disk_names",
    [
        ("Movie.Beta.2023.1080p.BluRay.x264-GROUP",),
        ("Movie Beta (2023)", "Movie.Beta.2023.1080p.BluRay.x264-GROUP"),
    ],
    ids=["disk-holds-the-old-name", "disk-holds-the-old-and-the-clean-name"],
)
def test_batch_reclean_leaves_every_disk_folder_as_it_is_and_says_nothing_of_a_disk(
    tmp_path: Path, disk_names: tuple[str, ...]
) -> None:
    """N-4: the batch reclean renames the staged folder only; disk folders keep their names, no reason names a disk."""
    release = "Movie.Beta.2023.1080p.BluRay.x264-GROUP"
    staged = tmp_path / "staging" / "001-MOVIES" / release
    staged.mkdir(parents=True)
    (staged / "movie.mkv").write_bytes(b"video")
    disk = tmp_path / "disk"
    for name in disk_names:
        (disk / "001-MOVIES" / name).mkdir(parents=True)
        (disk / "001-MOVIES" / name / "movie.mkv").write_bytes(name.encode())

    report = run_clean(MagicMock(), _config_with_disk(tmp_path, disk), event_bus=EventBus(), journal=RecordingJournal())

    assert sorted(p.name for p in (disk / "001-MOVIES").iterdir()) == sorted(disk_names)
    for name in disk_names:
        assert (disk / "001-MOVIES" / name / "movie.mkv").read_bytes() == name.encode()
    assert (tmp_path / "staging" / "001-MOVIES" / "Movie Beta (2023)" / "movie.mkv").is_file()
    assert [r for r in report.reasons if "disks" in r.params or r.code is StepReasonCode.CLEAN_RENAME_FAILED] == []
