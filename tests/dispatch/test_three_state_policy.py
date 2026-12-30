"""Tests for the three-state seedtime-aware dispatch policy (DESIGN §7.3).

Covers the per-site deletion policy + write-before-move obligation recording
applied at the dispatch deletion sites (``_movie.dispatch_movie`` replace branch,
``_tv.dispatch_tvshow`` merge branch):

- VETO state: an unmet seed obligation on the OLD on-disk content is asked what the filing would
  break (``filing_break``). The torrent seeds its own copy elsewhere: the replace/merge proceeds, the
  library is a copy. It seeds from the files the filing destroys, or where it seeds from cannot be read:
  the filing waits, with its reason, and nothing is destroyed nor stamped.
- ALLOW state: the replace/merge proceeds.
- Write-before-move: ``record_dispatch`` is invoked with the staging source +
  dispatched dest BEFORE the filesystem move (DESIGN §7.2).
- dry-run: no acquire-db side effects (no ``record_dispatch``).
- New-media branch: ``record_dispatch`` is still called (the new media may seed)
  but no permit consult (no pre-existing library content).
"""

import logging
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import SeedObligationBreached
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf import ids as CID
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.delete_permit import ALLOW, FilingBreak, PermitDecision, veto
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch import _item, _movie, _tv
from personalscraper.dispatch.disk_scanner import DiskStatus
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests._provider_ids import same_identity, seed_entry
from tests.fixtures.acquire_rows import file_journey


@pytest.fixture(autouse=True)
def _rsync_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``shutil.which`` report rsync as available so Dispatcher init passes."""
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/rsync" if name == "rsync" else None)


class _StubPermit:
    """Permit stub returning a fixed decision; records consulted paths."""

    def __init__(self, decision: PermitDecision) -> None:
        """Store the decision to return and init the consulted-path log.

        Args:
            decision: The ``PermitDecision`` (``ALLOW`` or a veto) returned for
                every ``may_delete`` call.
        """
        self._decision = decision
        self.consulted: list[Path] = []

    def may_delete(self, path: Path) -> PermitDecision:
        """Return the fixed decision and record the consulted path.

        Args:
            path: The path about to be deleted.

        Returns:
            The fixed ``PermitDecision`` supplied at construction time.
        """
        self.consulted.append(path)
        return self._decision


def _disk_status(disk_id: str, root: Path, category: str, free_gb: float) -> DiskStatus:
    """Build a mounted ``DiskStatus`` with the given free space.

    Args:
        disk_id: Disk identifier.
        root: Disk root path.
        category: Single category the disk accepts.
        free_gb: Reported free space in GB.

    Returns:
        A mounted ``DiskStatus`` instance.
    """
    return DiskStatus(
        config=DiskConfig(id=disk_id, path=root, categories=[category]),
        free_space_gb=free_gb,
        is_mounted=True,
    )


def _make_dispatcher(
    test_config: object,
    tmp_path: Path,
    *,
    permit: object,
    recorder: object,
    dry_run: bool = False,
) -> Dispatcher:
    """Construct a Dispatcher wired with the given permit/recorder stubs.

    Args:
        test_config: The synthetic ``Config`` fixture.
        tmp_path: Pytest temp dir for the media-index DB.
        permit: Injected ``DeletePermit`` stub.
        recorder: Injected ``SeedObligationRecorder`` stub.
        dry_run: Whether the dispatcher runs in dry-run mode.

    Returns:
        A ready-to-use ``Dispatcher``.
    """
    idx = MediaIndex(tmp_path / "index.db", event_bus=EventBus())
    return Dispatcher(
        test_config,  # type: ignore[arg-type]
        MagicMock(),
        idx,
        dry_run=dry_run,
        event_bus=EventBus(),
        permit=permit,  # type: ignore[arg-type]
        recorder=recorder,  # type: ignore[arg-type]
    )


def _seed_existing_movie(dispatcher: Dispatcher, tmp_path: Path) -> tuple[Path, Path]:
    """Create a staging movie + an existing on-disk copy primed in the index.

    Args:
        dispatcher: Dispatcher whose index is primed.
        tmp_path: Pytest temp dir.

    Returns:
        A ``(staging_dir, existing_dest_dir)`` tuple.
    """
    folder = "Shrinking (2023)"
    staging_dir = tmp_path / "staging" / folder
    staging_dir.mkdir(parents=True)
    (staging_dir / "Shrinking.mkv").write_bytes(b"\x00" * 2048)

    existing_dir = tmp_path / "drive_a" / "cat_movies" / folder
    existing_dir.mkdir(parents=True)
    (existing_dir / "old.mkv").write_bytes(b"\x00" * 16)
    same_identity("movie", staging_dir, existing_dir)

    seed_entry(
        dispatcher.index,
        IndexEntry(
            name=folder,
            disk="drive_a",
            category=CID.MOVIES,
            path=str(existing_dir),
            media_type="movie",
        ),
    )
    return staging_dir, existing_dir


def _seed_existing_show(dispatcher: Dispatcher, tmp_path: Path) -> tuple[Path, Path]:
    """Create a staging show + an existing on-disk copy primed in the index.

    Args:
        dispatcher: Dispatcher whose index is primed.
        tmp_path: Pytest temp dir.

    Returns:
        A ``(staging_dir, existing_dest_dir)`` tuple.
    """
    folder = "Fallout (2024)"
    staging_dir = tmp_path / "staging" / folder
    (staging_dir / "Season 01").mkdir(parents=True)
    (staging_dir / "Season 01" / "Fallout S01E01.mkv").write_bytes(b"\x00" * 2048)

    existing_dir = tmp_path / "drive_a" / "cat_tv_shows" / folder
    (existing_dir / "Season 01").mkdir(parents=True)
    (existing_dir / "Season 01" / "Fallout S01E01.mkv").write_bytes(b"\x00" * 16)
    same_identity("show", staging_dir, existing_dir)

    seed_entry(
        dispatcher.index,
        IndexEntry(
            name=folder,
            disk="drive_a",
            category=CID.TV_SHOWS,
            path=str(existing_dir),
            media_type="tvshow",
        ),
    )
    return staging_dir, existing_dir


# ---------------------------------------------------------------------------
# Movie replace branch — three states
# ---------------------------------------------------------------------------


class TestMovieThreeState:
    """Three-state policy on the movie replace branch."""

    def test_a_veto_over_a_torrent_seeding_from_the_folder_waits_and_destroys_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The owed torrent seeds from the very files a replace destroys: the replace waits, with its reason."""
        permit = _StubPermit(veto("seedtime not met"))
        recorder = MagicMock()
        recorder.filing_break.return_value = FilingBreak.OWED
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, existing_dir = _seed_existing_movie(d, tmp_path)
        replace_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_movie, "replace", replace_mock)
        monkeypatch.setattr(_item, "get_disk_status", lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0))

        result = d.dispatch_movie(staging_dir, CID.MOVIES)

        assert result.action == "skipped"
        assert result.step_reason == StepReason(StepReasonCode.DISPATCH_SEED_OWED, {"name": staging_dir.name})
        recorder.filing_break.assert_called_once_with(existing_dir, (existing_dir,))
        # Nothing destroyed, nothing stamped, nothing recorded for a filing that did not happen.
        replace_mock.assert_not_called()
        recorder.record_dispatch.assert_not_called()
        assert staging_dir.is_dir() and existing_dir.is_dir()

    def test_a_veto_over_a_torrent_seeding_its_own_copy_replaces_and_stamps_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """VETO on the old content, the torrent seeding elsewhere: the replace proceeds, no breach, no alarm."""
        permit = _StubPermit(veto("seedtime not met"))
        recorder = MagicMock()
        recorder.filing_break.return_value = FilingBreak.NONE
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, existing_dir = _seed_existing_movie(d, tmp_path)

        replace_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_movie, "replace", replace_mock)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        with caplog.at_level("WARNING"):
            result = d.dispatch_movie(staging_dir, CID.MOVIES)

        # The library is a copy: the replace happens, NOT skipped.
        assert result.action == "replaced"
        replace_mock.assert_called_once()
        # The torrent keeps seeding its own files: nothing is broken, so nothing is stamped nor alarmed.
        recorder.filing_break.assert_called_once_with(existing_dir, (existing_dir,))
        assert "acquire.hnr_risk" not in caplog.text

    def test_allow_replaces_without_breach(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """ALLOW: replace proceeds, no breach, no hnr_risk log."""
        permit = _StubPermit(ALLOW)
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, _existing_dir = _seed_existing_movie(d, tmp_path)

        monkeypatch.setattr(_movie, "replace", MagicMock(return_value=True))
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        with caplog.at_level("WARNING"):
            result = d.dispatch_movie(staging_dir, CID.MOVIES)

        assert result.action == "replaced"
        assert "acquire.hnr_risk" not in caplog.text

    def test_dispatch_movie_emits_film_acquired_returned_by_recorder(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """D2-A+ — events returned by record_dispatch are emitted on the feed on success.

        Red-on-old: record_dispatch returned None and the dispatch layer emitted
        nothing, so the « Film acquis » feed toast never fired for a film retired
        at dispatch. The recorder now returns a FilmAcquired; the move-success
        path emits it on the dispatcher's bus.
        """
        from personalscraper.acquire.events import FilmAcquired
        from personalscraper.core.identity import MediaRef

        evt = FilmAcquired(media_ref=MediaRef(tmdb_id=42), title="Ferrari", followed_id=7)
        permit = _StubPermit(ALLOW)
        recorder = MagicMock()
        recorder.record_dispatch.return_value = [evt]
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, _existing_dir = _seed_existing_movie(d, tmp_path)

        captured: list[FilmAcquired] = []
        d._event_bus.subscribe(FilmAcquired, captured.append)

        monkeypatch.setattr(_movie, "replace", MagicMock(return_value=True))
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        result = d.dispatch_movie(staging_dir, CID.MOVIES)

        assert result.action == "replaced"
        assert captured == [evt]  # the retired-film toast reached the feed

    def test_dispatch_movie_does_not_emit_on_move_failure(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed move must NOT announce « Film acquis » (nothing landed)."""
        from personalscraper.acquire.events import FilmAcquired
        from personalscraper.core.identity import MediaRef

        evt = FilmAcquired(media_ref=MediaRef(tmdb_id=42), title="Ferrari", followed_id=7)
        permit = _StubPermit(ALLOW)
        recorder = MagicMock()
        recorder.record_dispatch.return_value = [evt]
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, _existing_dir = _seed_existing_movie(d, tmp_path)

        captured: list[FilmAcquired] = []
        d._event_bus.subscribe(FilmAcquired, captured.append)

        monkeypatch.setattr(_movie, "replace", MagicMock(return_value=False))  # move fails
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        result = d.dispatch_movie(staging_dir, CID.MOVIES)

        assert result.action == "error"
        assert captured == []  # no toast when the film did not actually land

    def test_record_dispatch_called_before_move(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """record_dispatch fires with the right kwargs BEFORE the FS move."""
        permit = _StubPermit(ALLOW)
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, existing_dir = _seed_existing_movie(d, tmp_path)

        order: list[str] = []
        recorder.record_dispatch.side_effect = lambda **_kw: order.append("record") or []

        def _replace_spy(*_a: object, **_kw: object) -> bool:
            order.append("move")
            return True

        monkeypatch.setattr(_movie, "replace", _replace_spy)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        d.dispatch_movie(staging_dir, CID.MOVIES)

        recorder.record_dispatch.assert_called_once_with(
            staging_source=staging_dir,
            dispatched_dest=existing_dir,
        )
        # Write-before-move invariant: obligation recorded before the move.
        assert order == ["record", "move"]

    def test_dry_run_no_side_effects(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """dry-run: no record_dispatch side effect."""
        permit = _StubPermit(veto("seedtime not met"))
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder, dry_run=True)
        staging_dir, _existing_dir = _seed_existing_movie(d, tmp_path)

        replace_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_movie, "replace", replace_mock)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        result = d.dispatch_movie(staging_dir, CID.MOVIES)

        assert result.action == "replaced"  # dry-run still reports the action
        replace_mock.assert_not_called()
        recorder.record_dispatch.assert_not_called()

    @pytest.mark.usefixtures("config_disks_present")
    def test_new_media_records_but_no_consult(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """New-media branch: record_dispatch fires, but no permit consult / breach."""
        permit = _StubPermit(veto("would veto if consulted"))
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)

        folder = "Brand New Movie (2025)"
        staging_dir = tmp_path / "staging" / folder
        staging_dir.mkdir(parents=True)
        (staging_dir / "movie.mkv").write_bytes(b"\x00" * 2048)

        monkeypatch.setattr(d, "_move_new", MagicMock(return_value=True))
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        result = d.dispatch_movie(staging_dir, CID.MOVIES)

        assert result.action == "moved"
        recorder.record_dispatch.assert_called_once()
        # No old library content on the new-media branch — never consult/breach.
        assert permit.consulted == []


# ---------------------------------------------------------------------------
# TV merge branch — three states
# ---------------------------------------------------------------------------


class TestTvThreeState:
    """Three-state policy on the TV merge branch."""

    def test_a_veto_over_a_torrent_seeding_from_the_episode_waits_and_destroys_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The owed torrent seeds from the episode a merge overwrites: the merge waits, with its reason."""
        permit = _StubPermit(veto("min_ratio not met"))
        recorder = MagicMock()
        recorder.filing_break.return_value = FilingBreak.OWED
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, existing_dir = _seed_existing_show(d, tmp_path)
        merge_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_tv, "merge", merge_mock)
        monkeypatch.setattr(_item, "get_disk_status", lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0))

        result = d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)

        assert result.action == "skipped"
        assert result.step_reason == StepReason(StepReasonCode.DISPATCH_SEED_OWED, {"name": staging_dir.name})
        recorder.filing_break.assert_called_once_with(
            existing_dir, (existing_dir / "Season 01" / "Fallout S01E01.mkv",)
        )
        merge_mock.assert_not_called()
        recorder.record_dispatch.assert_not_called()

    def test_a_veto_over_a_torrent_seeding_its_own_copy_merges_and_stamps_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """VETO on the old content, the torrent seeding elsewhere: the merge proceeds, no breach, no alarm."""
        permit = _StubPermit(veto("min_ratio not met"))
        recorder = MagicMock()
        recorder.filing_break.return_value = FilingBreak.NONE
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, existing_dir = _seed_existing_show(d, tmp_path)

        merge_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_tv, "merge", merge_mock)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0),
        )

        with caplog.at_level("WARNING"):
            result = d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)

        assert result.action == "merged"
        merge_mock.assert_called_once()
        # The merge destroys the one episode it overwrites, not the show folder (row 1013); the torrent seeds
        # its own copy, so nothing is broken: no stamp, no alarm.
        recorder.filing_break.assert_called_once_with(
            existing_dir, (existing_dir / "Season 01" / "Fallout S01E01.mkv",)
        )
        assert "acquire.hnr_risk" not in caplog.text

    def test_allow_merges_without_breach(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """ALLOW: merge proceeds, no breach, no hnr_risk log."""
        permit = _StubPermit(ALLOW)
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, _existing_dir = _seed_existing_show(d, tmp_path)

        monkeypatch.setattr(_tv, "merge", MagicMock(return_value=True))
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0),
        )

        with caplog.at_level("WARNING"):
            result = d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)

        assert result.action == "merged"
        assert "acquire.hnr_risk" not in caplog.text

    def test_record_dispatch_called_before_move(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """record_dispatch fires with the right kwargs BEFORE the FS merge."""
        permit = _StubPermit(ALLOW)
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder)
        staging_dir, existing_dir = _seed_existing_show(d, tmp_path)

        order: list[str] = []
        recorder.record_dispatch.side_effect = lambda **_kw: order.append("record") or []

        def _merge_spy(*_a: object, **_kw: object) -> bool:
            order.append("move")
            return True

        monkeypatch.setattr(_tv, "merge", _merge_spy)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0),
        )

        d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)

        recorder.record_dispatch.assert_called_once_with(
            staging_source=staging_dir,
            dispatched_dest=existing_dir,
        )
        assert order == ["record", "move"]

    def test_dry_run_no_side_effects(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """dry-run: no record_dispatch side effect."""
        permit = _StubPermit(veto("min_ratio not met"))
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=permit, recorder=recorder, dry_run=True)
        staging_dir, _existing_dir = _seed_existing_show(d, tmp_path)

        merge_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_tv, "merge", merge_mock)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0),
        )

        result = d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)

        assert result.action == "merged"
        merge_mock.assert_not_called()
        recorder.record_dispatch.assert_not_called()


# ---------------------------------------------------------------------------
# Row 528 — a merge breaches only the obligations of what it supersedes
# ---------------------------------------------------------------------------


@pytest.fixture
def acquire_store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp ``acquire.db``, closed afterwards.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A :class:`ConcreteAcquireStore` (opens on first sub-store access).
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


class _ListingClient:
    """A torrent client that answers its by-hash listing from a fixed list."""

    def __init__(self, items: list[TorrentItem]) -> None:
        """Hold the torrents the client lists.

        Args:
            items: The torrents it holds.
        """
        self.items = items

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held torrents among *hashes*.

        Args:
            hashes: The info hashes asked.

        Returns:
            The torrents held among them.
        """
        return [item for item in self.items if item.hash.lower() in {h.lower() for h in hashes}]


class _UnansweringClient:
    """A torrent client that cannot be read: every listing raises."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Refuse to answer.

        Args:
            hashes: The info hashes asked.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("the client does not answer")


def _seeding(info_hash: str, content_path: Path | None) -> TorrentItem:
    """A completed torrent seeding from *content_path*.

    Args:
        info_hash: Its hash.
        content_path: Where its files lie; ``None`` for a torrent the client lists with no content path.

    Returns:
        The torrent as the client lists it.
    """
    return TorrentItem(
        hash=info_hash,
        name=content_path.name if content_path is not None else info_hash,
        size_bytes=16,
        progress=1.0,
        state="uploading",
        content_path=content_path,
    )


#: The rules of the tracker the rows here are owed to, written: a row of it is owed, not unknown.
_WRITTEN = {"c411": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=999_999, min_ratio=1.0)}


class TestTvMergeBreachScope:
    """A TV merge replaces only the episodes it brings: only theirs can be breached.

    Obligations of a show are recorded on the SHOW folder (``record_dispatch`` is handed the
    folder), so the whole folder is what an unscoped consult matched: merging a new season
    breached the previous season's still-seeding obligation (dev audit D1). Wired on the real
    permit and a real store, so the breach and its push are the ones the app makes.
    """

    def _merge(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        store: ConcreteAcquireStore,
        staged: dict[str, str],
        *,
        beside: tuple[SeedObligation, ...] = (),
        economy: dict[str, TrackerEconomyConfig] | None = None,
        contents: dict[str, str | None] | None = None,
        client: object | None = None,
        pathless: tuple[SeedObligation, ...] = (),
        filed: tuple[str, ...] = (),
    ) -> tuple[str, list[SeedObligationBreached]]:
        """Merge a staged show into ``Fallout (2024)`` (S01E01 on disk, S01 under an unmet obligation).

        Args:
            test_config: The synthetic ``Config`` fixture.
            tmp_path: Pytest temp dir.
            monkeypatch: Pytest monkeypatch.
            store: The real acquire store holding S01's obligation.
            staged: The staged show's files, ``relative path -> content``.
            beside: Further obligations recorded on the same show folder (their ``dispatched_path`` is
                replaced by it).
            economy: The trackers' economies the permit reads; ``None`` reads none.
            contents: Each torrent the client lists, by hash, with its content path relative to the show
                folder (``None`` for a torrent listed with no content path); ``None`` lists S01's torrent
                seeding ``Season 01`` from the library.
            client: The torrent client the authority reads, in place of the one *contents* builds.
            pathless: Further obligations recorded with no ``dispatched_path``.
            filed: The hashes the provenance files in the show folder.

        Returns:
            The dispatch result's action and the breaches announced on the bus.
        """
        folder = "Fallout (2024)"
        existing_dir = tmp_path / "drive_a" / "cat_tv_shows" / folder
        (existing_dir / "Season 01").mkdir(parents=True)
        (existing_dir / "Season 01" / "Fallout S01E01.mkv").write_bytes(b"\x00" * 16)
        store.seed.add(
            SeedObligation(
                info_hash="s01hash",
                source_tracker="c411",
                min_seed_time_s=999_999,
                min_ratio=1.0,
                added_at=int(time.time()),
                dispatched_path=str(existing_dir),
            )
        )
        for obligation in beside:
            store.seed.add(replace(obligation, dispatched_path=str(existing_dir)))
        for obligation in pathless:
            store.seed.add(replace(obligation, dispatched_path=None))
        for info_hash in filed:
            store.provenance.upsert_grab(
                info_hash, followed_id=None, media_ref=MediaRef(tvdb_id=1), kind="season", grabbed_at=1
            )
            file_journey(store, info_hash, dispatch_path=str(existing_dir), dispatched_at=2)
        staging_dir = tmp_path / "staging" / folder
        for rel, content in staged.items():
            (staging_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (staging_dir / rel).write_text(content)
        same_identity("show", staging_dir, existing_dir)

        bus = EventBus()
        breaches: list[SeedObligationBreached] = []
        bus.subscribe(SeedObligationBreached, breaches.append)
        listed = {"s01hash": "Season 01"} if contents is None else contents
        listing = _ListingClient(
            [
                _seeding(info_hash, existing_dir / relative if relative is not None else None)
                for info_hash, relative in listed.items()
            ]
        )
        authority = build_delete_authority(
            store=store,
            torrent_client=listing if client is None else client,  # type: ignore[arg-type]
            economy=economy,
            event_bus=bus,
        )
        d = _make_dispatcher(test_config, tmp_path, permit=authority, recorder=authority)
        seed_entry(
            d.index,
            IndexEntry(name=folder, disk="drive_a", category=CID.TV_SHOWS, path=str(existing_dir), media_type="tvshow"),
        )
        monkeypatch.setattr(_tv, "merge", MagicMock(return_value=True))
        monkeypatch.setattr(_item, "get_disk_status", lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0))

        result = d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)
        self.reason = result.step_reason.code.value if result.step_reason is not None else None
        return result.action, breaches

    def _dispatch_again(
        self,
        test_config: object,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        economy: dict[str, TrackerEconomyConfig],
    ) -> str:
        """File the staged show :meth:`_merge` left in staging a second time, over the same folder.

        Args:
            test_config: The synthetic ``Config`` fixture.
            tmp_path: Pytest temp dir.
            store: The real acquire store.
            economy: The trackers' economies the permit reads.

        Returns:
            The second dispatch result's action.
        """
        folder = "Fallout (2024)"
        existing_dir = tmp_path / "drive_a" / "cat_tv_shows" / folder
        client = _ListingClient([_seeding("s01hash", existing_dir / "Season 01")])
        authority = build_delete_authority(store=store, torrent_client=client, economy=economy, event_bus=EventBus())
        d = _make_dispatcher(test_config, tmp_path, permit=authority, recorder=authority)
        return d.dispatch_tvshow(tmp_path / "staging" / folder, CID.TV_SHOWS).action

    def test_a_new_season_breaches_no_obligation_of_the_seasons_in_place(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """Merging S02 supersedes nothing: S01's unmet obligation stays unbreached, nothing is pushed."""
        action, breaches = self._merge(
            test_config, tmp_path, monkeypatch, acquire_store, {"Season 02/Fallout S02E01.mkv": "new"}
        )

        assert action == "merged"
        assert breaches == []
        assert [row.breached_at for row in acquire_store.seed.list_unreleased()] == [None]

    def test_a_merge_that_only_rewrites_sidecars_breaches_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """A season added together with a refreshed ``tvshow.nfo``: metadata is not seeded payload."""
        (tmp_path / "drive_a" / "cat_tv_shows" / "Fallout (2024)").mkdir(parents=True)
        (tmp_path / "drive_a" / "cat_tv_shows" / "Fallout (2024)" / "tvshow.nfo").write_text("old")

        action, breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 02/Fallout S02E01.mkv": "new", "tvshow.nfo": "refreshed"},
        )

        assert action == "merged"
        assert breaches == []
        assert [row.breached_at for row in acquire_store.seed.list_unreleased()] == [None]

    def test_replacing_an_episode_its_owed_torrent_seeds_from_waits_and_breaches_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """The staged S01E01 would overwrite the file S01's torrent seeds: the merge waits, nothing is stamped."""
        action, breaches = self._merge(
            test_config, tmp_path, monkeypatch, acquire_store, {"Season 01/Fallout S01E01.mkv": "new"}
        )

        assert action == "skipped"
        assert breaches == []
        assert [row.breached_at for row in acquire_store.seed.list_unreleased()] == [None]
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]

    def test_replacing_an_episode_whose_owed_torrent_seeds_its_own_copy_merges_and_breaches_nothing(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """S01's torrent seeds from the download folder: the library is a copy, replaced with no breach."""
        action, breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 01/Fallout S01E01.mkv": "new"},
            contents={"s01hash": str(tmp_path / "downloads" / "Fallout.S01")},
        )

        assert action == "merged"
        assert breaches == []
        assert [row.breached_at for row in acquire_store.seed.list_unreleased()] == [None]

    def test_the_merge_goes_through_by_itself_once_the_obligation_is_met(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """Nothing is to be done by hand: the next filing of the same medium, the seeding done, merges."""
        staged = {"Season 01/Fallout S01E01.mkv": "new"}
        economy = {"c411": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=999_999, min_ratio=1.0)}
        first, _ = self._merge(test_config, tmp_path, monkeypatch, acquire_store, staged, economy=economy)
        [row] = acquire_store.seed.list_unreleased()
        assert row.id is not None and acquire_store.seed.mark_satisfied(row.id, int(time.time()), "seedTime")

        again = self._dispatch_again(test_config, tmp_path, acquire_store, economy)

        assert (first, again) == ("skipped", "merged")

    def test_the_merge_removes_what_the_seeding_was_asked_about(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """A length read at the second try only: one reading for the whole filing, and E01 stays."""
        read: list[str] = []

        def ask(video: Path, *_question: str) -> str | None:
            """Fail the first read, then say the double is long enough."""
            read.append(video.name)
            return None if len(read) == 1 else str(60 * (50 if "E02" in video.name else 25))

        monkeypatch.setattr("personalscraper.core.video_length._ask", ask)
        action, _ = self._merge(
            test_config, tmp_path, monkeypatch, acquire_store, {"Season 01/Fallout S01E01-E02.mkv": "new"}
        )

        assert action == "merged"
        decided = _tv.merge.call_args.kwargs["singles"]  # type: ignore[attr-defined]
        assert [one.name for one in decided.apart] == ["Fallout S01E01.mkv"]
        assert not decided.held
        assert read == ["Fallout S01E01.mkv"]

    def test_a_filed_show_numbers_its_bonus_beside_another_of_that_name(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """The merge writes over the same path: the bonus staged takes its number before."""
        held = tmp_path / "drive_a" / "cat_tv_shows" / "Fallout (2024)" / "Bonus"
        held.mkdir(parents=True)
        (held / "Making.of.mkv").write_text("season 1")
        staged = {"Season 02/Fallout S02E01.mkv": "new", "Bonus/Making.of.mkv": "season 2"}
        action, _ = self._merge(test_config, tmp_path, monkeypatch, acquire_store, staged)

        assert action == "merged"
        bonuses = tmp_path / "staging" / "Fallout (2024)" / "Bonus"
        assert [one.name for one in bonuses.iterdir()] == ["Making.of (2).mkv"]

    def test_an_episode_renamed_by_a_rescrape_waits_as_a_supersede_does(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """Same ``(season, episode)`` under another filename would be purged by the merge: that is a supersede."""
        action, breaches = self._merge(
            test_config, tmp_path, monkeypatch, acquire_store, {"Season 01/Fallout S01E01 - Title.mkv": "new"}
        )

        assert action == "skipped"
        assert breaches == []

    def test_a_veto_waits_on_the_owed_row_and_stamps_neither_it_nor_the_met_one_beside_it(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """Row 1013: S01 owed and an earlier season met, one folder: the merge waits on S01, nothing is stamped."""
        met = SeedObligation(
            info_hash="metHash",
            source_tracker="c411",
            min_seed_time_s=60,
            min_ratio=1.0,
            added_at=int(time.time()) - 3600,
            dispatched_path=None,
        )

        action, breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 01/Fallout S01E01.mkv": "new"},
            beside=(met,),
            economy={"c411": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=0, min_ratio=1.0)},
            contents={"s01hash": "Season 01", "metHash": "Season 01"},
        )

        assert action == "skipped"
        assert breaches == []
        stamped = {row.info_hash: row.breached_at is not None for row in acquire_store.seed.list_unreleased()}
        assert stamped == {"s01hash": False, "metHash": False}

    def test_an_owed_season_the_merge_does_not_touch_is_never_breached_nor_waited_on(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """Season 1 seeds its own copy, season 2 seeds a season the merge leaves alone: merged, no row stamped."""
        season_two = SeedObligation(
            info_hash="s02hash",
            source_tracker="c411",
            min_seed_time_s=999_999,
            min_ratio=1.0,
            added_at=int(time.time()),
            dispatched_path=None,
        )

        action, breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 01/Fallout S01E01.mkv": "new"},
            beside=(season_two,),
            contents={"s01hash": str(tmp_path / "downloads" / "Fallout.S01"), "s02hash": "Season 02"},
        )

        assert action == "merged"
        assert breaches == []
        stamped = {row.info_hash: row.breached_at is not None for row in acquire_store.seed.list_unreleased()}
        assert stamped == {"s01hash": False, "s02hash": False}

    def test_an_owed_season_whose_torrent_the_client_lists_nowhere_keeps_the_merge_waiting(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Season 2's torrent is absent from one listing: where it seeds from is unknown, and unknown is never free."""
        season_two = SeedObligation(
            info_hash="s02hash",
            source_tracker="c411",
            min_seed_time_s=999_999,
            min_ratio=1.0,
            added_at=int(time.time()),
            dispatched_path=None,
        )

        with caplog.at_level(logging.WARNING):
            action, breaches = self._merge(
                test_config,
                tmp_path,
                monkeypatch,
                acquire_store,
                {"Season 01/Fallout S01E01.mkv": "new"},
                beside=(season_two,),
                economy=_WRITTEN,
                contents={"s01hash": str(tmp_path / "downloads" / "Fallout.S01")},
            )

        assert (action, self.reason) == ("skipped", "step.dispatch.seed_client_unread")
        assert breaches == []
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]
        assert "acquire.filing_break.torrent_unlisted" in caplog.text
        assert "s02hash" in caplog.text
        assert "dispatch.seed_unknown_waits" in caplog.text

    def test_a_veto_while_the_client_cannot_be_read_keeps_the_merge_waiting(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The client raises: nothing says the owed torrent seeds elsewhere, so the seeded files are not destroyed."""
        with caplog.at_level(logging.WARNING):
            action, breaches = self._merge(
                test_config,
                tmp_path,
                monkeypatch,
                acquire_store,
                {"Season 01/Fallout S01E01.mkv": "new"},
                economy=_WRITTEN,
                client=_UnansweringClient(),
            )

        assert (action, self.reason) == ("skipped", "step.dispatch.seed_client_unread")
        assert breaches == []
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]
        assert "dispatch.seed_unknown_waits" in caplog.text

    def test_a_veto_over_a_torrent_listed_with_no_content_path_keeps_the_merge_waiting(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """The client lists the owed torrent and does not say where its files lie: unknown, the merge waits."""
        action, _breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 01/Fallout S01E01.mkv": "new"},
            economy=_WRITTEN,
            contents={"s01hash": None},
        )

        assert (action, self.reason) == ("skipped", "step.dispatch.seed_client_unread")
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]

    def test_a_path_less_owed_row_the_provenance_files_here_keeps_the_merge_waiting(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """The veto counts a row with no path whose torrent is filed here: the wait judges that row too."""
        pack = SeedObligation(
            info_hash="packhash",
            source_tracker="c411",
            min_seed_time_s=999_999,
            min_ratio=1.0,
            added_at=int(time.time()),
        )

        action, _breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 01/Fallout S01E01.mkv": "new"},
            economy=_WRITTEN,
            pathless=(pack,),
            filed=("packhash",),
            contents={"s01hash": str(tmp_path / "downloads" / "Fallout.S01"), "packhash": "Season 01"},
        )

        assert (action, self.reason) == ("skipped", "step.dispatch.seed_owed")
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]

    def test_a_filed_torrent_with_no_row_seeding_the_replaced_files_keeps_the_merge_waiting(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """A torrent filed here whose seeding no row records seeds the very episode: unknown, the merge waits."""
        action, _breaches = self._merge(
            test_config,
            tmp_path,
            monkeypatch,
            acquire_store,
            {"Season 01/Fallout S01E01.mkv": "new"},
            economy=_WRITTEN,
            filed=("norowhash",),
            contents={"s01hash": str(tmp_path / "downloads" / "Fallout.S01"), "norowhash": "Season 01"},
        )

        assert (action, self.reason) == ("skipped", "step.dispatch.seed_obligations_unknown")
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]

    def test_a_wait_on_a_row_whose_rules_are_not_written_says_so(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        acquire_store: ConcreteAcquireStore,
    ) -> None:
        """No economy written for the tracker: the wait never ends by itself, and its reason does not say it will."""
        action, _breaches = self._merge(
            test_config, tmp_path, monkeypatch, acquire_store, {"Season 01/Fallout S01E01.mkv": "new"}, economy={}
        )

        assert (action, self.reason) == ("skipped", "step.dispatch.seed_rules_unwritten")
        _tv.merge.assert_not_called()  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# F2 — fail-open permit consult at the dispatch deletion sites
# ---------------------------------------------------------------------------


class _RaisingPermit:
    """A permit whose may_delete always raises (F2 fail-open consult)."""

    def may_delete(self, path: Path) -> PermitDecision:
        """Raise unconditionally to simulate a broken store consult.

        Args:
            path: Ignored.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("permit boom")


class TestDispatchPermitConsultFailOpen:
    """F2: a raising permit consult must NOT crash dispatch (DESIGN §7.3 / §9).

    The replace/merge proceeds (real media wins) and ``dispatch.permit_error`` is
    logged. Pre-fix the RuntimeError propagated out of the deletion site and
    crashed the dispatch.
    """

    def test_movie_replace_raising_permit_proceeds_no_crash(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Movie replace with a raising permit → replaced (ALLOW), logged, no breach."""
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=_RaisingPermit(), recorder=recorder)
        staging_dir, _existing_dir = _seed_existing_movie(d, tmp_path)

        replace_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_movie, "replace", replace_mock)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.MOVIES, 500.0),
        )

        with caplog.at_level("WARNING"):
            result = d.dispatch_movie(staging_dir, CID.MOVIES)

        # Real media wins — the replace proceeds, no crash.
        assert result.action == "replaced"
        replace_mock.assert_called_once()
        # Errored consult → NOT a breach.
        assert "dispatch.permit_error" in caplog.text

    def test_tv_merge_raising_permit_proceeds_no_crash(
        self,
        test_config: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """TV merge with a raising permit → merged (ALLOW), logged, no breach."""
        recorder = MagicMock()
        d = _make_dispatcher(test_config, tmp_path, permit=_RaisingPermit(), recorder=recorder)
        staging_dir, _existing_dir = _seed_existing_show(d, tmp_path)

        merge_mock = MagicMock(return_value=True)
        monkeypatch.setattr(_tv, "merge", merge_mock)
        monkeypatch.setattr(
            _item,
            "get_disk_status",
            lambda c: _disk_status(c.id, c.path, CID.TV_SHOWS, 500.0),
        )

        with caplog.at_level("WARNING"):
            result = d.dispatch_tvshow(staging_dir, CID.TV_SHOWS)

        assert result.action == "merged"
        merge_mock.assert_called_once()
        assert "dispatch.permit_error" in caplog.text
