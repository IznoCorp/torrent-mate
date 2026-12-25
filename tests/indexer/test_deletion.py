"""Tests for personalscraper.indexer.deletion — the one folder-deletion primitive."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import personalscraper.indexer.deletion as deletion
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.delete_permit import PermitDecision, veto
from personalscraper.indexer.deletion import DeleteOutcome, delete_media_folder
from personalscraper.indexer.destructive_journal import (
    OP_DELETE,
    AppDestructionJournal,
    list_recent,
)


class _Veto:
    """Permit that refuses every deletion."""

    def may_delete(self, path: Path) -> PermitDecision:
        return veto("seeding")


def _folder(tmp_path: Path) -> Path:
    folder = tmp_path / "Movie (2024)"
    folder.mkdir()
    (folder / "a.nfo").write_bytes(b"12345")
    return folder


def test_dry_run_measures_and_keeps_folder(tmp_path: Path) -> None:
    """A dry run measures the folder and deletes nothing."""
    folder = _folder(tmp_path)
    res = delete_media_folder(
        folder,
        db_path=tmp_path / "x.db",
        journal=AppDestructionJournal(tmp_path / "x.db"),
        actor="t",
        label="l",
        dry_run=True,
    )
    assert res.outcome is DeleteOutcome.DELETED
    assert (res.size_bytes, res.deleted_count) == (5, 1)
    assert folder.exists()


def test_delete_refuses_without_journal_db(tmp_path: Path) -> None:
    """A journal that does not answer deletes nothing: FAILED, the folder intact, nothing journaled."""
    folder = _folder(tmp_path)
    res = delete_media_folder(
        folder,
        db_path=tmp_path / "missing.db",
        journal=AppDestructionJournal(tmp_path / "missing.db"),
        actor="t",
        label="l",
    )
    assert res.outcome is DeleteOutcome.FAILED
    assert res.error == deletion.JOURNAL_UNREACHABLE
    assert (folder / "a.nfo").exists()
    assert not (tmp_path / "missing.db").exists()


def test_veto_keeps_folder(tmp_path: Path) -> None:
    """A vetoed deletion leaves the folder in place."""
    folder = _folder(tmp_path)
    res = delete_media_folder(
        folder,
        db_path=tmp_path / "x.db",
        journal=AppDestructionJournal(tmp_path / "x.db"),
        actor="t",
        label="l",
        permit=_Veto(),
    )
    assert res.outcome is DeleteOutcome.VETOED
    assert folder.exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_permit_that_cannot_answer_refuses_and_touches_nothing(tmp_path: Path, dry_run: bool) -> None:
    """A raised consult is an unknown, refused (row 662, ruling Q1): FAILED and ``refused``, nothing touched.

    The permit is the web deletion's own ``_Decided`` asked for a folder whose decision it never
    read: its ``KeyError`` is no longer read as ALLOW.
    """
    from personalscraper.app.library.deleting import _Decided

    folder = _folder(tmp_path)
    res = delete_media_folder(
        folder,
        db_path=tmp_path / "x.db",
        journal=AppDestructionJournal(tmp_path / "x.db"),
        actor="t",
        label="l",
        permit=_Decided({}),
        dry_run=dry_run,
    )
    assert (res.outcome, res.refused, res.deleted_count) == (DeleteOutcome.FAILED, True, 0)
    assert res.error is not None and str(folder) in res.error
    assert (folder / "a.nfo").is_file()
    assert list_recent(tmp_path / "x.db", limit=10) == []


def test_failure_reports_error(tmp_path: Path) -> None:
    """A removal that raises is reported as FAILED with its error."""
    res = delete_media_folder(
        tmp_path / "absent",
        db_path=tmp_path / "x.db",
        journal=AppDestructionJournal(tmp_path / "x.db"),
        actor="t",
        label="l",
    )
    assert res.outcome is DeleteOutcome.FAILED
    assert res.error


def _journal_db(tmp_path: Path) -> Path:
    """Create a migrated app.db (the schema the destructive journal uses)."""
    db_path = tmp_path / "app.db"
    ensure_app_schema(db_path)
    return db_path


class _Spies:
    """Records every journal write and outbox publish the primitive makes."""

    def __init__(self) -> None:
        self.journal: list[dict[str, object]] = []
        self.published: list[tuple[Path, str, Path]] = []

    def journal_for(self, db_path: Path) -> _SpyJournal:
        """Give the primitive a journal over *db_path* that also notes each line it is told.

        Args:
            db_path: The ``app`` store the lines are really written to.

        Returns:
            The spying port.
        """
        return _SpyJournal(AppDestructionJournal(db_path), self.journal)


class _SpyJournal:
    """A :class:`~personalscraper.core.destruction_port.DestructionPort` that notes each line and still writes it."""

    def __init__(self, real: AppDestructionJournal, seen: list[dict[str, object]]) -> None:
        """Wrap the real journal.

        Args:
            real: The journal that really writes.
            seen: Where each recorded line is noted.
        """
        self._real = real
        self._seen = seen

    def record(self, **kwargs: Any) -> None:
        """Note the line, then write it.

        Args:
            **kwargs: The journal's keyword arguments.
        """
        self._seen.append(kwargs)
        self._real.record(**kwargs)

    def reachable(self) -> bool:
        """Say whether the real journal answers.

        Returns:
            The real journal's answer.
        """
        return self._real.reachable()


@pytest.fixture
def spies(monkeypatch: pytest.MonkeyPatch) -> _Spies:
    """Spy on the outbox publish; the journal it hands out still writes for real."""
    spy = _Spies()

    monkeypatch.setattr(deletion, "_publish_deleted", lambda *args: spy.published.append(args))
    return spy


def test_deleted_writes_one_journal_row(tmp_path: Path, spies: _Spies) -> None:
    """A real deletion appends one destructive_op row with op, actor, detail, label and run_uid."""
    folder = _folder(tmp_path)
    db_path = _journal_db(tmp_path)
    res = delete_media_folder(
        folder,
        db_path=db_path,
        journal=spies.journal_for(db_path),
        actor="disk-clean",
        label=".actors",
        run_uid="run-1",
    )
    assert res.outcome is DeleteOutcome.DELETED
    rows = list_recent(db_path)
    assert len(rows) == 2
    from personalscraper.indexer.destructive_journal import INTENT_PREFIX

    intent = rows[1]  # newest first: the intent was written before the act
    assert str(intent["detail"]).startswith(INTENT_PREFIX)
    assert (intent["op"], intent["path"], intent["actor"]) == (OP_DELETE, str(folder), "disk-clean")
    row = rows[0]
    assert row["op"] == OP_DELETE
    assert row["actor"] == "disk-clean"
    assert row["path"] == str(folder)
    assert row["run_uid"] == "run-1"
    assert ".actors" in str(row["detail"])


def test_deleted_publishes_outbox_event(tmp_path: Path, spies: _Spies) -> None:
    """A real deletion publishes exactly one outbox event for the removed path."""
    folder = _folder(tmp_path)
    db_path = _journal_db(tmp_path)
    delete_media_folder(folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l")
    assert spies.published == [(folder, "l", db_path)]


def test_dry_run_neither_journals_nor_publishes(tmp_path: Path, spies: _Spies) -> None:
    """A dry run leaves no journal row and publishes nothing."""
    db_path = _journal_db(tmp_path)
    delete_media_folder(
        _folder(tmp_path), db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l", dry_run=True
    )
    assert spies.journal == []
    assert spies.published == []
    assert list_recent(db_path) == []


def test_veto_neither_journals_nor_publishes(tmp_path: Path, spies: _Spies) -> None:
    """A vetoed deletion leaves no journal row and publishes nothing."""
    db_path = _journal_db(tmp_path)
    delete_media_folder(
        _folder(tmp_path), db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l", permit=_Veto()
    )
    assert spies.journal == []
    assert spies.published == []
    assert list_recent(db_path) == []


def test_failure_neither_journals_nor_publishes(tmp_path: Path, spies: _Spies) -> None:
    """A failed removal leaves no journal row and publishes nothing."""
    db_path = _journal_db(tmp_path)
    res = delete_media_folder(
        tmp_path / "absent", db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l"
    )
    assert res.outcome is DeleteOutcome.FAILED
    assert spies.journal == []
    assert spies.published == []
    assert list_recent(db_path) == []


def test_staging_refuses_a_folder_outside_the_preprod_roots(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under staging a folder outside every preprod root is refused: nothing deleted, journaled or published."""
    from personalscraper.conf import sandbox_guard
    from personalscraper.conf.sandbox_guard import SandboxGuardError
    from tests.conf.test_sandbox_guard import _config, _root

    disk, stage = _root(tmp_path, "disk"), _root(tmp_path, "stage")
    config = _config(tmp_path, disk, stage)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    folder = _folder(tmp_path)
    db_path = _journal_db(tmp_path)
    with pytest.raises(SandboxGuardError):
        delete_media_folder(
            folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l", config=config
        )
    assert folder.exists()
    assert list_recent(db_path) == []
    assert spies.journal == []
    assert spies.published == []


def test_staging_deletes_a_folder_inside_a_preprod_root(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under staging a folder inside a marked, mounted root is deleted as usual."""
    from personalscraper.conf import sandbox_guard
    from tests.conf.test_sandbox_guard import _config, _root

    disk, stage = _root(tmp_path, "disk"), _root(tmp_path, "stage")
    config = _config(tmp_path, disk, stage)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    folder = disk / "Movie (2024)"
    folder.mkdir()
    res = delete_media_folder(
        folder,
        db_path=_journal_db(tmp_path),
        journal=spies.journal_for(_journal_db(tmp_path)),
        actor="t",
        label="l",
        config=config,
    )
    assert res.outcome is DeleteOutcome.DELETED
    assert not folder.exists()


def test_dev_refuses_a_folder_outside_the_dev_roots(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under dev a folder outside every dev root is refused: nothing deleted, journaled or published."""
    from personalscraper.conf import sandbox_guard
    from personalscraper.conf.sandbox_guard import SandboxGuardError
    from tests.conf.test_sandbox_guard import _config, _marked

    disk, stage = _marked(tmp_path, "disk", ".tm-dev-root"), _marked(tmp_path, "stage", ".tm-dev-root")
    config = _config(tmp_path, disk, stage)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    folder = _folder(tmp_path)
    db_path = _journal_db(tmp_path)
    with pytest.raises(SandboxGuardError):
        delete_media_folder(
            folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l", config=config
        )
    assert folder.exists()
    assert list_recent(db_path) == []
    assert spies.journal == []
    assert spies.published == []


def test_prod_unchanged_deletes_without_a_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In prod, a folder is deleted with no config and no marker, as before."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    folder = _folder(tmp_path)
    res = delete_media_folder(
        folder,
        db_path=_journal_db(tmp_path),
        journal=AppDestructionJournal(_journal_db(tmp_path)),
        actor="t",
        label="l",
    )
    assert res.outcome is DeleteOutcome.DELETED
    assert not folder.exists()


def test_staging_without_a_config_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under staging the roots are unknown without a config: the deletion fails closed."""
    from personalscraper.conf.sandbox_guard import SandboxGuardError

    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    folder = _folder(tmp_path)
    with pytest.raises(SandboxGuardError):
        delete_media_folder(
            folder, db_path=tmp_path / "x.db", journal=AppDestructionJournal(tmp_path / "x.db"), actor="t", label="l"
        )
    assert folder.exists()


def test_a_partial_removal_is_journaled_before_and_after_and_told_partial(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One entry the kernel cannot unlink, the rest deleted: intent row, then a row naming what was left, PARTIAL."""
    folder = tmp_path / "Movie (2024)"
    folder.mkdir()
    (folder / "Movie.mkv").write_bytes(b"v" * 10)
    (folder / "poster.jpg").write_bytes(b"p")
    (folder / "ghost.nfo").write_bytes(b"n")
    real_unlink = deletion.os.unlink

    def ghost_unlink(path: str | Path) -> None:
        if str(path).endswith("ghost.nfo"):
            raise FileNotFoundError(2, "No such file or directory", str(path))
        real_unlink(path)

    monkeypatch.setattr(deletion.os, "unlink", ghost_unlink)
    db_path = _journal_db(tmp_path)

    res = delete_media_folder(folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l")

    assert not (folder / "Movie.mkv").exists() and (folder / "ghost.nfo").exists()
    details = [str(row["detail"]) for row in spies.journal]
    assert len(details) == 2
    from personalscraper.indexer.destructive_journal import INTENT_PREFIX, PARTIAL_PREFIX

    assert details[0].startswith(INTENT_PREFIX)
    assert details[1].startswith(PARTIAL_PREFIX) and "ghost.nfo" in details[1]
    assert "2 gone, 1 left" in details[1], "the row says what went as well as what was left"
    assert res.outcome is DeleteOutcome.PARTIAL
    assert spies.published == [(folder, "l", db_path)]
    from personalscraper.indexer.destructive_journal import read_page

    # The journal's page serves the partial row as the act (a deletion of the folder), its intent left out.
    total, entries = read_page(db_path, limit=10, offset=0)
    assert (total, [(entry.op, entry.path) for entry in entries]) == (1, [(OP_DELETE, str(folder))])


def test_the_intent_row_is_in_the_journal_before_the_first_unlink(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At the first unlink the journal already holds the intent row: a process killed there leaves it traced."""
    from personalscraper.indexer.destructive_journal import INTENT_PREFIX

    folder = _folder(tmp_path)
    db_path = _journal_db(tmp_path)
    real_unlink = deletion.os.unlink
    at_unlink: list[list[str]] = []

    def watched_unlink(path: str | Path) -> None:
        at_unlink.append([str(row["detail"]) for row in list_recent(db_path)])
        real_unlink(path)

    monkeypatch.setattr(deletion.os, "unlink", watched_unlink)

    delete_media_folder(folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l")

    assert at_unlink, "the folder's file was never unlinked"
    first = at_unlink[0]
    assert len(first) == 1 and first[0].startswith(INTENT_PREFIX)


def test_a_removal_that_fails_before_anything_went_closes_its_intent_failed(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every unlink refused: intent row, then a failed row, FAILED, nothing published."""
    from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX

    folder = _folder(tmp_path)

    def refused(path: str | Path) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(deletion.os, "unlink", refused)
    db_path = _journal_db(tmp_path)

    res = delete_media_folder(folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l")

    assert (folder / "a.nfo").exists()
    details = [str(row["detail"]) for row in spies.journal]
    assert [details[0].startswith(INTENT_PREFIX), details[1].startswith(FAILED_PREFIX)] == [True, True]
    assert res.outcome is DeleteOutcome.FAILED
    assert spies.published == []


def test_a_failed_removal_whose_remains_cannot_be_listed_is_told_partial(
    tmp_path: Path, spies: _Spies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The removal fails and the folder can no longer be listed: what went is unknown, so PARTIAL, never FAILED."""
    from personalscraper.indexer.destructive_journal import PARTIAL_PREFIX

    folder = _folder(tmp_path)
    real_walk = deletion.os.walk
    walks: list[str] = []

    def walk_once(top: str | Path, onerror: Any = None) -> Any:
        walks.append(str(top))
        if len(walks) > 1:
            onerror(PermissionError(13, "Permission denied", str(top)))
            return iter(())
        return real_walk(top, onerror=onerror)

    def refused(path: str | Path) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(deletion.os, "walk", walk_once)
    monkeypatch.setattr(deletion.os, "unlink", refused)
    db_path = _journal_db(tmp_path)

    res = delete_media_folder(folder, db_path=db_path, journal=spies.journal_for(db_path), actor="t", label="l")

    assert res.outcome is DeleteOutcome.PARTIAL
    assert str(spies.journal[-1]["detail"]).startswith(PARTIAL_PREFIX)


def test_the_journal_detail_names_who_deleted_in_no_french_sentence(tmp_path: Path, spies: _Spies) -> None:
    """A deletion asked from the library's page was journaled « Nettoyage disque — … » (row 778)."""
    from personalscraper.indexer.destructive_journal import INTENT_PREFIX

    folder = _folder(tmp_path)
    db_path = _journal_db(tmp_path)

    delete_media_folder(
        folder, db_path=db_path, journal=spies.journal_for(db_path), actor="web:account-1", label="media tmdb/603"
    )

    done, intent = list_recent(db_path)
    assert done["detail"] == "web:account-1: media tmdb/603"
    assert intent["detail"] == f"{INTENT_PREFIX}web:account-1: media tmdb/603"
