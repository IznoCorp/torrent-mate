"""Never lose a staged film at sort (row 646, R3 / K-2 / K-6).

A movie folder the sort finds under the name it would give its own is a STAGED film, perhaps the
only copy of a download whose torrent was moved at ingest. It is replaced only when the identity is
proven (the provider ids of both NFOs read and equal, through the dispatch guard's readers); a
replace that leaves the old film in ``.tmp_sort_old_<Title (Year)>`` is recovered by the crash-recovery
sweep, never ignored. Every failure here is a real tree under ``tmp_path``.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import Tunnel, TunnelId
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.staging import folder_name
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.dispatch.crash_recovery import (
    LEGACY_REPLACE_BACKUP_SUFFIX,
    SORT_PARKED_PREFIX,
    DryRunPolicy,
    RootKind,
    SweepRoot,
    sweep_orphans,
)
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.enforce._items import media_folders
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_DELETE, OP_MOVE
from personalscraper.models import StepReport
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.pipeline_protocol import StepContext
from personalscraper.pipeline_steps import SortStep
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.run import _needs_repair
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.run import run_sort, sort_one
from personalscraper.sorter.sorter import REPLACE_MERGE_LANDING, REPLACE_UNLISTED, REPLACE_UNPROVEN, Sorter
from personalscraper.verify.verifier import Verifier
from tests._provider_ids import write_id_nfo
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_RELEASE = "Movie.Title.2024.1080p"

needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")

#: The names a parked film may carry: the sorter's own, and the one older code gave it.
_PARKED_NAMES = pytest.mark.parametrize(
    "parked_name",
    [f"{SORT_PARKED_PREFIX}Movie Title (2024)", f"Movie Title (2024){LEGACY_REPLACE_BACKUP_SUFFIX}"],
    ids=["parked", "legacy"],
)


def _parked(staged: Path) -> Path:
    """Name the folder the sorter parks *staged* in while it replaces it.

    Args:
        staged: The staged film folder.

    Returns:
        Its parking folder, beside it.
    """
    return staged.parent / f"{SORT_PARKED_PREFIX}{staged.name}"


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
        assert not _parked(staged).exists()

    @pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
    def test_a_dry_run_refuses_where_the_real_run_refuses(self, staging: Path, config: Config, dry_run: bool) -> None:
        """Ruling (b): the preview of an unproven replace says skipped with the real run's reason, not dry-run."""
        staged = _staged(staging, tmdb=603)
        release = _incoming(staging, tmdb=None)

        result = Sorter(config=config, dry_run=dry_run).sort_item(release, staging)

        assert (result.status, result.code, result.message) == (
            "skipped",
            StepReasonCode.SORT_ALREADY_EXISTS,
            REPLACE_UNPROVEN,
        )
        assert (staged / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").read_text() == "NEW"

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
        assert not _parked(staged).exists()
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
            if (_parked(staged) / "extras").exists():
                (_parked(staged) / "extras").chmod(0o700)

        backup = _parked(staged)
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
            if (_parked(staged) / "extras").exists():
                (_parked(staged) / "extras").chmod(0o700)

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

        backup = _parked(staged)
        assert result.status == "error"
        assert (backup / "old.mkv").read_text() == "OLD"
        assert (release / "new.mkv").read_text() == "NEW"


class TestOldTmpIsRecovered:
    """K-6: a parked film left by a kill between the move and the removal, under either name."""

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

    @_PARKED_NAMES
    def test_the_old_film_comes_back_when_its_place_is_free(self, staging: Path, parked_name: str) -> None:
        """A kill after the backup rename left no film at its name: the sweep puts the old one back."""
        movies = staging / "001-MOVIES"
        backup = movies / parked_name
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")

        swept = self._sweep(staging)

        assert swept == 1
        assert (movies / "Movie Title (2024)" / "old.mkv").read_text() == "OLD"
        assert not backup.exists()

    @_PARKED_NAMES
    def test_the_old_film_is_left_and_reported_when_its_place_is_taken(
        self, staging: Path, caplog: pytest.LogCaptureFixture, parked_name: str
    ) -> None:
        """A kill after the move left both: the old film is kept, never deleted, and the sweep says so."""
        movies = staging / "001-MOVIES"
        backup = movies / parked_name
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

    @_PARKED_NAMES
    def test_a_restore_is_journaled_as_a_move(self, staging: Path, parked_name: str) -> None:
        """The film put back leaves one move row, from its parking folder to its place."""
        movies = staging / "001-MOVIES"
        backup = movies / parked_name
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")
        journal = _Journal()

        swept = sweep_orphans([SweepRoot(staging, RootKind.MEDIA_TREE)], dry_run=False, destruction=journal)

        original = movies / "Movie Title (2024)"
        assert swept == 1
        assert journal.rows == [(OP_MOVE, backup, f"{backup} -> {original}")]

    @_PARKED_NAMES
    def test_a_place_that_cannot_be_read_keeps_the_film_parked(
        self, staging: Path, parked_name: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The place's stat answers EACCES: it cannot be told free, so nothing is renamed onto it."""
        movies = staging / "001-MOVIES"
        backup = movies / parked_name
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")
        original = movies / "Movie Title (2024)"
        real_stat, real_lstat = Path.stat, Path.lstat

        def failing(real: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
            """Wrap a stat so that it fails on the film's place only."""

            def wrapped(self: Path, *args: object, **kwargs: object) -> os.stat_result:
                if self == original:
                    raise PermissionError(13, "Permission denied")
                return real(self, *args, **kwargs)

            return wrapped

        monkeypatch.setattr(Path, "stat", failing(real_stat))
        monkeypatch.setattr(Path, "lstat", failing(real_lstat))
        with caplog.at_level("ERROR"):
            swept = self._sweep(staging)
        monkeypatch.undo()

        assert swept == 0
        assert (backup / "old.mkv").read_text() == "OLD"
        assert not original.exists()
        assert any("old_tmp_left" in record.getMessage() for record in caplog.records)

    @needs_non_root
    @_PARKED_NAMES
    def test_a_film_that_cannot_be_put_back_stays_parked(
        self, staging: Path, parked_name: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The category folder is read-only: the rename back fails, the film stays parked and is reported."""
        movies = staging / "001-MOVIES"
        backup = movies / parked_name
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")
        movies.chmod(0o500)
        try:
            with caplog.at_level("ERROR"):
                swept = self._sweep(staging)
        finally:
            movies.chmod(0o700)

        assert swept == 0
        assert (backup / "old.mkv").read_text() == "OLD"
        assert not (movies / "Movie Title (2024)").exists()
        assert any("old_tmp_left" in record.getMessage() for record in caplog.records)

    @_PARKED_NAMES
    def test_a_preview_touches_nothing(self, staging: Path, parked_name: str) -> None:
        """A dry run counts the backup it would restore and moves nothing."""
        movies = staging / "001-MOVIES"
        backup = movies / parked_name
        backup.mkdir()
        (backup / "old.mkv").write_text("OLD")

        swept = self._sweep(staging, dry_run=True, policy=DryRunPolicy.REPORT)

        assert swept == 1
        assert (backup / "old.mkv").exists()
        assert not (movies / "Movie Title (2024)").exists()


def test_the_replace_leaves_no_backup_behind(staging: Path, config: Config) -> None:
    """The happy replace keeps its crash-safe order: no parked film once it ends."""
    staged = _staged(staging, tmdb=603)
    release = _incoming(staging, tmdb=603)

    Sorter(config=config).sort_item(release, staging)

    assert sorted(path.name for path in staged.parent.iterdir()) == [staged.name]


class TestAParkedFilmIsNoStagedFilm:
    """Finding 1 of the review round: the film the sort parked is listed by no staging reader."""

    @needs_non_root
    def test_a_parked_film_left_by_the_sweep_is_listed_by_no_reader(
        self, staging: Path, config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A replace whose removal fails leaves the old film parked; the sweep leaves it; no reader takes it.

        Readers run on the real tree: the scraper's repair scan (``scraper/run.py``), enforce's media
        folders (``enforce/_items.py``), the verify listing that feeds dispatch, and the dispatch index
        rebuild (``dispatch/media_index.py``) over the same tree as a disk.
        """
        staged = TestReplaceFailures._staged_with_locked_extras(staging)
        release = _incoming(staging, tmdb=603)
        movies = staged.parent
        try:
            assert Sorter(config=config).sort_item(release, staging).status == "moved"
            sweep_orphans([SweepRoot(staging, RootKind.MEDIA_TREE)], dry_run=False)
        finally:
            for locked in movies.glob("*/extras"):
                locked.chmod(0o700)
        parked = [entry for entry in movies.iterdir() if entry != staged]
        assert len(parked) == 1, "the failed removal leaves the old film parked beside the new one"
        assert (parked[0] / "extras" / "bonus.mkv").read_text() == "BONUS"
        # Two NFOs make a listed folder need a repair: the scraper's scan then tells it was listed.
        for nfo in ("movie.nfo", "release.nfo"):
            (parked[0] / nfo).write_text("<movie/>", encoding="utf-8")

        assert not _needs_repair(movies, FileType.MOVIE)
        assert list(media_folders(movies, None)) == [staged]
        verified = Verifier(MagicMock(), NamingPatterns(), config).verify_all_movies(movies)
        assert [result.media_path for result in verified] == [staged]
        write_id_nfo(staged)
        write_id_nfo(parked[0])
        monkeypatch.setattr("personalscraper.dispatch.media_index.is_mounted", lambda _path: True)
        index = MediaIndex(config.paths.data_dir / "index.db", event_bus=EventBus())
        disk = DiskConfig(id="staging_as_disk", path=staging, categories=["movies"])
        assert index.rebuild([disk], categories={"movies": CategoryConfig(folder_name=movies.name)}) == 1


class TestTheSortNeverChoosesAParkedFilm:
    """The movie strategy never fuzzy-matches the sort onto a hidden folder (auditor's grant, strategies.py:74)."""

    def test_a_film_sorted_again_beside_its_parked_copy_goes_to_its_own_name(
        self, staging: Path, config: Config
    ) -> None:
        """A parked film is left, its place free; the same film comes again: it lands under its own name."""
        movies = staging / "001-MOVIES"
        clean = "The Lord of the Rings The Fellowship of the Ring (2001)"
        parked = movies / f"{SORT_PARKED_PREFIX}{clean}"
        parked.mkdir()
        (parked / "old.mkv").write_text("OLD")
        release = staging / "The.Lord.of.the.Rings.The.Fellowship.of.the.Ring.2001.1080p"
        release.mkdir()
        (release / "new.mkv").write_text("NEW")

        result = Sorter(config=config).sort_item(release, staging)

        assert result.destination == movies / clean
        assert (movies / clean / "new.mkv").read_text() == "NEW"
        assert sorted(entry.name for entry in parked.iterdir()) == ["old.mkv"]
        assert (parked / "old.mkv").read_text() == "OLD"

    @pytest.mark.parametrize(
        ("release", "folder"),
        [
            (".45.2006.1080p.BluRay.x264", "45 (2006)"),
            ("...And.Justice.for.All.1979.1080p.BluRay.x264", "And Justice for All (1979)"),
            (".hack.GU.Trilogy.2007.1080p.BluRay.x264", "hack GU Trilogy (2007)"),
        ],
    )
    def test_a_release_named_with_a_leading_dot_gets_a_visible_folder(self, release: str, folder: str) -> None:
        """The filter rests on this: the folder name the sort gives a film never starts with a dot."""
        assert NameCleaner().clean_for_folder(release) == folder


class TestTheJournalReachesTheSorter:
    """Finding 6 of the review round: each entry point hands its destructive journal to the sorter."""

    @staticmethod
    def _replace_waiting(staging: Path) -> tuple[Path, Path]:
        """Build a staged film and, in the ingest directory, the same film by id, waiting to replace it.

        Args:
            staging: The staging root.

        Returns:
            The staged film and the ingested release.
        """
        staged = _staged(staging, tmdb=603)
        release = staging / "097-TEMP" / _RELEASE
        release.mkdir(parents=True)
        (release / "new.mkv").write_text("NEW")
        _nfo(release, 603)
        return staged, release

    @staticmethod
    def _assert_journaled(journal: _Journal, staged: Path) -> None:
        """Check the replaced film's removal left its intent row and its closing row.

        Args:
            journal: The recording journal.
            staged: The replaced staged film.
        """
        assert (staged / "new.mkv").read_text() == "NEW"
        assert [(op, path) for op, path, _detail in journal.rows] == [(OP_DELETE, _parked(staged))] * 2
        details = [detail or "" for _op, _path, detail in journal.rows]
        assert details[0].startswith(INTENT_PREFIX)
        assert not details[1].startswith((INTENT_PREFIX, FAILED_PREFIX))

    def test_run_sort_hands_its_journal_to_the_sorter(self, staging: Path, config: Config) -> None:
        """The batch sort's replace of a staged film is journaled in the port it was given."""
        staged, _release = self._replace_waiting(staging)
        journal = _Journal()

        run_sort(MagicMock(), staging, config, event_bus=EventBus(), destruction=journal)

        self._assert_journaled(journal, staged)

    def test_sort_one_hands_its_journal_to_the_sorter(self, staging: Path, config: Config) -> None:
        """A tunnel's sort of one item journals its replace in the port it was given."""
        staged, release = self._replace_waiting(staging)
        journal = _Journal()

        sort_one(release, config, event_bus=EventBus(), destruction=journal)

        self._assert_journaled(journal, staged)

    def test_the_tunnel_kernel_hands_its_journal_to_the_sort(self, staging: Path, config: Config) -> None:
        """The engine's sort rung journals a replace in the kernels' own port."""
        staged, release = self._replace_waiting(staging)
        journal = _Journal()
        kernels = EngineKernels(
            config=config,
            settings=Settings(),
            event_bus=EventBus(),
            registry=MagicMock(),
            torrent_client=None,
            acquire=None,
            destruction=journal,
        )

        kernels.sort(Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash=None), release)

        self._assert_journaled(journal, staged)

    def test_the_pipeline_sort_step_hands_the_app_journal_to_run_sort(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The pipeline's sort step forwards the composition root's journal unchanged."""
        captured: dict[str, object] = {}

        def _fake_run_sort(settings: object, **kwargs: object) -> StepReport:
            """Keep the arguments the step passes."""
            captured.update(kwargs)
            return StepReport(name="sort")

        monkeypatch.setattr("personalscraper.sorter.run.run_sort", _fake_run_sort)
        app = SimpleNamespace(
            settings=MagicMock(),
            config=MagicMock(),
            event_bus=MagicMock(),
            torrent_client=None,
            destruction=_Journal(),
            acquire=None,
        )
        ctx = StepContext(
            app=app,  # type: ignore[arg-type]
            run_id=uuid4(),
            dry_run=False,
            interactive=False,
            verbose=False,
            upstream={},
            extras={},
        )

        SortStep()(ctx)

        assert captured["destruction"] is app.destruction


def test_a_proven_replace_keeps_a_staged_film_holding_a_merge_landing(staging: Path, config: Config) -> None:
    """A staged film holding a ``.merging-`` landing is never replaced whole, even on a proven identity.

    The landing an interrupted merge left may hold the only copy (wave 3, correction 1). On the round-1 head the
    replace removed the old folder with it.
    """
    staged = _staged(staging, tmdb=7)
    release = _incoming(staging, tmdb=7)
    (staged / ".merging-Movie Title.mkv").write_bytes(b"landing")

    result = Sorter(config=config).sort_item(release, staging)

    assert result.status == "skipped"
    assert result.message == REPLACE_MERGE_LANDING
    assert result.code is StepReasonCode.SORT_MERGE_LANDING_KEPT
    assert (staged / ".merging-Movie Title.mkv").read_bytes() == b"landing"
    assert (release / "new.mkv").exists()


@needs_non_root
def test_a_proven_replace_keeps_a_staged_film_with_a_folder_it_cannot_list(staging: Path, config: Config) -> None:
    """A staged film holding a subfolder at ``chmod 000`` is never replaced whole: what it hides is unknown.

    On c36a9d0 ``rglob`` skipped the locked subfolder and the replace went on (correction 2, finding A).
    """
    staged = _staged(staging, tmdb=7)
    release = _incoming(staging, tmdb=7)
    locked = staged / "sub"
    locked.mkdir()
    (locked / ".merging-Movie Title.mkv").write_bytes(b"landing")
    locked.chmod(0)
    try:
        result = Sorter(config=config).sort_item(release, staging)
    finally:
        locked.chmod(0o755)

    assert result.status == "skipped"
    assert result.message == REPLACE_UNLISTED
    assert result.code is StepReasonCode.SORT_FOLDER_UNLISTED
    assert (locked / ".merging-Movie Title.mkv").read_bytes() == b"landing"
