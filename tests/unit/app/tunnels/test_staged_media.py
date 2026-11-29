"""Unit tests for :class:`StagedMedia` — the staged medium's verbs (K4b P15, DESIGN § 2.12).

Over a ``tmp_path`` staging tree, a migrated ``library.db`` (the deletion journal, the decisions), a
``tmp_path`` ``app.db`` (the tunnels, the reclassifications), a fake candidate search, a fake torrent
client and an ingest tracker file of the test's own.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

import personalscraper.indexer.migrations as _migrations_pkg
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import WRITE_RIGHTS, InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.errors import AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RunKind, TunnelAction
from personalscraper.app.tunnels.model import BlockReason, IllegalMove, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.staging import (
    Copies,
    Destination,
    JournalUnavailable,
    KindRequired,
    LibraryJournal,
    NotEnqueueable,
    NotInTunnel,
    NotReclassified,
    PlaceTaken,
    StagedMedia,
    StagedMediumNotFound,
    UnknownDestination,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.staging import StagingDirConfig
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.destructive_journal import OP_DELETE, list_recent
from personalscraper.scraper.decision_candidate import DecisionCandidate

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
    conn = sqlite3.connect(str(library))
    apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    conn.close()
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


def _media(
    config: Config,
    store: AppStore,
    tracker: Path,
    *,
    client: _Client | None = None,
    search: _Search | None = None,
    journal: object | None = None,
) -> StagedMedia:
    """The verbs over the test's staging.

    Args:
        config: The config.
        store: The store.
        tracker: The ingest tracker's file.
        client: The torrent client; one holding the test hash by default.
        search: The provider search; one finding nothing by default.
        journal: The deletion journal; the library's by default.

    Returns:
        The service.
    """
    assert config.indexer.db_path is not None
    return StagedMedia(
        config=config,
        store=store,
        tunnels=TunnelService(store=store, clock=lambda: 2000.0),
        journal=journal if journal is not None else LibraryJournal(config.indexer.db_path),
        search=search if search is not None else _Search([]),
        client=client if client is not None else _Client({_HASH}),
        tracker_path=tracker,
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


def _tunnel_on(store: AppStore, folder: Path, *, state: TunnelState, info_hash: str | None = _HASH) -> Tunnel:
    """Store a tunnel carrying a folder.

    Args:
        store: The store.
        folder: Its staging folder.
        state: Blocked, running or queued.
        info_hash: Its torrent; ``None`` for a folder dropped by hand.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=info_hash, staging_path=str(folder)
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
    assert config.indexer.db_path is not None
    return list_recent(config.indexer.db_path)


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

        discarded = _media(config, store, tracker).discard(_OPERATOR, media_id)

        quarantine = config.paths.staging_dir / "_quarantine" / media_id
        assert discarded.quarantine_path == quarantine
        assert discarded.journaled
        assert not folder.exists()
        assert (quarantine / "video.mkv").read_bytes() == b"x"
        rows = _journal_rows(config)
        assert [(row["op"], row["path"]) for row in rows] == [(OP_DELETE, str(folder))]

    def test_a_second_discard_of_the_same_id_takes_a_suffix(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A medium back under the same name never overwrites the one quarantined before it."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        media = _media(config, store, tracker)
        media.discard(_OPERATOR, media_id)
        _folder(config, "001-MOVIES", "Dune (2021)")

        second = media.discard(_OPERATOR, media_id)

        assert second.quarantine_path.name == f"{media_id}_1"

    def test_discard_ends_the_blocked_tunnel_carrying_it(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Its tunnel is done, its queue left: the error is abandoned."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        _media(config, store, tracker).discard(_OPERATOR, media_id)

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    def test_discard_is_refused_while_its_tunnel_runs(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A worker is on it: nothing moves."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.RUNNING)

        with pytest.raises(IllegalMove):
            _media(config, store, tracker).discard(_OPERATOR, media_id)

        assert folder.is_dir()
        assert _journal_rows(config) == []

    def test_discard_is_refused_when_the_journal_is_down(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Refuse before destroying: the audit trail is the point."""
        folder, media_id = _folder(config, "098-AUTRES", "Some.Release")

        with pytest.raises(JournalUnavailable):
            _media(config, store, tracker, journal=_DownJournal()).discard(_OPERATOR, media_id)

        assert folder.is_dir()

    def test_an_unknown_id_is_not_found(self, config: Config, store: AppStore, tracker: Path) -> None:
        """An id no staged folder has: nothing to discard."""
        with pytest.raises(StagedMediumNotFound):
            _media(config, store, tracker).discard(_OPERATOR, "0" * 16)


class TestDelete:
    """The real deletion: journaled, refused on the read-only instance."""

    def test_delete_journals_and_removes(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The folder is gone from the disk; the journal names it."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        deleted = _media(config, store, tracker).delete(_OPERATOR, media_id)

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
            _media(config, store, tracker).delete(read_only, media_id)

        assert refused.value.code is RefusalCode.INSTANCE_FORBIDDEN_WRITE
        assert folder.is_dir()
        assert _journal_rows(config) == []

    def test_delete_ends_the_tunnel_carrying_it(self, config: Config, store: AppStore, tracker: Path) -> None:
        """A blocked tunnel on the deleted folder is done."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        _media(config, store, tracker).delete(_OPERATOR, media_id)

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    def test_delete_is_refused_when_the_journal_is_down(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Refuse before destroying."""
        folder, media_id = _folder(config, "002-TVSHOWS", "Dark (2017)")

        with pytest.raises(JournalUnavailable):
            _media(config, store, tracker, journal=_DownJournal()).delete(_OPERATOR, media_id)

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

    def test_reclassify_is_refused_while_a_tunnel_carries_it(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """A tunnel on its way holds the folder by its path: it is not moved under it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        with pytest.raises(IllegalMove):
            _media(config, store, tracker).reclassify(_OPERATOR, media_id, "autres")

        assert folder.is_dir()

    def test_a_reclassified_medium_discarded_leaves_no_record(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """Gone from its folder, it has nothing to be put back from: a later folder of that name is not it."""
        _, media_id = _folder(config, "001-MOVIES", "Book")
        media = _media(config, store, tracker)
        moved = media.reclassify(_OPERATOR, media_id, "ebooks")

        media.discard(_OPERATOR, moved.media_id)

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

        assert _media(config, store, tracker).copies(_OPERATOR, media_id) is Copies.KEEPS_FILES

    def test_moved_is_the_only_copy(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Ingest moved it: the staging holds the only copy, the torrent in the client or not."""
        tracker.write_text(json.dumps({_HASH: {"name": "Dune.2021", "action": "moved", "date": "x"}}), encoding="utf-8")
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker).copies(_OPERATOR, media_id) is Copies.ONLY_COPY

    def test_the_client_down_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The client does not answer: nobody can say."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        media = _media(config, store, tracker, client=_Client({_HASH}, down=True))

        assert media.copies(_OPERATOR, media_id) is Copies.UNKNOWN

    def test_copied_but_gone_from_the_client_is_the_only_copy(
        self, config: Config, store: AppStore, tracker: Path
    ) -> None:
        """The torrent left the client: its files with it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker, client=_Client(set())).copies(_OPERATOR, media_id) is Copies.ONLY_COPY

    def test_a_folder_dropped_by_hand_is_the_only_copy(self, config: Config, store: AppStore, tracker: Path) -> None:
        """No torrent ever held it."""
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED, info_hash=None)

        assert _media(config, store, tracker).copies(_OPERATOR, media_id) is Copies.ONLY_COPY

    def test_a_folder_no_tunnel_carries_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """Its torrent is not known."""
        _, media_id = _folder(config, "001-MOVIES", "Dune (2021)")

        assert _media(config, store, tracker).copies(_OPERATOR, media_id) is Copies.UNKNOWN

    def test_a_hash_the_tracker_does_not_know_is_unknown(self, config: Config, store: AppStore, tracker: Path) -> None:
        """The client holds the torrent, but how ingest took it is not recorded."""
        tracker.write_text("{}", encoding="utf-8")
        folder, media_id = _folder(config, "001-MOVIES", "Dune (2021)")
        _tunnel_on(store, folder, state=TunnelState.BLOCKED)

        assert _media(config, store, tracker).copies(_OPERATOR, media_id) is Copies.UNKNOWN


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
        assert config.indexer.db_path is not None
        conn = sqlite3.connect(str(config.indexer.db_path))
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
