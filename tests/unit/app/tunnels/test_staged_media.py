"""Unit tests for :class:`StagedMedia` — the staged medium's verbs (K4b P15, DESIGN § 2.12).

Over a ``tmp_path`` staging tree, a migrated ``app.db`` (the deletion journal, the decisions), a
``tmp_path`` ``app.db`` (the tunnels, the reclassifications), a fake candidate search, a fake torrent
client and an ingest tracker file of the test's own.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import personalscraper.app.tunnels.staging as staging_module
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.errors import AppConflict, AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, TunnelAction, TunnelJob
from personalscraper.app.tunnels.blocks import removal_unfinished
from personalscraper.app.tunnels.decisions import DecisionRecords
from personalscraper.app.tunnels.events import StagingChanged
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    IllegalMove,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.app.tunnels.service import TunnelNotFound, TunnelService
from personalscraper.app.tunnels.staged_contents import Confirmed, videos_in
from personalscraper.app.tunnels.staging import (
    Copies,
    Destination,
    InTunnel,
    JournalUnavailable,
    KindRequired,
    LibraryJournal,
    LibraryUnavailable,
    NotEnqueueable,
    NotInTunnel,
    NotReclassified,
    OutsideSandbox,
    PlaceTaken,
    StagedMedia,
    StagedMediumChanged,
    StagedMediumNotFound,
    StagingMoveFailed,
    UnknownDestination,
    WriterRunning,
)
from personalscraper.conf import sandbox_guard
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.staging import StagingDirConfig
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.destructive_journal import INTENT_PREFIX, OP_DELETE, list_recent
from personalscraper.ingest.ingest import STAGING_TMP_PREFIX
from personalscraper.lock import is_tunnel_lock_held, tunnel_locks_dir_for
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.sorter.sorter import Sorter

_OPEN = InstanceCeiling(forbidden=frozenset(), read_only=False)
_HASH = "b" * 40

_STAGING_DIRS = [
    StagingDirConfig(id=1, name="movies", file_type="movie"),
    StagingDirConfig(id=2, name="tvshows", file_type="tvshow"),
    StagingDirConfig(id=4, name="ebooks", file_type="ebook"),
    StagingDirConfig(id=5, name="audio", file_type="audio"),
    StagingDirConfig(id=97, name="temp", role="ingest"),
    StagingDirConfig(id=98, name="autres", file_type="other"),
]


def _operator(*, ceiling: InstanceCeiling = _OPEN) -> Actor:
    """An account holding ``pipeline.control``.

    Args:
        ceiling: The instance's ceiling.

    Returns:
        The actor.
    """
    return Actor(
        account_id=AccountId("account-operator"),
        name="operator",
        role_id=RoleId("operator"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS}),
        ceiling=ceiling,
    )


_OPERATOR = _operator()


class _Client:
    """A torrent client holding some hashes, or down."""

    def __init__(self, held: set[str], *, down: bool = False) -> None:
        """Hold what it answers.

        Args:
            held: The hashes it holds.
            down: Whether it does not answer.
        """
        self._held = held
        self._down = down

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Answer the torrents among *hashes* it holds.

        Args:
            hashes: The hashes asked.

        Returns:
            One torrent per hash held.

        Raises:
            TorrentUnreachableError: The client is down.
        """
        if self._down:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        return [SimpleNamespace(hash=one) for one in sorted(hashes & self._held)]


class _Search:
    """The provider search: fixed candidates, or a provider down."""

    def __init__(self, candidates: list[DecisionCandidate] | None) -> None:
        """Hold the answer.

        Args:
            candidates: What it finds; ``None`` = no provider answers.
        """
        self._candidates = candidates
        self.asked: list[tuple[str, str, int | None]] = []

    def __call__(self, media_kind: str, title: str, year: int | None) -> list[DecisionCandidate]:
        """Search.

        Args:
            media_kind: ``movie`` or ``tvshow``.
            title: The title.
            year: The year.

        Returns:
            The candidates.

        Raises:
            ProviderSearchError: No provider answers.
        """
        self.asked.append((media_kind, title, year))
        if self._candidates is None:
            raise ProviderSearchError("no provider")
        return list(self._candidates)


@pytest.fixture
def config(test_config: Config, tmp_path: Path) -> Config:
    """The test config, its staging and its library on ``tmp_path``.

    Args:
        test_config: The synthetic config.
        tmp_path: The test's temporary directory.

    Returns:
        The config, its staging dirs created.
    """
    staging = tmp_path / "staging"
    library = tmp_path / "library.db"
    ensure_app_schema(tmp_path / "data" / "app.db")
    ensure_app_schema(tmp_path / "data" / "app-staging.db")  # the file a test that turns preprod reads
    cfg = test_config.model_copy(
        update={
            "paths": test_config.paths.model_copy(update={"staging_dir": staging, "data_dir": tmp_path / "data"}),
            "indexer": test_config.indexer.model_copy(update={"db_path": library}),
            "staging_dirs": _STAGING_DIRS,
        }
    )
    for entry in _STAGING_DIRS:
        (staging / f"{entry.id:03d}-{entry.name.upper()}").mkdir(parents=True)
    return cfg


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def tracker(tmp_path: Path) -> Path:
    """The ingest tracker's file: the test hash was copied.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        Its path.
    """
    path = tmp_path / "data" / "ingested_torrents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({_HASH: {"name": "Dune.2021", "action": "copied", "date": "x"}}), encoding="utf-8")
    return path


#: The ``_media`` default: a client holding the test hash (``None`` is a client not configured).
_DEFAULT: object = object()


def _media(
    config: Config,
    store: AppStore,
    tracker: Path,
    *,
    client: _Client | None | object = _DEFAULT,
    search: _Search | None = None,
    journal: object | None = None,
    bus: EventBus | None = None,
) -> StagedMedia:
    """The verbs over the test's staging.

    Args:
        config: The config.
        store: The store.
        tracker: The ingest tracker's file.
        client: The torrent client; one holding the test hash by default, ``None`` for none configured.
        search: The provider search; one finding nothing by default.
        journal: The deletion journal; the library's by default.
        bus: Where the verbs publish; one nobody listens to by default.

    Returns:
        The service.
    """
    assert config.indexer.db_path is not None
    return StagedMedia(
        config=config,
        store=store,
        tunnels=TunnelService(store=store, event_bus=EventBus(), clock=lambda: 2000.0),
        journal=journal if journal is not None else LibraryJournal(config.app_db_path),
        search=search if search is not None else _Search([]),
        client=_Client({_HASH}) if client is _DEFAULT else client,  # type: ignore[arg-type]
        tracker_path=tracker,
        grabs=MagicMock(),
        bus=bus if bus is not None else EventBus(),
        askers=lambda _folder, _journeys: [],
        clock=lambda: 3000.0,
    )


def _folder(config: Config, category: str, name: str) -> tuple[Path, str]:
    """Create a staged medium's folder, one file in it.

    Args:
        config: The config.
        category: Its staging directory.
        name: Its folder name.

    Returns:
        The folder and its ``mediaId``.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"x")
    return folder, media_id_for(f"{category}/{name}")


def _whole(config: Config, media_id: str) -> Confirmed:
    """A removal of a whole staged folder, confirmed on every video it holds now.

    Args:
        config: The config.
        media_id: The medium.

    Returns:
        The confirmation; one of no video for a medium that is not there.
    """
    staging = config.paths.staging_dir
    found = [one for one in staging.glob("*/*") if media_id_for(one.relative_to(staging).as_posix()) == media_id]
    return Confirmed(videos_in(found[0]) if found else ())


def _tunnel_on(
    store: AppStore,
    folder: Path,
    *,
    state: TunnelState,
    info_hash: str | None = _HASH,
    wanted_id: int | None = None,
) -> Tunnel:
    """Store a tunnel carrying a folder.

    Args:
        store: The store.
        folder: Its staging folder.
        state: Blocked, running or queued.
        info_hash: Its torrent; ``None`` with no ``wanted_id`` for a folder dropped by hand.
        wanted_id: The acquisition it carries, if any.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"),
        created_at=1000,
        updated_at=1000,
        info_hash=info_hash,
        wanted_id=wanted_id,
        staging_path=str(folder),
    )
    if state is not TunnelState.QUEUED:
        tunnel.advance(Rung.SCRAPE, 1100)
    if state is TunnelState.BLOCKED:
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
    store.tunnels.save(tunnel)
    return tunnel


def _journal_rows(config: Config) -> list[dict[str, object]]:
    """The deletion journal's rows.

    Args:
        config: The config.

    Returns:
        Its rows, newest first.
    """
    return list_recent(config.app_db_path)


def _denied(*_args: object, **_kwargs: object) -> None:
    """A disk that refuses.

    Raises:
        OSError: Always.
    """
    raise OSError(errno.EACCES, "denied")


class _DownJournal:
    """A deletion journal that cannot be written."""

    def reachable(self) -> bool:
        """Say it is down.

        Returns:
            False.
        """
        return False

    def record(self, path: Path, detail: str) -> bool:
        """Never called.

        Args:
            path: The path.
            detail: The detail.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the journal is down: nothing may be destroyed")


class TestDiscard:
    """« Abandonner »: any staged medium goes to the quarantine, journaled."""

    def test_discard_moves_to_the_quarantine_and_journals(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The folder is under ``_quarantine/<mediaId>``, gone from its category; the journal names it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")

        discarded = _media(config, store, tracker).discard(_OPERATOR, media_id, _whole(config, media_id))

        quarantine = config.paths.staging_dir / "_quarantine" / media_id
        assert discarded.quarantine_path == quarantine
        assert discarded.journaled
        assert not folder.exists()
        assert (quarantine / "video.mkv").read_bytes() == b"x"
        rows = _journal_rows(config)
        # A line before the move, which says where it came from if the process stops there, and one after.
        assert [(row["op"], row["path"], row["actor"]) for row in rows] == [(OP_DELETE, str(folder), "web")] * 2
        assert [str(row["detail"]).startswith(INTENT_PREFIX) for row in rows] == [False, True]
        assert str(quarantine) in str(rows[0]["detail"])

    def test_a_second_discard_of_the_same_id_takes_a_suffix(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A medium back under the same name never overwrites the one quarantined before it."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        media = _media(config, store, tracker)
        media.discard(_OPERATOR, media_id, _whole(config, media_id))
        _folder(config, "001-MOVIES", "Dune (2021)")

        second = media.discard(_OPERATOR, media_id, _whole(config, media_id))

        assert second.quarantine_path.name == f"{media_id}_1"

    def test_discard_ends_the_blocked_tunnel_carrying_it(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Its tunnel is done, its queue left: the error is abandoned."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        _media(config, store, tracker).discard(_OPERATOR, media_id, _whole(config, media_id))

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    def test_discard_is_refused_while_its_tunnel_runs(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A worker is on it: nothing moves."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.RUNNING)

        with pytest.raises(IllegalMove):
            _media(config, store, tracker).discard(_OPERATOR, media_id, _whole(config, media_id))

        assert folder.is_dir()
        assert _journal_rows(config) == []

    def test_discard_is_refused_when_the_journal_is_down(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Refuse before destroying: the audit trail is the point."""
        folder, media_id = _folder(config, "098-AUTRES", "Some.Release")

        with pytest.raises(JournalUnavailable):
            _media(config, store, tracker, journal=_DownJournal()).discard(
                _OPERATOR, media_id, _whole(config, media_id)
            )

        assert folder.is_dir()

    def test_an_unknown_id_is_not_found(self, config: Config, store: AppStore, tracker: Path) -> None:
        """An id no staged folder has: nothing to discard."""
        with pytest.raises(StagedMediumNotFound):
            _media(config, store, tracker).discard(_OPERATOR, "0" * 16, _whole(config, "0" * 16))


class TestDelete:
    """The real deletion: journaled, refused on the read-only instance."""

    def test_delete_journals_and_removes(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The folder is gone from the disk; the journal names it."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        deleted = _media(config, store, tracker).delete(_OPERATOR, media_id, _whole(config, media_id))

        assert deleted.journaled
        assert not folder.exists()
        assert not (config.paths.staging_dir / "_quarantine").exists()
        rows = _journal_rows(config)
        assert [(row["op"], row["path"], row["actor"]) for row in rows] == [(OP_DELETE, str(folder), "web")]

    def test_delete_is_refused_on_the_read_only_instance(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The staging clone's role forbids every write: the folder stays, nothing is journaled."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        read_only = _operator(ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True))

        with pytest.raises(AppForbidden) as refused:
            _media(config, store, tracker).delete(read_only, media_id, _whole(config, media_id))

        assert refused.value.code is RefusalCode.INSTANCE_FORBIDDEN_WRITE
        assert folder.is_dir()
        assert _journal_rows(config) == []

    def test_delete_ends_the_tunnel_carrying_it(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A blocked tunnel on the deleted folder is done."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        _media(config, store, tracker).delete(_OPERATOR, media_id, _whole(config, media_id))

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    def test_delete_is_refused_when_the_journal_is_down(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Refuse before destroying."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        with pytest.raises(JournalUnavailable):
            _media(config, store, tracker, journal=_DownJournal()).delete(_OPERATOR, media_id, _whole(config, media_id))

        assert folder.is_dir()


class TestReclassify:
    """A medium filed by hand into a non-medium directory, and put back."""

    def test_destinations_are_the_non_medium_directories(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Ebooks, audio and the others: never the film, show nor ingest directories."""
        listed = _media(config, store, tracker).destinations(_OPERATOR)

        assert listed == (
            Destination(id=4, name="ebooks", file_type="ebook"),
            Destination(id=5, name="audio", file_type="audio"),
            Destination(id=98, name="autres", file_type="other"),
        )

    def test_reclassify_then_restore_round_trip(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Moved to the destination with a row saying where from; restored, it is back and the row gone."""
        folder, media_id = _folder(config, "001-MOVIES", "Some Audiobook")
        media = _media(config, store, tracker)

        moved = media.reclassify(_OPERATOR, media_id, "audio")

        target = config.paths.staging_dir / "005-AUDIO" / "Some Audiobook"
        assert moved.destination == "audio"
        assert moved.media_id == media_id_for("005-AUDIO/Some Audiobook")
        assert not folder.exists() and target.is_dir()
        row = store.tunnels.reclassification_to(str(target))
        assert row is not None
        assert (row.from_path, row.to_path, row.at, row.media_id) == (str(folder), str(target), 3000, moved.media_id)

        restored = media.restore(_OPERATOR, moved.media_id)

        assert restored.media_id == media_id
        assert folder.is_dir() and not target.exists()
        assert store.tunnels.reclassification_to(str(target)) is None

    def test_reclassify_to_an_unknown_destination_is_refused(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A name the destinations do not list — a medium's directory included — moves nothing."""
        folder, media_id = _folder(config, "098-AUTRES", "Some.Release")
        media = _media(config, store, tracker)

        for name in ("nowhere", "movies", "temp"):
            with pytest.raises(UnknownDestination):
                media.reclassify(_OPERATOR, media_id, name)

        assert folder.is_dir()

    def test_reclassify_onto_a_taken_name_is_refused(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A folder of that name already in the destination: nothing moves, no row."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        _folder(config, "004-EBOOKS", "Book")

        with pytest.raises(PlaceTaken):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        assert folder.is_dir()
        assert store.tunnels.reclassification_to(str(config.paths.staging_dir / "004-EBOOKS" / "Book")) is None

    def test_reclassify_is_refused_while_a_tunnel_runs_on_it(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A tunnel at work holds the folder by its path: it is not moved under it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.RUNNING)

        with pytest.raises(InTunnel):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "autres")

        assert folder.is_dir()

    @pytest.mark.parametrize("state", [TunnelState.QUEUED, TunnelState.BLOCKED])
    def test_restore_ends_the_tunnel_that_waits_on_the_new_place(
        self, config: Config, store: AppStore, tracker: Path, state: TunnelState
    ) -> None:
        """No worker is on it: the folder goes back, its tunnel ends, and the decision it asked is dismissed."""
        origin, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "autres")
        target = config.paths.staging_dir / "098-AUTRES" / "Book"
        _tunnel_on(store, target, state=state, info_hash=None)
        dismissed: list[Path] = []

        media.restore(_OPERATOR, moved.media_id, dismiss=lambda _actor, folder: bool(dismissed.append(folder)))

        assert origin.is_dir() and not target.exists()
        assert dismissed == [target]
        ended = store.tunnels.get(TunnelId("tunnel-1"))
        assert ended is not None and ended.state is TunnelState.DONE

    def test_restore_is_refused_while_a_tunnel_runs_on_the_new_place(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A tunnel at work holds the folder by its path: refused as reclassify is, nothing moved."""
        origin, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "autres")
        target = config.paths.staging_dir / "098-AUTRES" / "Book"
        _tunnel_on(store, target, state=TunnelState.RUNNING, info_hash=None)

        with pytest.raises(IllegalMove) as refused:
            media.restore(_OPERATOR, moved.media_id)

        assert isinstance(refused.value, InTunnel)
        assert target.is_dir() and not origin.exists()
        assert store.tunnels.reclassification_to(str(target)) is not None
        carrying = store.tunnels.get(TunnelId("tunnel-1"))
        assert carrying is not None and carrying.state is TunnelState.RUNNING

    def test_restore_goes_through_once_the_tunnel_on_the_new_place_closed(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A tunnel at its end carries nothing: the medium is put back."""
        origin, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "autres")
        target = config.paths.staging_dir / "098-AUTRES" / "Book"
        tunnel = _tunnel_on(store, target, state=TunnelState.BLOCKED, info_hash=None)
        tunnel.close(ClosureReason.FILES_ABSENT, None, 1300)
        store.tunnels.save(tunnel)

        media.restore(_OPERATOR, moved.media_id)

        assert origin.is_dir() and not target.exists()

    def test_a_reclassified_medium_discarded_leaves_no_record(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Gone from its folder, it has nothing to be put back from: a later folder of that name is not it."""
        _, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "ebooks")

        media.discard(_OPERATOR, moved.media_id, _whole(config, moved.media_id))

        assert store.tunnels.reclassification_to(str(config.paths.staging_dir / "004-EBOOKS" / "Book")) is None

    def test_restore_of_a_medium_never_reclassified_is_refused(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """No row says where it came from."""
        _, media_id = _folder(config, "098-AUTRES", "Some.Release")

        with pytest.raises(NotReclassified):
            _media(config, store, tracker).restore(_OPERATOR, media_id)

    def test_restore_onto_a_taken_origin_is_refused(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A new folder in its old place: nothing moves, the row stays."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "ebooks")
        _folder(config, "001-MOVIES", "Book")

        with pytest.raises(PlaceTaken):
            media.restore(_OPERATOR, moved.media_id)

        target = config.paths.staging_dir / "004-EBOOKS" / "Book"
        assert target.is_dir() and folder.is_dir()
        assert store.tunnels.reclassification_to(str(target)) is not None


class TestCopies:
    """Whether the client still holds the medium's files."""

    def test_copied_while_the_client_holds_it_keeps_files(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Ingest copied it and the torrent is still in the client."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.KEEPS_FILES

    def test_moved_is_the_only_copy(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Ingest moved it: the staging holds the only copy, the torrent in the client or not."""
        tracker.write_text(json.dumps({_HASH: {"name": "Dune.2021", "action": "moved", "date": "x"}}), encoding="utf-8")
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.ONLY_COPY

    def test_the_client_down_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The client does not answer: nobody can say."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        media = _media(config, store, tracker, client=_Client({_HASH}, down=True))

        assert media.contents(_OPERATOR, media_id).copies is Copies.UNKNOWN

    def test_copied_but_gone_from_the_client_is_the_only_copy(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """The torrent left the client: its files with it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert (
            _media(config, store, tracker, client=_Client(set())).contents(_OPERATOR, media_id).copies
            is Copies.ONLY_COPY
        )

    def test_a_folder_dropped_by_hand_is_the_only_copy(self, config: Config, store: AppStore, tracker: Path) -> None:
        """No torrent ever held it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED, info_hash=None)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.ONLY_COPY

    def test_a_folder_no_tunnel_carries_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Its torrent is not known."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.UNKNOWN

    def test_a_hash_the_tracker_does_not_know_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The client holds the torrent, but how ingest took it is not recorded."""
        tracker.write_text("{}", encoding="utf-8")
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.UNKNOWN


def _ended_on(store: AppStore, folder: Path, *, closure: ClosureReason | None) -> Tunnel:
    """Store a tunnel of the test torrent, ended on a folder.

    Args:
        store: The store.
        folder: Its staging folder.
        closure: Why it closed; ``None`` for a tunnel done.

    Returns:
        The tunnel.
    """
    tunnel = _tunnel_on(store, folder, state=TunnelState.RUNNING)
    if closure is None:
        tunnel.done(1200)
    else:
        tunnel.close(closure, "Newer.Release" if closure is ClosureReason.SUPERSEDED else None, 1200)
    store.tunnels.save(tunnel)
    return tunnel


class TestCopiesAfterATunnelEnded:
    """A tunnel ended answers only for the folder it still holds: never for another at that path."""

    def test_the_folder_a_superseded_tunnel_holds_keeps_its_answer(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Still where its closure left it: its own torrent says its copies."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _ended_on(store, folder, closure=ClosureReason.SUPERSEDED)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.KEEPS_FILES

    def test_another_folder_at_a_reserved_name_is_not_answered_from_the_held_one(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """The held folder is in ``ebooks``; the only copy staged at its old name is not said kept."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _ended_on(store, folder, closure=ClosureReason.SUPERSEDED)
        media = _media(config, store, tracker)
        media.reclassify(_OPERATOR, media_id, "ebooks")
        _folder(config, "001-MOVIES", "Dune (2021)")

        assert media.contents(_OPERATOR, media_id).copies is Copies.UNKNOWN

    def test_another_folder_at_a_released_name_is_not_answered_from_the_removed_one(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """The app removed the held folder: one staged at its name later is another."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _ended_on(store, folder, closure=ClosureReason.SUPERSEDED)
        media = _media(config, store, tracker)
        media.delete(_OPERATOR, media_id, _whole(config, media_id))
        _folder(config, "001-MOVIES", "Dune (2021)")

        assert media.contents(_OPERATOR, media_id).copies is Copies.UNKNOWN

    @pytest.mark.parametrize(
        "closure",
        [None, ClosureReason.FILES_ABSENT, ClosureReason.TORRENT_REMOVED],
        ids=["done", "files-absent", "torrent-removed"],
    )
    def test_a_folder_at_the_path_of_a_tunnel_ended_otherwise_is_unknown(
        self, config: Config, store: AppStore, tracker: Path, closure: ClosureReason | None
    ) -> None:
        """Such a tunnel holds no folder: whatever is at its path is not said to be its torrent's."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _ended_on(store, folder, closure=closure)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.UNKNOWN


class TestCopiesOfASharedFolder:
    """A folder several journeys share says the worst of its videos' copies."""

    @pytest.mark.parametrize(
        ("releases", "videos", "case"),
        [
            ((("Silo.S01E01", _HASH),), ("Silo.S01E01.mkv",), Copies.KEEPS_FILES),
            ((("Silo.S01E01", _HASH),), ("Silo.S01E01.mkv", "Silo.S01E09.mkv"), Copies.UNKNOWN),
            ((("Silo.S01E01", _HASH), ("Silo.S01E02", None)), ("Silo.S01E01.mkv", "Silo.S01E02.mkv"), Copies.ONLY_COPY),
        ],
        ids=["a-torrent-keeps-it", "a-video-nobody-brought", "one-dropped-by-hand"],
    )
    def test_the_folder_says_the_worst_of_what_it_holds(
        self,
        config: Config,
        store: AppStore,
        tracker: Path,
        releases: tuple[tuple[str, str | None], ...],
        videos: tuple[str, ...],
        case: Copies,
    ) -> None:
        """« qBittorrent keeps its files » was said of a folder one video of which was the only one there is."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Silo (2023)")
        (folder / "video.mkv").unlink()
        for name in videos:
            (folder / name).write_bytes(b"x")
        for at, (release, info_hash) in enumerate(releases):
            tunnel = Tunnel(
                id=TunnelId(f"tunnel-{at}"),
                created_at=1000 + at,
                updated_at=1000,
                info_hash=info_hash,
                release_name=release,
                staging_path=str(folder),
            )
            store.tunnels.save(tunnel)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is case


class TestContinue:
    """« Continuer » is the tunnel's resume."""

    def test_continue_resumes_the_blocked_tunnel(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The tunnel is queued again with a resume request."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        asked = _media(config, store, tracker).continue_(_OPERATOR, media_id)

        assert not asked.joined
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.QUEUED
        request = store.runs.get(asked.uid)
        assert request is not None and request.kind is RunKind.TUNNEL
        assert request.tunnel_job is not None and request.tunnel_job.action is TunnelAction.RESUME

    def test_continue_of_a_folder_no_tunnel_carries_is_refused(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Nothing to resume: the sweep opens its tunnel."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")

        with pytest.raises(NotInTunnel):
            _media(config, store, tracker).continue_(_OPERATOR, media_id)


class TestEnqueue:
    """The v1 twin of v0's enqueue: a pending decision, seeded with candidates."""

    def _decision(self, config: Config, decision_id: str) -> tuple[str, str, str, str, int | None, str]:
        """Read a decision row.

        Args:
            config: The config.
            decision_id: Its id.

        Returns:
            Its path, kind, status, title, year and trigger.
        """
        conn = sqlite3.connect(str(config.app_db_path))
        try:
            row = conn.execute(
                "SELECT staging_path, media_kind, status, extracted_title, extracted_year, trigger"
                " FROM scrape_decision WHERE id = ?",
                (int(decision_id),),
            ).fetchone()
        finally:
            conn.close()
        return row

    def test_enqueue_files_a_pending_decision_with_its_candidates(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A film: searched by its folder's title and year, the decision filed pending."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        candidate = DecisionCandidate(provider="tmdb", provider_id=438631, title="Dune", year=2021, score=0.9)
        search = _Search([candidate])

        enqueued = _media(config, store, tracker, search=search).enqueue(_OPERATOR, media_id)

        assert search.asked == [("movie", "Dune", 2021)]
        assert (enqueued.media_kind, enqueued.title, enqueued.candidates_count) == ("movie", "Dune", 1)
        assert enqueued.candidates_seeded and enqueued.decision_id is not None
        assert self._decision(config, enqueued.decision_id) == (str(folder), "movie", "pending", "Dune", 2021, "manual")

    def test_a_decision_filed_by_hand_is_announced(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Another screen's decisions move: the live rule reads ``queued_for_decision``."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        bus = EventBus()
        said: list[ItemProgressed] = []
        bus.subscribe(ItemProgressed, said.append)

        _media(config, store, tracker, bus=bus).enqueue(_OPERATOR, media_id)

        assert [(one.step, one.item, one.status) for one in said] == [("scrape", "Dune (2021)", "queued_for_decision")]

    def test_a_provider_down_still_files_the_decision(self, config: Config, store: AppStore, tracker: Path) -> None:
        """No candidate, said so: the screen opens on the manual search."""
        _, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        enqueued = _media(config, store, tracker, search=_Search(None)).enqueue(_OPERATOR, media_id)

        assert not enqueued.candidates_seeded
        assert enqueued.candidates_count == 0 and enqueued.decision_id is not None

    def test_an_other_item_needs_its_kind(self, config: Config, store: AppStore, tracker: Path) -> None:
        """An AUTRES item with no kind named: refused, nothing moves."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")

        with pytest.raises(KindRequired):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id)

        assert folder.is_dir()

    def test_an_other_item_is_reclassed_into_its_kind(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Placed as a sort would, cleaned; searched under the cleaned title."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        search = _Search([])

        enqueued = _media(config, store, tracker, search=search).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert not folder.exists()
        assert search.asked == [("movie", "The Wild Robot", 2024)]
        assert enqueued.decision_id is not None
        path, kind, *_ = self._decision(config, enqueued.decision_id)
        assert Path(path).parent == config.paths.staging_dir / "001-MOVIES" and kind == "movie"

    def test_a_terminal_item_is_not_enqueueable(self, config: Config, store: AppStore, tracker: Path) -> None:
        """An ebook is filed: no decision to take."""
        _, media_id = _folder(config, "004-EBOOKS", "Book")

        with pytest.raises(NotEnqueueable):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id)


class _SilentJournal:
    """A deletion journal that answers, but whose writes never land (``record_destruction`` is fail-soft)."""

    def reachable(self) -> bool:
        """Say it answers.

        Returns:
            True.
        """
        return True

    def record(self, path: Path, detail: str) -> bool:
        """Lose the write.

        Args:
            path: The path.
            detail: The detail.

        Returns:
            False: the row was not read back.
        """
        return False


def _preprod(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as the preprod, every volume mounted (the staging root's marker is the test's to lay).

    Args:
        monkeypatch: The test's patcher.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)


def _mark_preprod_root(config: Config) -> None:
    """Lay the preprod's marker in the staging root: a root an operator declared as the preprod's.

    Args:
        config: The config.
    """
    (config.paths.staging_dir / sandbox_guard.ROOT_MARKERS[sandbox_guard.Environment.STAGING]).write_text("")


class TestSandboxGuard:
    """Finding 1: on the preprod every destructive verb stays inside its marked, mounted roots."""

    def test_delete_on_an_unmarked_preprod_root_is_refused(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The staging root holds no preprod marker: nothing removed, nothing journaled."""
        _preprod(monkeypatch)
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        with pytest.raises(OutsideSandbox):
            _media(config, store, tracker).delete(_OPERATOR, media_id, _whole(config, media_id))

        assert folder.is_dir()
        assert _journal_rows(config) == []

    def test_discard_reclassify_restore_on_an_unmarked_preprod_root_are_refused(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No move either: the folder stays where it is for each."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "ebooks")
        target = config.paths.staging_dir / "004-EBOOKS" / "Book"
        _preprod(monkeypatch)

        with pytest.raises(OutsideSandbox):
            media.restore(_OPERATOR, moved.media_id)
        with pytest.raises(OutsideSandbox):
            media.reclassify(_OPERATOR, moved.media_id, "audio")
        with pytest.raises(OutsideSandbox):
            media.discard(_OPERATOR, moved.media_id, _whole(config, moved.media_id))

        assert target.is_dir() and not folder.exists()
        assert _journal_rows(config) == []

    def test_enqueue_reclass_on_an_unmarked_preprod_root_is_refused(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The AUTRES item is never moved into the film directory."""
        _preprod(monkeypatch)
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")

        with pytest.raises(OutsideSandbox):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert folder.is_dir()

    def test_delete_on_a_marked_preprod_root_goes_through(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Inside the preprod's own root, the deletion is done and journaled."""
        _preprod(monkeypatch)
        _mark_preprod_root(config)
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        assert _media(config, store, tracker).delete(_OPERATOR, media_id, _whole(config, media_id)).journaled
        assert not folder.exists()


def _admit_a_writer(store: AppStore) -> None:
    """Admit a pipeline-lane request, its worker this very process: a live writer of the staging.

    Args:
        store: The store the verbs read the writer in.
    """
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time() - 1)
    request.admit(os.getpid(), time.time())
    store.runs.insert(request)


class TestEnqueueReclassAdmission:
    """Row 691: the reclass of an unsorted item asks the admission every other staging writer asks."""

    def test_enqueue_reclass_is_refused_while_a_writer_is_admitted(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A run is admitted: the AUTRES item is not moved, the film directory is untouched, no decision is filed."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        _admit_a_writer(store)

        with pytest.raises(WriterRunning):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert (folder / "video.mkv").is_file()
        assert list((config.paths.staging_dir / "001-MOVIES").iterdir()) == []
        assert not is_tunnel_lock_held(folder, tunnel_locks_dir_for(config.paths.data_dir))

    def test_the_item_is_claimed_for_the_whole_reclass_and_released_after(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pipeline lane's admission backs off from the claim between the dry run and the move."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        locks = tunnel_locks_dir_for(config.paths.data_dir)
        held_at: list[bool] = []
        real = Sorter.reclass_item

        def probe(self: Sorter, *args: object, **kwargs: object) -> object:
            held_at.append(is_tunnel_lock_held(folder, locks))
            return real(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(Sorter, "reclass_item", probe)

        _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert held_at == [True, True]  # the dry run and the real one
        assert not is_tunnel_lock_held(folder, locks)

    def test_the_claim_is_released_when_the_reclass_fails(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A place taken refuses the reclass: the claim does not outlive it."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        _folder(config, "001-MOVIES", "The Wild Robot (2024)")

        with pytest.raises(PlaceTaken):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert not is_tunnel_lock_held(folder, tunnel_locks_dir_for(config.paths.data_dir))


class TestEnqueueGuards:
    """Findings 2, 3 and 11: enqueue never moves an item it cannot file a decision for."""

    def test_enqueue_is_refused_while_the_other_item_s_tunnel_runs(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A worker is on the AUTRES folder: it is not moved under it."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        _tunnel_on(store, folder, state=TunnelState.RUNNING)

        with pytest.raises(IllegalMove):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert folder.is_dir()
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.RUNNING

    @pytest.mark.parametrize("entered", ["before", "during the search", "after the last look"])
    def test_enqueue_is_refused_while_the_medium_is_being_filed(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch, entered: str
    ) -> None:
        """The run looks at the decision no more: refused with its own reason, the engine's identification kept."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        writer = DecisionWriter(config.app_db_path)
        assert writer.record_engine_match(folder, "movie", "Dune", 2021, "[]", "tmdb", 438631, None)
        before = DecisionRecords(config.app_db_path).of_folder(folder)
        tunnel = _tunnel_on(store, folder, state=TunnelState.RUNNING)

        def file() -> None:
            tunnel.advance(Rung.DISPATCH, 1500)
            store.tunnels.save(tunnel)

        def filing_first(act: Callable[..., object]) -> Callable[..., object]:
            return lambda *args, **said: (file(), act(*args, **said))[1]

        media = _media(config, store, tracker)
        if entered == "before":
            file()
        elif entered == "during the search":
            monkeypatch.setattr(media, "_search", filing_first(_Search([])))
        else:
            monkeypatch.setattr(DecisionWriter, "upsert", filing_first(DecisionWriter.upsert))

        with pytest.raises(AppConflict) as refused:
            media.enqueue(_OPERATOR, media_id)

        assert refused.value.code == "decision.filing"
        after = DecisionRecords(config.app_db_path).of_folder(folder)
        assert before is not None and after is not None
        assert replace(after, updated_at=before.updated_at) == before

    def test_enqueue_ends_the_blocked_tunnel_of_the_other_item(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Its tunnel would point at a folder gone: it is ended before the move."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    def test_no_library_configured_refuses_before_the_reclass(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Without a library there is no decision to show: the AUTRES item stays, nothing in the film directory."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        media = _media(config, store, tracker)
        bare = config.model_copy(
            update={"paths": config.paths.model_copy(update={"data_dir": config.paths.staging_dir.parent / "bare"})}
        )
        media._config = bare

        with pytest.raises(LibraryUnavailable):
            media.enqueue(_OPERATOR, media_id, media_kind="movie")

        assert folder.is_dir()
        assert list((config.paths.staging_dir / "001-MOVIES").iterdir()) == []

    def test_a_library_that_does_not_answer_refuses_before_the_reclass(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A configured library that is absent: nothing moves."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        media = _media(config, store, tracker)
        absent = config.paths.model_copy(update={"data_dir": config.paths.staging_dir.parent / "absent"})
        media._config = config.model_copy(update={"paths": absent})

        def never(*args: object) -> Path:
            raise AssertionError("reclassed before the library was known to answer")

        monkeypatch.setattr(StagedMedia, "_reclass", never)

        with pytest.raises(LibraryUnavailable):
            media.enqueue(_OPERATOR, media_id, media_kind="movie")

        assert folder.is_dir()

    def test_no_library_configured_refuses_a_film_before_the_search(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Nothing is asked of the providers for a decision that has nowhere to go."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        search = _Search([])
        media = _media(config, store, tracker, search=search)
        bare = config.paths.model_copy(update={"data_dir": config.paths.staging_dir.parent / "bare"})
        media._config = config.model_copy(update={"paths": bare})

        with pytest.raises(LibraryUnavailable):
            media.enqueue(_OPERATOR, media_id)

        assert search.asked == []

    def test_a_reclass_onto_a_taken_place_is_refused(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A film folder of the cleaned name is there: neither replaced nor joined, the AUTRES item untouched."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        taken, _ = _folder(config, "001-MOVIES", "The Wild Robot (2024)")
        (taken / "keep.txt").write_text("mine")

        with pytest.raises(PlaceTaken):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert folder.is_dir()
        assert (taken / "keep.txt").read_text() == "mine"

    def test_a_decision_not_written_is_a_failure_and_the_item_goes_back(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The writer is fail-soft: its ``None`` is answered as a refusal, the reclassed item moved back."""
        folder, media_id = _folder(config, "098-AUTRES", "The.Wild.Robot.2024.1080p-GRP")
        monkeypatch.setattr(StagedMedia, "_upsert", lambda *args: None)

        with pytest.raises(LibraryUnavailable):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id, media_kind="movie")

        assert folder.is_dir()
        assert list((config.paths.staging_dir / "001-MOVIES").iterdir()) == []

    def test_a_decision_not_written_keeps_where_the_item_was_reclassified_from(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The item goes back into ``autres``, where its record still says where it came from."""
        _, media_id = _folder(config, "001-MOVIES", "The Wild Robot (2024)")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "autres")
        monkeypatch.setattr(StagedMedia, "_upsert", lambda *args: None)

        with pytest.raises(LibraryUnavailable):
            media.enqueue(_OPERATOR, moved.media_id, media_kind="movie")

        passed = config.paths.staging_dir / "098-AUTRES" / "The Wild Robot (2024)"
        assert passed.is_dir()
        assert store.tunnels.reclassification_to(str(passed)) is not None

    def test_a_film_whose_decision_is_not_written_is_a_failure(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No move to undo: the refusal alone."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        monkeypatch.setattr(StagedMedia, "_upsert", lambda *args: None)

        with pytest.raises(LibraryUnavailable):
            _media(config, store, tracker).enqueue(_OPERATOR, media_id)

        assert folder.is_dir()

    def test_a_second_enqueue_answers_the_same_decision(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Idempotent: the pending decision is refreshed, not doubled."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        media = _media(config, store, tracker)

        first = media.enqueue(_OPERATOR, media_id)
        second = media.enqueue(_OPERATOR, media_id)

        assert first.decision_id is not None and second.decision_id == first.decision_id


class TestSafeMove:
    """Finding 4: a move across filesystems never destroys the only whole copy, and journals what it removes."""

    @staticmethod
    def _across_filesystems(monkeypatch: pytest.MonkeyPatch) -> None:
        """Make every rename of a medium cross a filesystem boundary.

        The verified copy's own rename, from its temporary sibling into the target, stays on the target's
        filesystem and goes through.

        Args:
            monkeypatch: The test's patcher.
        """
        real_rename = os.rename

        def rename(source: object, target: object) -> None:
            if Path(str(source)).name.startswith(STAGING_TMP_PREFIX):
                real_rename(source, target)  # type: ignore[arg-type]
                return
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        monkeypatch.setattr(staging_module.os, "rename", rename)

    def test_a_failed_source_removal_keeps_both_trees(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The target is the whole copy: it stays, the partly removed source too, both journaled and named."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        (folder / "second.bin").write_bytes(b"y")
        self._across_filesystems(monkeypatch)
        real_rmtree = shutil.rmtree

        def rmtree(path: object, *args: object, **kwargs: object) -> None:
            if Path(str(path)) == folder:
                (folder / "video.mkv").unlink()
                raise OSError(errno.EBUSY, "busy")
            real_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(staging_module.shutil, "rmtree", rmtree)

        with pytest.raises(StagingMoveFailed):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        target = config.paths.staging_dir / "004-EBOOKS" / "Book"
        assert (target / "video.mkv").read_bytes() == b"x" and (target / "second.bin").read_bytes() == b"y"
        assert folder.is_dir()
        rows = _journal_rows(config)
        assert [row["path"] for row in rows] == [str(folder)]
        assert str(target) in str(rows[0]["detail"])
        assert store.tunnels.reclassification_to(str(target)) is not None

    def test_a_short_copy_keeps_the_source_and_raises(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Row 722: a copy that comes back short and raises nothing is refused: the source stays whole."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        self._across_filesystems(monkeypatch)
        real_copyfile = shutil.copyfile

        def copyfile(src: str, dst: str, **kwargs: object) -> str:
            real_copyfile(src, dst, **kwargs)  # type: ignore[arg-type]
            Path(dst).write_bytes(b"")
            return dst

        monkeypatch.setattr(shutil, "copyfile", copyfile)

        with pytest.raises(StagingMoveFailed):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        target = config.paths.staging_dir / "004-EBOOKS" / "Book"
        assert (folder / "video.mkv").read_bytes() == b"x"
        assert not target.exists()
        assert sorted(p.name for p in target.parent.iterdir()) == []

    def test_a_failed_copy_removes_only_the_partial_copy(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The source is whole: the partial target goes, journaled, and no record is left."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        self._across_filesystems(monkeypatch)

        def copytree(source: object, target: object, **kwargs: object) -> None:
            Path(str(target)).mkdir(parents=True)
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(staging_module.shutil, "copytree", copytree)

        with pytest.raises(StagingMoveFailed):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        target = config.paths.staging_dir / "004-EBOOKS" / "Book"
        assert (folder / "video.mkv").read_bytes() == b"x"
        assert not target.exists()
        assert [row["path"] for row in _journal_rows(config)] == [str(target)]
        assert store.tunnels.reclassification_to(str(target)) is None

    def test_a_copy_onto_an_existing_target_removes_nothing_of_it(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """R7: the target already holds a medium: the copy is refused and that medium is never removed."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        target = config.paths.staging_dir / "004-EBOOKS" / "Book"
        target.mkdir(parents=True)
        (target / "other.bin").write_bytes(b"theirs")
        self._across_filesystems(monkeypatch)

        with pytest.raises(StagingMoveFailed):
            _media(config, store, tracker)._move(folder, target, media_id)

        assert (target / "other.bin").read_bytes() == b"theirs"
        assert (folder / "video.mkv").read_bytes() == b"x"
        assert _journal_rows(config) == []

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes into every directory")
    def test_a_target_that_cannot_be_created_is_the_typed_failure(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """N1: an unwritable parent raised a bare PermissionError; it is a StagingMoveFailed, source whole."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        parent = config.paths.staging_dir / "004-EBOOKS"
        parent.mkdir(parents=True, exist_ok=True)
        target = parent / "Book"
        self._across_filesystems(monkeypatch)
        parent.chmod(0o500)
        try:
            with pytest.raises(StagingMoveFailed, match="creating its target"):
                _media(config, store, tracker)._move(folder, target, media_id)
        finally:
            parent.chmod(0o700)

        assert (folder / "video.mkv").read_bytes() == b"x"
        assert not target.exists()
        assert _journal_rows(config) == []

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes into every directory")
    def test_a_target_folder_that_cannot_be_created_is_the_typed_failure(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """N1: an absent parent under an unwritable folder raised a bare PermissionError before any rename."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        grandparent = config.paths.staging_dir / "004-EBOOKS"
        grandparent.mkdir(parents=True, exist_ok=True)
        target = grandparent / "absent" / "Book"
        grandparent.chmod(0o500)
        try:
            with pytest.raises(StagingMoveFailed, match="creating its target"):
                _media(config, store, tracker)._move(folder, target, media_id)
        finally:
            grandparent.chmod(0o700)

        assert (folder / "video.mkv").read_bytes() == b"x"
        assert not target.parent.exists()
        assert _journal_rows(config) == []

    def test_a_rename_refused_for_another_cause_copies_nothing(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only a cross-device rename falls back to a copy: any other refusal moves nothing and copies nothing."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")

        def rename(source: object, target: object) -> None:
            raise OSError(errno.EACCES, "Permission denied")

        def copytree(source: object, target: object, **kwargs: object) -> None:
            raise AssertionError("a rename refused for another cause than EXDEV must not copy")

        monkeypatch.setattr(staging_module.os, "rename", rename)
        monkeypatch.setattr(staging_module.shutil, "copytree", copytree)

        with pytest.raises(StagingMoveFailed, match="nothing moved"):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        assert (folder / "video.mkv").read_bytes() == b"x"
        assert not (config.paths.staging_dir / "004-EBOOKS" / "Book").exists()
        assert _journal_rows(config) == []
        assert store.tunnels.reclassification_to(str(config.paths.staging_dir / "004-EBOOKS" / "Book")) is None

    def test_a_move_across_filesystems_completes(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Copied, then the source removed: the medium is whole at its target."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")
        self._across_filesystems(monkeypatch)

        _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        assert not folder.exists()
        assert (config.paths.staging_dir / "004-EBOOKS" / "Book" / "video.mkv").read_bytes() == b"x"


class TestReclassifyRecordFirst:
    """Finding 5: the row is written before the move."""

    def test_a_failed_record_moves_nothing(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``app.db`` refuses the write: the medium stays where it can be found."""
        folder, media_id = _folder(config, "001-MOVIES", "Book")

        def refuse(reclassification: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(store.tunnels, "record_reclassification", refuse)

        with pytest.raises(sqlite3.OperationalError):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "ebooks")

        assert folder.is_dir()
        assert not (config.paths.staging_dir / "004-EBOOKS" / "Book").exists()


class TestRealJournal:
    """Finding 7: the library's journal itself refuses a destruction it could not trace."""

    def test_an_absent_library_refuses_discard_and_delete(self, config: Config, store: AppStore, tracker: Path) -> None:
        """No library.db: nothing moved, nothing removed."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        journal = LibraryJournal(config.paths.staging_dir.parent / "absent.db")
        media = _media(config, store, tracker, journal=journal)

        assert not journal.reachable()
        with pytest.raises(JournalUnavailable):
            media.discard(_OPERATOR, media_id, _whole(config, media_id))
        with pytest.raises(JournalUnavailable):
            media.delete(_OPERATOR, media_id, _whole(config, media_id))

        assert folder.is_dir()

    def test_a_library_without_the_journal_table_refuses_delete(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A database with no ``destructive_op``: the folder stays."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        other = config.paths.staging_dir.parent / "other.db"
        conn = sqlite3.connect(str(other))
        conn.execute("CREATE TABLE unrelated (x INTEGER)")
        conn.commit()
        conn.close()

        with pytest.raises(JournalUnavailable):
            _media(config, store, tracker, journal=LibraryJournal(other)).delete(
                _OPERATOR, media_id, _whole(config, media_id)
            )

        assert folder.is_dir()

    def test_the_library_journal_answers(self, config: Config) -> None:
        """The migrated library holds the table."""
        assert LibraryJournal(config.app_db_path).reachable()


class TestDeleteSafety:
    """Findings 8, 9 and 10: delete under a worker, part way, and an unread trace."""

    def test_delete_is_refused_while_its_tunnel_runs(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A worker is on it: nothing removed, nothing journaled, the tunnel still running."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        _tunnel_on(store, folder, state=TunnelState.RUNNING)

        with pytest.raises(IllegalMove):
            _media(config, store, tracker).delete(_OPERATOR, media_id, _whole(config, media_id))

        assert folder.is_dir()
        assert _journal_rows(config) == []
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.RUNNING

    def test_a_removal_failed_part_way_is_journaled(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Some of the folder is gone: one row says so, and the verb fails."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        def rmtree(path: object, *args: object, **kwargs: object) -> None:
            (folder / "video.mkv").unlink()
            raise OSError(errno.EACCES, "denied")

        monkeypatch.setattr(staging_module.shutil, "rmtree", rmtree)

        with pytest.raises(StagingMoveFailed):
            _media(config, store, tracker).delete(_OPERATOR, media_id, _whole(config, media_id))

        rows = _journal_rows(config)
        assert [row["path"] for row in rows] == [str(folder)]
        assert "failed part way" in str(rows[0]["detail"])

    def test_what_a_failed_deletion_leaves_is_still_its_journey_s(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Ended before its files went, the journey left the rejected folder to nobody; it now waits for a person."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        tunnel = _tunnel_on(store, folder, state=TunnelState.BLOCKED)
        media = _media(config, store, tracker)

        with monkeypatch.context() as patched:
            patched.setattr(staging_module.shutil, "rmtree", _denied)
            with pytest.raises(StagingMoveFailed):
                media.delete(_OPERATOR, media_id, _whole(config, media_id))

        owner = store.tunnels.get(tunnel.id)
        assert folder.is_dir() and owner is not None
        assert owner.carries_staged_folder and removal_unfinished(owner) is not None

        media.delete(_OPERATOR, media_id, _whole(config, media_id))

        ended = store.tunnels.get(tunnel.id)
        assert not folder.exists() and ended is not None and ended.state is TunnelState.DONE

    def test_a_quarantine_that_did_not_move_gives_the_journeys_back_and_is_read_again(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nothing left: the journey stands where it stood, its request still in the queue, and the screens read."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        tunnel = _tunnel_on(store, folder, state=TunnelState.QUEUED)
        before = store.tunnels.get(tunnel.id)
        request = RunRequest.ask(
            RunKind.TUNNEL, RunTrigger.SYSTEM, TunnelJob(TunnelAction.START, tunnel.id), AccountId("account-1"), 1000.0
        )
        store.runs.insert(request)
        bus, moved = EventBus(), []
        bus.subscribe(StagingChanged, moved.append)
        monkeypatch.setattr(staging_module.os, "rename", _denied)

        with pytest.raises(StagingMoveFailed):
            _media(config, store, tracker, bus=bus).discard(_OPERATOR, media_id, _whole(config, media_id))

        assert (folder / "video.mkv").is_file()
        assert store.tunnels.get(tunnel.id) == before
        assert [one.uid for one in store.runs.open_for_tunnel(tunnel.id)] == [request.uid]
        assert [one.media_id for one in moved] == [media_id]

    def test_a_quarantine_whose_source_could_not_be_removed_leaves_the_journeys_waiting(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole copy is in the quarantine: set going again, the journey would file what is left of the source."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        tunnel = _tunnel_on(store, folder, state=TunnelState.QUEUED)
        bus, moved = EventBus(), []
        bus.subscribe(StagingChanged, moved.append)
        media = _media(config, store, tracker, bus=bus)
        confirmed = _whole(config, media_id)

        def elsewhere(*_args: object) -> None:
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        monkeypatch.setattr(staging_module.os, "rename", elsewhere)
        monkeypatch.setattr(staging_module, "copy_verified", lambda *_args, **_kwargs: True)
        monkeypatch.setattr(staging_module.shutil, "rmtree", _denied)

        with pytest.raises(StagingMoveFailed):
            media.discard(_OPERATOR, media_id, confirmed)

        kept = store.tunnels.get(tunnel.id)
        assert folder.is_dir() and kept is not None
        assert kept.state is TunnelState.BLOCKED and removal_unfinished(kept) is not None
        assert [one.media_id for one in moved] == [media_id]

    @pytest.mark.parametrize("act", ["delete", "discard"])
    def test_what_fails_after_the_removal_never_turns_its_answer(
        self, config: Config, store: AppStore, tracker: Path, monkeypatch: pytest.MonkeyPatch, act: str
    ) -> None:
        """« Not found » was answered for files that had just gone; the journal holds them, and the rest is written."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        tunnel = _tunnel_on(store, folder, state=TunnelState.BLOCKED)
        bus, moved = EventBus(), []
        bus.subscribe(StagingChanged, moved.append)
        media = _media(config, store, tracker, bus=bus)

        def lost(*_args: object) -> None:
            raise TunnelNotFound("no such tunnel")

        monkeypatch.setattr(media._tunnels, "abandon", lost)
        done = getattr(media, act)(_OPERATOR, media_id, _whole(config, media_id))

        assert done.journaled and not folder.exists()
        # « Abandonner » writes one line before its move, and one after.
        assert [row["path"] for row in list_recent(config.app_db_path)] == [str(folder)] * (1 + (act == "discard"))
        assert [one.media_id for one in moved] == [media_id]
        assert store.tunnels.get(tunnel.id) is not None

    @pytest.mark.parametrize("shown", ["unreadable", "readable"])
    def test_an_unreadable_folder_is_quarantined_whole_only_when_shown_as_such(
        self, config: Config, store: AppStore, tracker: Path, shown: str
    ) -> None:
        """Nothing is destroyed, so it may go; one that was readable when it was shown is not what was confirmed."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        readable = _whole(config, media_id)
        locked = folder / "Season 02"
        locked.mkdir()
        locked.chmod(0)
        media = _media(config, store, tracker)
        try:
            if shown == "readable":
                with pytest.raises(StagedMediumChanged):
                    media.discard(_OPERATOR, media_id, readable)
                assert (folder / "video.mkv").is_file()
                return
            place = media.discard(_OPERATOR, media_id, _whole(config, media_id)).quarantine_path
            locked = place / "Season 02"
            assert (place / "video.mkv").is_file() and locked.is_dir() and not folder.exists()
        finally:
            locked.chmod(0o755)

    def test_a_trace_lost_is_said(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The journal answered but the write did not land: ``journaled`` is false, for discard and delete."""
        _, first = _folder(config, "001-MOVIES", "Dune (2021)")
        second_folder, second = _folder(config, "002-TVSHOWS", "Dark (2017)")
        media = _media(config, store, tracker, journal=_SilentJournal())

        discarded = media.discard(_OPERATOR, first, _whole(config, first))
        deleted = media.delete(_OPERATOR, second, _whole(config, second))

        assert discarded.journaled is False and discarded.quarantine_path.is_dir()
        assert deleted.journaled is False and not second_folder.exists()


class TestCopiesUnknown:
    """Finding 12: what nobody can tell is never the only copy."""

    def test_no_client_configured_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Copied, but no client to ask whether it still holds the torrent."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker, client=None).contents(_OPERATOR, media_id).copies is Copies.UNKNOWN

    def test_an_acquisition_with_no_hash_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A tunnel of an acquisition whose torrent is not named: not a folder dropped by hand."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED, info_hash=None, wanted_id=42)

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.UNKNOWN


def _filed_tunnel_on(store: AppStore, folder: Path) -> Tunnel:
    """Store a tunnel that filed the folder's former medium and waits on Plex's match.

    Args:
        store: The store.
        folder: The staging folder its medium left, which a new release took.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"),
        created_at=1000,
        updated_at=1000,
        info_hash="c" * 40,
        staging_path=str(folder),
        filed_path="/Volumes/Disk1/medias/tv shows/Dark (2017)",
    )
    tunnel.advance(Rung.PLEX, 1100)
    tunnel.block(BlockReason.PLEX_MATCH, {"cause": "guid_mismatch"}, 1200)
    store.tunnels.save(tunnel)
    return tunnel


class TestFiledTunnel:
    """A filed tunnel keeps its old staging path, and carries no folder a new release stages there."""

    @pytest.mark.parametrize("verb", ["discard", "delete"])
    def test_removing_a_new_folder_of_its_name_leaves_its_plex_question(
        self, config: Config, store: AppStore, tracker: Path, verb: str
    ) -> None:
        """The new folder leaves; the filed tunnel still waits for the operator on its match."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        _filed_tunnel_on(store, folder)

        getattr(_media(config, store, tracker), verb)(_OPERATOR, media_id, _whole(config, media_id))

        assert not folder.exists()
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None
        assert (tunnel.state, tunnel.block_reason) == (TunnelState.BLOCKED, BlockReason.PLEX_MATCH)

    def test_continue_on_a_new_folder_of_its_name_leaves_its_block(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """« Continuer » on the new folder is not the filed tunnel's: its block is not lifted."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        _filed_tunnel_on(store, folder)

        with pytest.raises(NotInTunnel):
            _media(config, store, tracker).continue_(_OPERATOR, media_id)

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.BLOCKED

    @pytest.mark.parametrize("state", [TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED])
    def test_a_new_folder_at_its_path_is_not_the_copy_of_the_filed_torrent(
        self, config: Config, store: AppStore, tracker: Path, state: TunnelState
    ) -> None:
        """The client holds the torrent the filed medium came from, copied by ingest: the new folder is unknown."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        store.tunnels.save(
            Tunnel(
                id=TunnelId("tunnel-1"),
                created_at=1000,
                updated_at=1000,
                info_hash=_HASH,
                staging_path=str(folder),
                filed_path="/Volumes/Disk1/medias/tv shows/Dark (2017)",
                state=state,
                rung=Rung.PLEX,
            )
        )

        assert _media(config, store, tracker).contents(_OPERATOR, media_id).copies is Copies.UNKNOWN

    def test_a_new_folder_of_its_name_is_reclassified(self, config: Config, store: AppStore, tracker: Path) -> None:
        """No tunnel carries the new folder: « Ce n'est pas un média » moves it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _filed_tunnel_on(store, folder)

        _media(config, store, tracker).reclassify(_OPERATOR, media_id, "autres")

        assert not folder.exists()


class TestTheStagingMovesAreAnnounced:
    """A folder moved or removed by hand is said on the bus, so another screen's staging moves."""

    def test_each_move_is_announced_and_a_refused_one_is_not(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Reclassify, restore, discard and delete each publish ``StagingChanged`` with the id they were given."""
        _, book = _folder(config, "001-MOVIES", "Some Audiobook")
        _, film = _folder(config, "001-MOVIES", "Dune (2021)")
        bus = EventBus()
        said: list[StagingChanged] = []
        bus.subscribe(StagingChanged, said.append)
        media = _media(config, store, tracker, bus=bus)

        with pytest.raises(UnknownDestination):
            media.reclassify(_OPERATOR, book, "nowhere")
        moved = media.reclassify(_OPERATOR, book, "audio")
        media.restore(_OPERATOR, moved.media_id)
        media.discard(_OPERATOR, book, _whole(config, book))
        media.delete(_OPERATOR, film, _whole(config, film))

        assert [one.media_id for one in said] == [book, moved.media_id, book, film]


class TestAParkedFilmIsAnsweredByItsOwnFolder:
    """« Abandonner » on the card of a film the sorter parked moves that folder, and no other (row 694)."""

    def test_discard_moves_the_parked_folder_alone_to_the_quarantine(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """The film in place keeps every file; the parked copy is kept whole in the quarantine, journaled."""
        place, _ = _folder(config, "001-MOVIES", "Dune (2021)")
        (place / "video.mkv").write_bytes(b"the film in place")
        parked, media_id = _folder(config, "001-MOVIES", ".tmp_sort_old_Dune (2021)")
        (parked / "video.mkv").write_bytes(b"the parked copy")

        discarded = _media(config, store, tracker).discard(_OPERATOR, media_id, _whole(config, media_id))

        assert discarded.journaled
        assert not parked.exists()
        assert (place / "video.mkv").read_bytes() == b"the film in place"
        assert (discarded.quarantine_path / "video.mkv").read_bytes() == b"the parked copy"
        assert [(row["op"], row["path"]) for row in _journal_rows(config)] == [(OP_DELETE, str(parked))] * 2
