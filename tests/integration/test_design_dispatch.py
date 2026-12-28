"""Design-contract tests for the dispatch + verify subsystem.

Pin points for ``docs/reference/storage.md`` (codename: ``dispatch``) and
``docs/reference/pipeline-internals.md`` (codename: ``pipeline``).
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from personalscraper.conf import ids as CID
from personalscraper.conf.models.categories import CategoryConfig, GenreMapping
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.conf.resolver import pick_disk_for
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._movie import replace
from personalscraper.dispatch._tv import purge_episode_conflicts
from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir, replace_tmp_dirs
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from tests.fixtures.config import CANONICAL_STAGING_DIRS


def _make_config(
    tmp_path: Path,
    *,
    disks: list[DiskConfig],
) -> Config:
    """Build a minimal Config for dispatch contract tests."""
    return Config(
        paths=PathConfig(
            torrent_complete_dir=tmp_path / "tc",
            staging_dir=tmp_path / "staging",
            data_dir=tmp_path / ".data",
        ),
        disks=disks,
        categories={CID.MOVIES: CategoryConfig(folder_name="Films")},
        custom_categories=[],
        genre_mapping=GenreMapping(
            default_movies_category=CID.MOVIES,
            default_tv_category=CID.TV_SHOWS,
        ),
        staging_dirs=CANONICAL_STAGING_DIRS,
    )


class TestMovieReplaceContract:
    """Movie replace semantics — DESIGN storage.md §Move Rules (dispatch)."""

    def test_replace_swaps_destination_atomically(self, tmp_path: Path) -> None:
        """Movie replace performs a transfer + atomic swap.

        Design: docs/reference/storage.md#move-rules-dispatch
        Design: docs/reference/pipeline-internals.md#dispatch
        Contract: For a movie whose destination folder already exists on
        the target disk, ``replace`` transfers ``source`` into a temporary
        sibling and atomically swaps it for the existing destination.
        After a successful call the destination contains the source's
        files and the source path is gone — last-writer-wins as the move
        rule prescribes.
        """
        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "dest"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "movie.mkv").write_bytes(b"new")
        (dest / "movie.mkv").write_bytes(b"old")

        ok = replace(source, dest)

        assert ok is True
        assert dest.exists()
        assert (dest / "movie.mkv").read_bytes() == b"new"
        assert not source.exists()

    def test_replace_rolls_back_when_rsync_transfer_fails(self, tmp_path: Path) -> None:
        """Rsync failure leaves source + destination untouched.

        Design: docs/reference/storage.md#move-rules-dispatch
        Contract: When Phase 1 (rsync transfer) fails, ``replace`` returns
        ``False`` and rolls back: the original destination keeps its
        content, the source is NOT consumed, and neither the new copy nor
        the parked original (``replace_tmp_dirs``) is left behind. This is the load-bearing
        invariant for the "atomic swap" claim — a partial swap that
        leaves either side in an inconsistent state would silently lose
        data on the next dispatch run.
        """
        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "dest"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "movie.mkv").write_bytes(b"new")
        (dest / "movie.mkv").write_bytes(b"old")

        # Force rsync to fail. ``_transfer.rsync`` is the only critical
        # I/O in Phase 1; making it return False simulates a transfer
        # error (out of disk, broken pipe, etc.) without needing to
        # actually run rsync.
        with patch("personalscraper.dispatch._movie._transfer.rsync", return_value=False):
            ok = replace(source, dest)

        assert ok is False, "replace must report failure when rsync fails"
        # Original destination preserved untouched.
        assert (dest / "movie.mkv").read_bytes() == b"old"
        # Source preserved (not consumed by Phase 3 cleanup).
        assert (source / "movie.mkv").read_bytes() == b"new"
        # No staging siblings leaked.
        assert not any(p.exists() for p in replace_tmp_dirs(dest))

    def test_replace_restores_original_when_swap_fails_mid_way(self, tmp_path: Path) -> None:
        """Mid-swap failure restores the original destination from backup.

        Design: docs/reference/storage.md#move-rules-dispatch
        Contract: If Phase 2 fails AFTER the original ``dest`` was
        parked as the old copy but BEFORE the new copy was
        renamed to ``dest``, ``replace`` rolls the backup back to
        ``dest`` so the on-disk view is identical to the pre-call
        state. Without this rollback, a swap failure would leave the
        media library missing the title entirely until a manual
        recovery — exactly the silent-data-loss mode the atomic-swap
        contract exists to prevent.
        """
        source = tmp_path / "source"
        dest = tmp_path / "disk" / "movies" / "dest"
        source.mkdir()
        dest.mkdir(parents=True)
        (source / "movie.mkv").write_bytes(b"new")
        (dest / "movie.mkv").write_bytes(b"old")

        real_rename = os.rename
        rename_count = 0

        def fake_rename(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            """Allow first rename (dest → the parked original), fail the second.

            This recreates the exact mid-swap state Phase 2's rollback
            block is designed to recover from.
            """
            nonlocal rename_count
            rename_count += 1
            if rename_count == 2:
                raise OSError(28, "simulated swap failure")  # ENOSPC
            real_rename(src, dst)

        # rsync writes a real new copy so the second rename has something
        # to act on; only os.rename is patched.
        with patch("personalscraper.dispatch._movie.os.rename", side_effect=fake_rename):
            ok = replace(source, dest)

        assert ok is False, "replace must report failure when the swap fails"
        # Pre-call view restored: dest exists with original content.
        assert dest.exists()
        assert (dest / "movie.mkv").read_bytes() == b"old"
        # No staging dirs leaked after rollback — both the parked original
        # (backup) and the new copy (successful Phase 1 transfer) must be cleaned up.
        assert not any(p.exists() for p in replace_tmp_dirs(dest))


class TestTvShowMergeContract:
    """TV-show merge semantics — DESIGN storage.md §Move Rules (dispatch)."""

    def test_purge_resolves_episode_conflicts_on_season_episode_key(self, tmp_path: Path) -> None:
        """Existing episode files matching the (season, episode) key are purged.

        Design: docs/reference/storage.md#move-rules-dispatch
        Design: docs/reference/pipeline-internals.md#dispatch
        Contract: TV-show merge keys episode files on the (season,
        episode) tuple, NOT the full filename. When the source carries
        a re-titled re-scrape of the same episode (e.g. EN
        ``S04E06 - YOU LOOK HORRIBLE.mkv`` vs FR ``S04E06 - T'AS UNE
        SALE GUEULE.mkv``), the existing destination copy must be moved
        out of the way before the rsync merge, otherwise both
        differently-named files would coexist on disk. Episodes that
        the source does not provide remain untouched (preserves
        existing content per the merge — not replace — rule).
        """
        source = tmp_path / "source"
        dest = tmp_path / "dest"
        backup = tmp_path / ".merge_backup"

        # Source carries a French re-scrape of S04E06 only.
        (source / "Saison 04").mkdir(parents=True)
        (source / "Saison 04" / "S04E06 - T'AS UNE SALE GUEULE.mkv").write_bytes(b"fr")

        # Destination has the English original of S04E06 plus E07 (untouched).
        (dest / "Saison 04").mkdir(parents=True)
        (dest / "Saison 04" / "S04E06 - YOU LOOK HORRIBLE.mkv").write_bytes(b"en")
        (dest / "Saison 04" / "S04E07 - HONEST DAY.mkv").write_bytes(b"keep")

        purge_episode_conflicts(source, dest, backup)

        # E06 (different filename, same key) was moved aside.
        assert not (dest / "Saison 04" / "S04E06 - YOU LOOK HORRIBLE.mkv").exists()
        # E07 (no source counterpart) is preserved on the destination.
        assert (dest / "Saison 04" / "S04E07 - HONEST DAY.mkv").exists()

    def test_existing_folder_matched_by_provider_id_when_name_differs(self, tmp_path: Path) -> None:
        """A title already on disk under a different folder name is matched by id.

        Design: docs/reference/storage.md#move-rules-dispatch
        Contract: "already exists" for the merge / replace rule is resolved by
        the canonical provider id, not only the folder name. A show on disk
        under a localized title and wrong year (``Rick et Morty (2006)``, TVDB
        275274) is recognised as the SAME item as the staging folder
        ``Rick and Morty (2013)`` (same TVDB 275274), so it resolves to the
        existing on-disk folder — its new season merges there instead of being
        dispatched as a duplicate. Without provider-id matching the
        differently-named folder falls through to ``moved`` and splits the show
        across two folders.
        """
        disk_show = tmp_path / "disk1" / "series animations" / "Rick et Morty (2006)"
        disk_show.mkdir(parents=True)
        (disk_show / "tvshow.nfo").write_text(
            '<?xml version="1.0"?><tvshow>'
            '<uniqueid type="tvdb" default="true">275274</uniqueid>'
            "<title>Rick and Morty</title></tvshow>",
            encoding="utf-8",
        )
        index = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
        index.add(
            IndexEntry(
                name="Rick et Morty (2006)",
                disk="disk1",
                category=CID.TV_SHOWS,
                path=str(disk_show),
                media_type="tvshow",
            )
        )

        staging_show = tmp_path / "staging" / "Rick and Morty (2013)"
        staging_show.mkdir(parents=True)
        (staging_show / "tvshow.nfo").write_text(
            '<?xml version="1.0"?><tvshow>'
            '<uniqueid type="tvdb" default="true">275274</uniqueid>'
            "<title>Rick and Morty</title></tvshow>",
            encoding="utf-8",
        )

        match = index.find("Rick and Morty (2013)", "tvshow", media_dir=staging_show)

        assert match is not None, "same-TVDB show under a different name must resolve to the existing folder"
        assert match.path == str(disk_show)


class TestStagingCommitContract:
    """Two-phase staging→commit pattern — DESIGN pipeline-internals.md §Staging→commit."""

    def test_move_new_writes_to_tmp_then_atomic_rename(self, tmp_path: Path) -> None:
        """Rsync to ``.tmp_dispatch_<len>_<category>_<name>``, then atomic ``os.rename``.

        Design: docs/reference/pipeline-internals.md#stagingcommit-pattern
        Contract: ``_move_new`` rsyncs the source into a hidden temporary
        directory ``.tmp_dispatch_<len>_<category>_<name>`` beside the category folder (outside
        any library section rooted at it, row 131), then
        atomically renames it to the destination. After a successful call,
        the destination exists with the source's content, the source is
        consumed, and the tmp staging directory is gone.
        """
        from personalscraper.dispatch._transfer import rsync

        source = tmp_path / "source"
        source.mkdir()
        (source / "movie.mkv").write_bytes(b"payload")
        dest_parent = tmp_path / "target_disk" / "Films"
        dest_parent.mkdir(parents=True)
        dest = dest_parent / "Movie (2024)"

        # Use real rsync if available, else a thin wrapper.
        with patch("personalscraper.dispatch._transfer.rsync", side_effect=rsync):
            with patch("personalscraper.dispatch._transfer.dir_size_gb", return_value=0.1):
                from personalscraper.dispatch.dispatcher import Dispatcher

                d = MagicMock(spec=Dispatcher)
                d._rsync = Dispatcher._rsync
                d._verify_transfer = Dispatcher._verify_transfer

                # Override delegates to use real paths.
                d._rsync = lambda s, dest_path, delete=False, **_kw: rsync(s, dest_path, delete=delete)
                d._verify_transfer = lambda s, dest_path, leave=frozenset(): True

                ok = Dispatcher._move_new(d, source, dest)

        assert ok is True
        assert dest.exists()
        assert (dest / "movie.mkv").read_bytes() == b"payload"
        assert not source.exists()
        assert not dispatch_tmp_dir(dest).exists()

    def test_move_new_cleans_orphan_tmp_from_previous_crash(self, tmp_path: Path) -> None:
        """Leftover ``.tmp_dispatch_*`` from a previous crash is cleaned first.

        Design: docs/reference/pipeline-internals.md#stagingcommit-pattern
        Contract: When ``_move_new`` finds an existing
        ``.tmp_dispatch_<len>_<category>_<name>`` directory before starting the transfer,
        it removes it first (crash residue), then proceeds with the fresh
        rsync. This guarantees that a partial transfer from a previous
        failed run cannot contaminate the current dispatch.
        """
        from personalscraper.dispatch._transfer import rsync

        source = tmp_path / "source"
        source.mkdir()
        (source / "movie.mkv").write_bytes(b"correct")
        dest_parent = tmp_path / "target_disk" / "Films"
        dest_parent.mkdir(parents=True)
        dest = dest_parent / "Movie (2024)"

        # Simulate a crash leftover: a stale tmp dir with stale content.
        orphan = dispatch_tmp_dir(dest)
        orphan.mkdir()
        (orphan / "stale.partial").write_bytes(b"corrupt")

        from personalscraper.dispatch.dispatcher import Dispatcher

        d = MagicMock(spec=Dispatcher)
        d._rsync = lambda s, dest_path, delete=False, **_kw: rsync(s, dest_path, delete=delete)
        d._verify_transfer = lambda s, dest_path, leave=frozenset(): True

        ok = Dispatcher._move_new(d, source, dest)

        assert ok is True
        assert (dest / "movie.mkv").read_bytes() == b"correct"
        assert not orphan.exists(), "orphan tmp must be cleaned"
        assert not source.exists()

    def test_move_new_rolls_back_tmp_when_rsync_fails(self, tmp_path: Path) -> None:
        """Failed rsync leaves no tmp residue and preserves the source.

        Design: docs/reference/pipeline-internals.md#stagingcommit-pattern
        Contract: If rsync to the tmp staging directory fails,
        ``_move_new`` removes the incomplete tmp directory, leaves the
        source intact, and returns ``False``. The disk is left in a
        consistent state — no partial transfer remains.
        """
        source = tmp_path / "source"
        source.mkdir()
        (source / "movie.mkv").write_bytes(b"unchanged")
        dest_parent = tmp_path / "target_disk" / "Films"
        dest_parent.mkdir(parents=True)
        dest = dest_parent / "Movie (2024)"

        from personalscraper.dispatch.dispatcher import Dispatcher

        d = MagicMock(spec=Dispatcher)
        d._rsync = lambda s, dest_path, delete=False, **_kw: False  # simulate failure

        ok = Dispatcher._move_new(d, source, dest)

        assert ok is False
        assert source.exists(), "source must be preserved on rsync failure"
        assert (source / "movie.mkv").read_bytes() == b"unchanged"
        assert not dest.exists()
        tmp = dispatch_tmp_dir(dest)
        assert not tmp.exists(), "tmp must be cleaned after rsync failure"


class TestNewMediaDiskSelectionContract:
    """New-media disk selection — DESIGN storage.md §Move Rules (dispatch)."""

    def test_pick_disk_for_returns_most_free_eligible(self, tmp_path: Path) -> None:
        """New media targets the eligible disk with the most free space.

        Design: docs/reference/storage.md#move-rules-dispatch
        Design: docs/reference/pipeline-internals.md#disk-selection
        Contract: For a media item whose folder does not already exist
        on any storage disk, dispatch resolves the target via
        ``pick_disk_for`` which (a) filters disks accepting the
        category and meeting ``threshold = max(min_free_gb,
        item_size_gb * 1.5)``, and (b) returns the eligible disk with
        the highest free space. Disks below threshold (including
        unmounted disks reported as 0.0) are excluded.
        """
        disk_small = DiskConfig(
            id="disk_small",
            path=tmp_path / "disk_small",
            categories=[CID.MOVIES],
        )
        disk_full = DiskConfig(
            id="disk_full",
            path=tmp_path / "disk_full",
            categories=[CID.MOVIES],
        )
        disk_large = DiskConfig(
            id="disk_large",
            path=tmp_path / "disk_large",
            categories=[CID.MOVIES],
        )
        disk_offline = DiskConfig(
            id="disk_offline",
            path=tmp_path / "disk_offline",
            categories=[CID.MOVIES],
        )
        config = _make_config(
            tmp_path,
            disks=[disk_small, disk_full, disk_large, disk_offline],
        )

        # disk_small has just-enough; disk_large has more; disk_full is
        # below threshold; disk_offline reports 0.0 (treated as unmounted).
        free_space_by_id = {
            "disk_small": 200.0,
            "disk_full": 50.0,
            "disk_large": 800.0,
            "disk_offline": 0.0,
        }
        # threshold = max(100, 4*1.5) = 100 → eligible: small + large.
        chosen = pick_disk_for(config, CID.MOVIES, free_space_by_id, 100.0, 4.0)

        assert chosen is not None
        assert chosen.id == "disk_large"

    def test_pick_disk_for_returns_none_when_no_disk_eligible(self, tmp_path: Path) -> None:
        """No eligible disk → ``None``; caller skips the dispatch.

        Design: docs/reference/storage.md#move-rules-dispatch
        Design: docs/reference/pipeline-internals.md#disk-selection
        Contract: When no disk has enough free space (or none accept
        the category), ``pick_disk_for`` returns ``None`` and the
        dispatch step records a ``skipped`` outcome rather than picking
        an under-threshold disk.
        """
        disk = DiskConfig(
            id="disk_a",
            path=tmp_path / "disk_a",
            categories=[CID.MOVIES],
        )
        config = _make_config(tmp_path, disks=[disk])

        # 30 GB free, 100 GB threshold, 4 GB item → no eligible disk.
        chosen = pick_disk_for(config, CID.MOVIES, {"disk_a": 30.0}, 100.0, 4.0)

        assert chosen is None
