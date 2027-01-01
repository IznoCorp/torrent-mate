"""A decision whose medium was deleted no longer holds its library folder: the medium filed there again is correctable.

Seen on 2026-12-29: a film corrected, deleted, then filed again under the same folder answered 409 to every choice,
« une autre décision tient déjà le dossier de ce média dans la médiathèque ».
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from personalscraper.app.decisions.staged_medium import DecisionMedia
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.decisions import DecisionFolderTaken, DecisionMediumGone, Decisions, DecisionService
from personalscraper.app.tunnels.model import TunnelId
from personalscraper.http_v1.models.decisions import DecisionsModel
from personalscraper.indexer.deletion import delete_media_folder
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_DELETE,
    OP_OVERWRITE,
    PARTIAL_PREFIX,
    AppDestructionJournal,
)
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.unit.app.tunnels.test_decisions import (
    _SYSTEM,
    _filed,
    _pending,
    _row,
    bus,
    db_path,
    search,
    service,
    staging,
    store,
    tunnels,
)

__all__ = ["bus", "db_path", "search", "service", "staging", "store", "tunnels"]


class _Library:
    """A medium filed, corrected, deleted and filed again, over the real stores."""

    def __init__(self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, kind: str) -> None:
        """File the medium and correct it.

        Args:
            service: The decisions.
            store: The journeys.
            db_path: ``app.db``.
            staging: The staging's root.
            kind: ``movie`` or ``tvshow``.
        """
        self.service, self.store, self.db_path, self.kind = service, store, db_path, kind
        self.place = staging / ("001-MOVIES" if kind == "movie" else "002-TVSHOWS")
        self.folder = staging.parent / "disk_a" / "library" / "Rashōmon (1950)"
        self.former = self.file("filed-1", "First")
        self.correct(self.former)
        journey = store.tunnels.get(TunnelId("opened-1"))
        assert journey is not None
        journey.done(2001)
        store.tunnels.save(journey)

    def file(self, tunnel_id: str, release: str) -> int:
        """File a release of the medium into the library folder, identified in the staging.

        Args:
            tunnel_id: Its journey.
            release: The staged folder's name.

        Returns:
            Its decision.
        """
        staged = self.place / release
        decision = _pending(self.db_path, staged, self.kind)
        assert DecisionWriter(self.db_path).resolve(decision, "tmdb", 27205)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "medium.mkv").write_bytes(b"medium")
        _filed(self.store, staged, self.folder, tunnel_id=tunnel_id, info_hash=tunnel_id[-1] * 40)
        return decision

    def file_again(self) -> int:
        """File another release of the medium.

        Returns:
            Its decision.
        """
        return self.file("filed-2", "Second")

    def correct(self, decision: int) -> None:
        """« Corriger »: choose another medium for a filed one.

        Args:
            decision: Its decision.
        """
        self.service.resolve(_SYSTEM, str(decision), "tmdb", 64956, via="search_override")

    def delete(self) -> None:
        """Delete the medium from the library, journaled as the page's deletion is."""
        deleted = delete_media_folder(
            self.folder,
            db_path=self.db_path.with_name("library.db"),
            journal=AppDestructionJournal(self.db_path),
            actor="web:account",
            label="library",
        )
        assert deleted.outcome.value == "deleted" and not self.folder.exists()

    def history(self, decision: int) -> dict[str, object]:
        """A settled decision as the interface reads it.

        Args:
            decision: The decision.

        Returns:
            Its body.
        """
        read: Decisions = self.service.read(_SYSTEM)
        media = DecisionMedia(self.store.tunnels, _NothingStaged(), staging_root=self.place.parent)
        places = media.places([*(one.folder for one in read.pending), *(one.folder for one in read.settled)])
        body = DecisionsModel.from_decisions(read, places, located=True)
        return next(one.model_dump() for one in body.settled if one.id == str(decision))


class _NothingStaged:
    """A staging with no folder."""

    def staged_folders(self) -> list[object]:
        """List it.

        Returns:
            Nothing.
        """
        return []


@pytest.fixture(params=["movie", "tvshow"])
def library(
    request: pytest.FixtureRequest, service: DecisionService, store: AppStore, db_path: Path, staging: Path
) -> _Library:
    """A film or a show, filed and corrected.

    Args:
        request: Which.
        service: The decisions.
        store: The journeys.
        db_path: ``app.db``.
        staging: The staging's root.

    Returns:
        It.
    """
    return _Library(service, store, db_path, staging, request.param)


@pytest.mark.parametrize("told", [True, False], ids=["at the deletion", "left by an earlier version"])
def test_a_medium_corrected_deleted_and_filed_again_can_be_corrected(library: _Library, told: bool) -> None:
    """Whole path; what an earlier version left is freed at the supervisor's next look, the folder filled again."""
    library.delete()
    if told:
        library.service.library_folders_deleted([str(library.folder)])
    again = library.file_again()
    if not told:
        library.service.release_deleted_folders()

    library.correct(again)

    row = _row(library.db_path, again)
    assert (row["status"], row["staging_path"]) == ("resolved", str(library.folder))


def test_the_history_still_says_where_the_deleted_medium_was(library: _Library) -> None:
    """Its folder, its choice and its own journey, never those of the medium filed there since; it reopens nothing."""
    before = library.history(library.former)
    library.delete()
    library.service.library_folders_deleted([str(library.folder)])
    library.correct(library.file_again())
    later = library.store.tunnels.get(TunnelId("opened-2"))
    assert later is not None and later.staging_path == str(library.folder)
    later.created_at = int(time.time()) + 60
    library.store.tunnels.save(later)

    assert library.history(library.former) == before
    assert (before["folder"], before["journey_id"]) == (str(library.folder), "opened-1")
    with pytest.raises(DecisionMediumGone):
        library.service.reopen(_SYSTEM, str(library.former))


def test_a_medium_still_there_keeps_its_decision(library: _Library) -> None:
    """Another release joined it in its folder: the decision that settled the medium holds it."""
    again = library.file_again()
    library.service.release_deleted_folders()

    with pytest.raises(DecisionFolderTaken):
        library.correct(again)
    assert _row(library.db_path, library.former)["staging_path"] == str(library.folder)


@pytest.mark.parametrize(
    ("op", "actor", "detail"),
    [
        (OP_DELETE, "web:account", f"{INTENT_PREFIX}web:account: library"),
        (OP_DELETE, "web:account", f"{FAILED_PREFIX}web:account: library"),
        (OP_DELETE, "web:account", f"{PARTIAL_PREFIX}web:account: library"),
        (OP_DELETE, "crash-recovery", "partial copy"),
        (OP_DELETE, "dispatch", "replaced"),
        (OP_OVERWRITE, "dispatch", "replaced"),
    ],
)
def test_only_a_completed_deletion_frees_the_folder(library: _Library, op: str, actor: str, detail: str) -> None:
    """One that did not end, and a folder the filing takes away to fill it again, free nothing."""
    AppDestructionJournal(library.db_path).record(op=op, path=library.folder, actor=actor, detail=detail)

    library.service.release_deleted_folders()

    assert _row(library.db_path, library.former)["staging_path"] == str(library.folder)


def test_a_folder_out_of_sight_frees_nothing(library: _Library) -> None:
    """Its disk away or unreadable, the folder is not seen: nothing says the medium was deleted."""
    library.folder.parent.rename(library.folder.parent.with_name("unmounted"))

    library.service.library_folders_deleted([str(library.folder)])

    assert _row(library.db_path, library.former)["staging_path"] == str(library.folder)


def test_a_deletion_before_the_correction_frees_nothing(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path
) -> None:
    """The folder was deleted and filled again BEFORE this decision settled it: it is the medium there now."""
    folder = staging.parent / "disk_a" / "library" / "Rashōmon (1950)"
    AppDestructionJournal(db_path).record(op=OP_DELETE, path=folder, actor="web:account", detail="web:account: library")
    library = _Library(service, store, db_path, staging, "movie")

    service.release_deleted_folders()

    assert _row(db_path, library.former)["staging_path"] == str(folder)


def test_one_unreadable_folder_keeps_no_other_decision_from_being_followed(
    library: _Library, staging: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deletion answers, and what is seen gone is closed, whatever one folder refuses to say."""
    unreadable = staging / "001-MOVIES" / "Unreadable (2000)"
    kept, gone = (
        _pending(library.db_path, unreadable),
        _pending(library.db_path, staging / "001-MOVIES" / "Gone (2001)"),
    )
    library.delete()
    real = Path.exists

    def exists(path: Path, **options: bool) -> bool:
        """Refuse to say of the unreadable folder.

        Args:
            path: The folder.
            **options: What the caller asks.

        Returns:
            Whether it is there.

        Raises:
            PermissionError: For the unreadable one.
        """
        if path.name == unreadable.name:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, **options)

    monkeypatch.setattr(Path, "exists", exists)

    library.service.library_folders_deleted([str(unreadable), str(library.folder)])
    DecisionWriter(library.db_path).mark_superseded_orphans()

    assert _row(library.db_path, library.former)["staging_path"] != str(library.folder)
    assert [_row(library.db_path, one)["status"] for one in (kept, gone)] == ["pending", "superseded"]
