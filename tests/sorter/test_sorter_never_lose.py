"""Never lose a staged film at sort (row 646, R3 / K-2 / K-6).

A movie folder the sort finds under the name it would give its own is a STAGED film, perhaps the
only copy of a download whose torrent was moved at ingest. It is replaced only when the identity is
proven (the provider ids of both NFOs read and equal, through the dispatch guard's readers); a
replace that leaves the old film in ``<Title (Year)>.old.tmp`` is recovered by the crash-recovery
sweep, never ignored. Every failure here is a real tree under ``tmp_path``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.crash_recovery import DryRunPolicy, RootKind, SweepRoot, sweep_orphans
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.sorter import Sorter
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_RELEASE = "Movie.Title.2024.1080p"

needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")


class _Journal:
    """A destructive journal that keeps its rows."""

    def __init__(self) -> None:
        """Start with no row."""
        self.rows: list[tuple[str, Path, str | None]] = []

    def record(self, *, op: str, path: Path | str, actor: str, detail: str | None = None, run_uid=None) -> None:
        """Keep one row.

        Args:
            op: The operation.
            path: What it is about.
            actor: Who acted.
            detail: The row's detail.
            run_uid: Unused.
        """
        self.rows.append((op, Path(path), detail))

    def reachable(self) -> bool:
        """Answer that the journal is there.

        Returns:
            Always ``True``.
        """
        return True


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """Provide a Config with CANONICAL_STAGING_DIRS pointing at tmp_path."""
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


@pytest.fixture
def staging(config: Config) -> Path:
    """Create the staging tree with its category folders."""
    root = config.paths.staging_dir
    for entry in config.staging_dirs:
        (root / folder_name(entry)).mkdir(parents=True, exist_ok=True)
    return root


def _nfo(folder: Path, tmdb: int | None) -> None:
    """Write a movie NFO naming a TMDB id (none when ``tmdb`` is ``None``)."""
    ids = f'<uniqueid type="tmdb" default="true">{tmdb}</uniqueid>' if tmdb is not None else ""
    (folder / "movie.nfo").write_text(f"<movie><title>Movie Title</title>{ids}</movie>", encoding="utf-8")


def _staged(staging: Path, *, tmdb: int | None) -> Path:
    """Build the staged film the release's name maps to, holding ``old.mkv``."""
    folder = staging / "001-MOVIES" / NameCleaner().clean_for_folder(_RELEASE)
    folder.mkdir(parents=True)
    (folder / "old.mkv").write_text("OLD")
    _nfo(folder, tmdb)
    return folder


def _incoming(staging: Path, *, tmdb: int | None) -> Path:
    """Build the release folder waiting to be sorted, holding ``new.mkv``."""
    release = staging / _RELEASE
    release.mkdir()
    (release / "new.mkv").write_text("NEW")
    if tmdb is not None:
        _nfo(release, tmdb)
    return release


class TestReplaceNeedsAnIdentity:
    """R3 / K-2: no replace of a staged film chosen on a fuzzy name without ids read and equal."""

    def test_an_incoming_folder_with_no_id_replaces_nothing(self, staging: Path, config: Config) -> None:
        """A release dir with no NFO shares a name with a staged film: the film stays, the release too."""
        staged = _staged(staging, tmdb=603)
        release = _incoming(staging, tmdb=None)

        result = Sorter(config=config).sort_item(release, staging)

        assert result.status == "skipped"
        assert result.code is StepReasonCode.SORT_ALREADY_EXISTS
        assert (staged / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").read_text() == "NEW"
        assert not list(staged.parent.glob("*.old.tmp"))

    def test_a_staged_film_with_no_id_is_not_replaced(self, staging: Path, config: Config) -> None:
        """The film in place carries no provider id: the identity is unproven, nothing is replaced."""
        staged = _staged(staging, tmdb=None)
        release = _incoming(staging, tmdb=603)

        result = Sorter(config=config).sort_item(release, staging)

        assert result.status == "skipped"
        assert (staged / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").exists()

    def test_another_film_by_id_is_not_replaced(self, staging: Path, config: Config) -> None:
        """Two NFOs name two TMDB ids: the staged film is another medium."""
        staged = _staged(staging, tmdb=603)
        release = _incoming(staging, tmdb=604)

        result = Sorter(config=config).sort_item(release, staging)

        assert result.status == "skipped"
        assert (staged / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").exists()

    @needs_non_root
    def test_an_unreadable_staged_nfo_is_not_read_as_no_conflict(self, staging: Path, config: Config) -> None:
        """The staged film's NFO answers EACCES: unknown is not equal."""
        staged = _staged(staging, tmdb=603)
        release = _incoming(staging, tmdb=603)
        (staged / "movie.nfo").chmod(0)
        try:
            result = Sorter(config=config).sort_item(release, staging)
        finally:
            (staged / "movie.nfo").chmod(0o644)

        assert result.status == "skipped"
        assert (staged / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").exists()

    def test_equal_ids_replace_the_film_and_journal_the_removal(self, staging: Path, config: Config) -> None:
        """The same TMDB id on both sides: the staged film is replaced, its removal journaled intent first."""
        staged = _staged(staging, tmdb=603)
        release = _incoming(staging, tmdb=603)
        journal = _Journal()

        result = Sorter(config=config, destruction=journal).sort_item(release, staging)

        assert result.status == "moved"
        assert (staged / "new.mkv").read_text() == "NEW"
        assert not (staged / "old.mkv").exists()
        assert not list(staged.parent.glob("*.old.tmp"))
        details = [detail or "" for _op, _path, detail in journal.rows]
        assert len(details) == 2
        assert details[0].startswith(INTENT_PREFIX)
        assert not details[1].startswith((INTENT_PREFIX, FAILED_PREFIX))


class TestReplaceFailures:
    """K-6: the failure branches of the replace, on a real tree."""

    @staticmethod
    def _staged_with_locked_extras(staging: Path) -> Path:
        """Build a staged film whose removal fails part way: a file of a read-only folder cannot be unlinked."""
        staged = _staged(staging, tmdb=603)
        locked = staged / "extras"
        locked.mkdir()
        (locked / "bonus.mkv").write_text("BONUS")
        locked.chmod(0o500)
        return staged

    @needs_non_root
    def test_a_backup_that_cannot_be_removed_after_a_good_move_is_still_a_move(
        self, staging: Path, config: Config
    ) -> None:
        """The new film is in place; the old one's removal fails: the sort says moved and the backup stays."""
        staged = self._staged_with_locked_extras(staging)
        release = _incoming(staging, tmdb=603)
        try:
            result = Sorter(config=config).sort_item(release, staging)
        finally:
            for leftover in staged.parent.glob("*.old.tmp/extras"):
                leftover.chmod(0o700)

        backup = staged.parent / f"{staged.name}.old.tmp"
        assert result.status == "moved"
        assert (staged / "new.mkv").read_text() == "NEW"
        assert not release.exists()
        assert (backup / "extras" / "bonus.mkv").exists()

    @needs_non_root
    def test_a_failed_removal_is_journaled_as_failed(self, staging: Path, config: Config) -> None:
        """The removal's intent row is closed by a failed row when the backup stays."""
        staged = self._staged_with_locked_extras(staging)
        release = _incoming(staging, tmdb=603)
        journal = _Journal()
        try:
            Sorter(config=config, destruction=journal).sort_item(release, staging)
        finally:
            for leftover in staged.parent.glob("*.old.tmp/extras"):
                leftover.chmod(0o700)

        details = [detail or "" for _op, _path, detail in journal.rows]
        assert details[0].startswith(INTENT_PREFIX)
        assert details[-1].startswith(FAILED_PREFIX)

    def test_a_move_that_fails_with_a_partial_destination_loses_neither_copy(
        self, staging: Path, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The move writes part of the destination then fails: the old film stays whole in its backup."""
        staged = _staged(staging, tmdb=603)
        release = _incoming(staging, tmdb=603)

        def _partial_move(src: str, dst: str, *args: object, **kwargs: object) -> None:
            """Write half of the destination, then fail like a dropped volume."""
            Path(dst).mkdir()
            (Path(dst) / "new.mkv.part").write_text("N")
            raise OSError("volume dropped")

        monkeypatch.setattr("personalscraper.sorter.sorter.shutil.move", _partial_move)

        result = Sorter(config=config).sort_item(release, staging)

        backup = staged.parent / f"{staged.name}.old.tmp"
        assert result.status == "error"
        assert (backup / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").read_text() == "NEW"


class TestOldTmpIsRecovered:
    """K-6: a ``<Title (Year)>.old.tmp`` left by a kill between the move and the removal."""

    @staticmethod
    def _sweep(staging: Path, *, dry_run: bool = False, policy: DryRunPolicy = DryRunPolicy.SKIP) -> int:
        """Run the crash-recovery sweep over the staging tree.

        Args:
            staging: The staging root.
            dry_run: Whether the sweep is a preview.
            policy: The root's dry-run policy.

        Returns:
            The sweep's count.
        """
        return sweep_orphans([SweepRoot(staging, RootKind.MEDIA_TREE, policy)], dry_run=dry_run)

    def test_the_old_film_comes_back_when_its_place_is_free(self, staging: Path) -> None:
        """A kill after the backup rename left no film at its name: the sweep puts the old one back."""
        movies = staging / "001-MOVIES"
        backup = movies / "Movie Title (2024).old.tmp"
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")

        swept = self._sweep(staging)

        assert swept == 1
        assert (movies / "Movie Title (2024)" / "old.mkv").read_text() == "OLD"
        assert not backup.exists()

    def test_the_old_film_is_left_and_reported_when_its_place_is_taken(
        self, staging: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A kill after the move left both: the old film is kept, never deleted, and the sweep says so."""
        movies = staging / "001-MOVIES"
        backup = movies / "Movie Title (2024).old.tmp"
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")
        taken = movies / "Movie Title (2024)"
        taken.mkdir()
        (taken / "new.mkv").write_text("NEW")

        with caplog.at_level("ERROR"):
            swept = self._sweep(staging)

        assert swept == 0
        assert (backup / "old.mkv").read_text() == "OLD"
        assert (taken / "new.mkv").read_text() == "NEW"
        assert any("old_tmp_left" in record.getMessage() for record in caplog.records)

    def test_a_preview_touches_nothing(self, staging: Path) -> None:
        """A dry run counts the backup it would restore and moves nothing."""
        movies = staging / "001-MOVIES"
        backup = movies / "Movie Title (2024).old.tmp"
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")

        swept = self._sweep(staging, dry_run=True, policy=DryRunPolicy.REPORT)

        assert swept == 1
        assert (backup / "old.mkv").exists()
        assert not (movies / "Movie Title (2024)").exists()


def test_the_replace_leaves_no_backup_behind(staging: Path, config: Config) -> None:
    """The happy replace keeps its crash-safe order: no ``.old.tmp`` once it ends."""
    staged = _staged(staging, tmdb=603)
    release = _incoming(staging, tmdb=603)

    Sorter(config=config).sort_item(release, staging)

    assert sorted(path.name for path in staged.parent.iterdir()) == [staged.name]
