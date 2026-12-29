"""Unit tests for :func:`personalscraper.app.supervisor.execution.rescrape_item`.

The run row is the REAL ``cli_run_row`` over a migrated indexer DB in ``tmp_path``: what is
asserted is the ``pipeline_run`` row a failed rescrape leaves behind, not a call on a fake.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from personalscraper.app.history.reads import RunHistory, RunOutcome
from personalscraper.app.library.deletion import TOMBSTONE_REASON
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.execution import rescrape_item
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import RunTrigger
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.i18n import t
from personalscraper.indexer import migrations
from personalscraper.indexer.db import IndexerInvalidPathError, ensure_library_schema
from personalscraper.indexer.deletion import remove_items
from personalscraper.indexer.ghost_items import GHOST_REASON, GhostItem, _retire
from personalscraper.indexer.merge_items import MERGE_REASON
from personalscraper.indexer.outbox._publish import publish_event
from personalscraper.indexer.reidentify import RETIRED_REASON
from personalscraper.indexer.scanner._modes._item_stage import scan_and_stage_dir
from personalscraper.maintenance.rescraper import LibraryRescrapeResult, RescrapeAction
from personalscraper.reports.reason_words import reason_in_words
from personalscraper.reports.reasons import StepReason, StepReasonCode


@contextmanager
def _step_boundary(config: object, settings: object):
    """Stand-in for ``per_step_boundary``: an application context holding only what the rescrape reads."""
    yield SimpleNamespace(event_bus=MagicMock(), provider_registry=MagicMock(), destruction=None)


def _run_rows(db_path: Path) -> list[tuple[str, str, str | None]]:
    """The ``(command, outcome, error)`` of every ``pipeline_run`` row."""
    with sqlite3.connect(db_path) as conn:
        return conn.execute("SELECT command, outcome, error FROM pipeline_run").fetchall()


def test_an_item_that_is_not_found_leaves_its_run_row_as_an_error(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed repair is recorded ``error`` on a self-owned row (CLI / cron), not ``success``."""
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    db_path = test_config.app_db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(db_path)

    code = rescrape_item(
        test_config,
        MagicMock(),
        999_999,
        console=Console(quiet=True),
        run_row=cli_run_row,
        step_boundary=_step_boundary,
    )

    assert code == 1
    assert _run_rows(db_path) == [("library-rescrape-item", "error", "1")]


def _migrated_index(test_config) -> Path:
    """Create the configured indexer DB, migrated, and return its path."""
    db_path = test_config.indexer.db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(db_path)
    ensure_app_schema(test_config.app_db_path)
    return db_path


def test_a_rescrape_records_its_counts_on_the_run_row(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixed / skipped / errors / artwork counters reach the row's recorder."""
    _migrated_index(test_config)
    recorder = MagicMock()

    @contextmanager
    def run_row(config: object, command: str):
        yield recorder

    result = LibraryRescrapeResult(
        rescraped_at="2026",
        disk_filter=None,
        category_filter=None,
        only_filter=None,
        dry_run=False,
        fixed_count=2,
        skipped_count=1,
        error_count=3,
        candidate_count=6,
    )
    why = StepReason(StepReasonCode.SCRAPE_ARTWORK_FAILED, {"name": "Harbour", "errorClass": "Timeout"})
    result.items = [_action([]), _action([why])]
    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", lambda *a, **kw: result)

    code = rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(quiet=True),
        run_row=run_row,
        step_boundary=_step_boundary,
    )

    assert code == 0
    recorder.record_counts.assert_called_once_with(
        {"fixed": 2, "skipped": 1, "errors": 3, "artwork_recovered": 0}, reasons=[why]
    )


def _action(failures: list[StepReason]) -> RescrapeAction:
    """What a rescrape did of one film.

    Args:
        failures: Why it failed.

    Returns:
        It.
    """
    return RescrapeAction(
        path="/lib/Harbour",
        title="Harbour",
        media_type="movie",
        disk="Disk1",
        category="movies",
        actions_taken=[],
        actions_skipped=[],
        errors=[why.code for why in failures],
        tmdb_id="42",
        id_source="nfo",
        match_confidence=None,
        failures=failures,
    )


def _kept_action() -> RescrapeAction:
    """A show whose episode pass left one file as it is."""
    return RescrapeAction(
        path="/disk/Show (2024)",
        title="Show",
        media_type="tvshow",
        disk="Disk1",
        category="tv_shows",
        actions_taken=["episodes_renamed"],
        actions_skipped=[],
        errors=[],
        tmdb_id=None,
        id_source="api_match",
        match_confidence=None,
        episodes_kept=["Saison 01/Show.S01E14.1080p.mkv"],
    )


def test_a_rescrape_names_the_files_its_episode_pass_left_as_they_are(
    test_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file the catalogue has no episode for is named in the run's output, not only counted as fixed."""
    _migrated_index(test_config)

    @contextmanager
    def run_row(config: object, command: str):
        yield MagicMock()

    result = LibraryRescrapeResult(
        rescraped_at="2026",
        disk_filter=None,
        category_filter=None,
        only_filter=None,
        dry_run=False,
        fixed_count=1,
        skipped_count=0,
        error_count=0,
        items=[_kept_action()],
        candidate_count=1,
    )
    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", lambda *a, **kw: result)
    out = io.StringIO()

    code = rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(file=out, width=400),
        run_row=run_row,
        step_boundary=_step_boundary,
    )

    assert code == 0
    assert (
        t(
            "cli_library.analyze.rescrape_episodes_kept",
            title="Show",
            number=1,
            files="Saison 01/Show.S01E14.1080p.mkv",
        )
        in out.getvalue()
    )


def test_an_index_that_cannot_be_opened_returns_1_and_records_an_error(
    test_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DB-open failure is a failed run (exit 1, row ``error``), never a success."""
    db_path = _migrated_index(test_config)
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)

    def refuse(*args: object, **kwargs: object) -> None:
        raise IndexerInvalidPathError(db_path, Path("/Volumes/unreachable"))

    # ``open_db`` is bound at module level in ``execution``: the patch targets that binding.
    monkeypatch.setattr("personalscraper.app.supervisor.execution.open_db", refuse)
    output = io.StringIO()

    code = rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(file=output, width=200, color_system=None),
        run_row=cli_run_row,
        step_boundary=_step_boundary,
    )

    assert code == 1
    assert _run_rows(test_config.app_db_path) == [("library-rescrape-item", "error", "1")]
    # An item that is merely not found leaves the same row: the open-failure label tells the two apart.
    assert t("cli_library.analyze.open_failed_label") in output.getvalue()


def test_an_index_newer_than_the_code_returns_1_untouched(test_config) -> None:
    """A store past the last migration takes the open-failure path (exit 1), not a traceback."""
    db_path = _migrated_index(test_config)
    newer = max(int(p.name.split("_")[0]) for p in Path(migrations.__file__).parent.glob("*.sql")) + 1
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"PRAGMA user_version = {newer}")
    conn.close()

    @contextmanager
    def run_row(config: object, command: str):
        yield MagicMock()

    code = rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(quiet=True),
        run_row=run_row,
        step_boundary=_step_boundary,
    )

    assert code == 1
    with sqlite3.connect(db_path) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == newer
    check.close()


@pytest.mark.parametrize(("env_uid", "journaled"), [("v1rescrape", "v1rescrape"), (None, None)])
def test_a_rescrape_journals_under_the_requests_uid(
    test_config, monkeypatch: pytest.MonkeyPatch, env_uid: str | None, journaled: str | None
) -> None:
    """The worker runs under the request's ``PERSONALSCRAPER_RUN_UID``: the rescrape journals under it, none without."""
    _migrated_index(test_config)
    if env_uid is None:
        monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    else:
        monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", env_uid)
    seen: dict[str, object] = {}

    def fake_rescrape(*args: object, **kwargs: object) -> LibraryRescrapeResult:
        seen.update(kwargs)
        return LibraryRescrapeResult(
            rescraped_at="2026",
            disk_filter=None,
            category_filter=None,
            only_filter=None,
            dry_run=False,
            fixed_count=1,
            skipped_count=0,
            error_count=0,
            candidate_count=1,
        )

    @contextmanager
    def run_row(config: object, command: str):
        yield MagicMock()

    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", fake_rescrape)

    rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(quiet=True),
        run_row=run_row,
        step_boundary=_step_boundary,
    )

    assert seen.get("run_uid", "absent") == journaled


_NFO = (
    '<?xml version="1.0" encoding="UTF-8"?><movie><title>Primer</title><year>2004</year>'
    '<uniqueid type="tmdb" default="true">14337</uniqueid><plot>{plot}</plot></movie>'
)
_FIRST_READ = 1_700_000_000.0
_RESCRAPED_AT = 1_800_000_000.0


def test_a_rescrape_leaves_the_index_showing_what_it_wrote(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The index write is applied and the item's NFO facts re-read when the rescrape ends (row 534, D16).

    The rescrape rewrites the NFO and publishes an ``nfo_write`` through the outbox; nothing drained
    the outbox before the next pipeline run, and the sheet's « Métadonnées rafraîchies » (the NFO's
    mtime as the index last read it) stayed on the earlier read. The real scanner stage and the real
    outbox drain run over a migrated index; only the provider-facing rescrape is replaced by a
    function that does what it does to the folder and the outbox.
    """
    db_path = _migrated_index(test_config)
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    disk = test_config.disks[0]
    folder = disk.path / "cat_movies" / "Primer (2004)"
    folder.mkdir(parents=True)
    (folder / "Primer (2004).mkv").write_bytes(b"\x00")
    nfo = folder / "Primer.nfo"
    nfo.write_text(_NFO.format(plot="First read."), encoding="utf-8")
    os.utime(nfo, (_FIRST_READ, _FIRST_READ))
    with sqlite3.connect(db_path) as conn:
        item_id = scan_and_stage_dir(conn, folder, disk, "movies", "movie")
    assert item_id is not None

    def rescrape(*args: object, **kwargs: object) -> LibraryRescrapeResult:
        nfo.write_text(_NFO.format(plot="Second read."), encoding="utf-8")
        os.utime(nfo, (_RESCRAPED_AT, _RESCRAPED_AT))
        with sqlite3.connect(db_path) as conn:
            disk_row = conn.execute("SELECT id FROM disk WHERE label = ?", (disk.id,)).fetchone()[0]
        publish_event(
            disk_row,
            op="nfo_write",
            payload={
                "rel_path": "cat_movies/Primer (2004)/Primer.nfo",
                "item_kind": "movie",
                "tmdb_id": None,
                "imdb_id": None,
            },
            db_path=db_path,
            source="scraper",
        )
        action = RescrapeAction(
            path=str(folder),
            title="Primer",
            media_type="movie",
            disk=disk.id,
            category="movies",
            actions_taken=["nfo_regenerated"],
            actions_skipped=[],
            errors=[],
            tmdb_id="14337",
            id_source="nfo",
            match_confidence=None,
        )
        return LibraryRescrapeResult(
            rescraped_at="2026",
            disk_filter=None,
            category_filter=None,
            only_filter=None,
            dry_run=False,
            fixed_count=1,
            skipped_count=0,
            error_count=0,
            items=[action],
            candidate_count=1,
        )

    @contextmanager
    def run_row(config: object, command: str):
        yield MagicMock()

    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", rescrape)

    code = rescrape_item(
        test_config, MagicMock(), item_id, console=Console(quiet=True), run_row=run_row, step_boundary=_step_boundary
    )

    assert code == 0
    with sqlite3.connect(db_path) as check:
        pending = check.execute("SELECT COUNT(*) FROM index_outbox WHERE status = 'pending'").fetchone()[0]
        read = check.execute("SELECT date_provider_read, overview FROM media_item WHERE id = ?", (item_id,)).fetchone()
    check.close()
    assert pending == 0, "the rescrape's index write is still waiting for the next pipeline run"
    assert read == (_RESCRAPED_AT, "Second read."), "the index still holds the earlier read of the NFO"


def _held_item(test_config) -> tuple[Path, int, Path]:
    """Index a film of the library, its folder on its disk.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The index, the film's row and its folder.
    """
    db_path = _migrated_index(test_config)
    disk = test_config.disks[0]
    folder = disk.path / "cat_movies" / "Primer (2004)"
    folder.mkdir(parents=True)
    (folder / "Primer (2004).mkv").write_bytes(b"\x00")
    (folder / "Primer.nfo").write_text(_NFO.format(plot="First read."), encoding="utf-8")
    with sqlite3.connect(db_path) as conn:
        item_id = scan_and_stage_dir(conn, folder, disk, "movies", "movie")
        assert item_id is not None
        conn.execute(
            "INSERT OR REPLACE INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
            (item_id, str(folder)),
        )
    return db_path, item_id, folder


def _rescraped(test_config, item_id: int) -> tuple[int, str, str | None, list[dict[str, object]]]:
    """Rescrape a row for real, its run recorded for real.

    Args:
        test_config: The synthetic configuration.
        item_id: The row.

    Returns:
        The exit code, the run's outcome and error, and the steps it recorded.
    """
    code = rescrape_item(
        test_config,
        MagicMock(),
        item_id,
        console=Console(quiet=True),
        run_row=cli_run_row,
        step_boundary=_step_boundary,
    )
    with sqlite3.connect(test_config.app_db_path) as conn:
        [(outcome, error, steps)] = conn.execute("SELECT outcome, error, steps_json FROM pipeline_run").fetchall()
    return code, outcome, error, json.loads(steps) if steps else []


def test_a_medium_deleted_meanwhile_ends_its_rescrape_done_and_says_so(
    test_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deletion of the application took it out while its rescrape waited: nothing failed."""
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    db_path, item_id, _folder = _held_item(test_config)
    remove_items(db_path, [item_id], journal=None, actor="web:1", reason=TOMBSTONE_REASON)

    code, outcome, error, steps = _rescraped(test_config, item_id)

    assert (code, outcome, error) == (0, "success", None)
    [step] = steps
    assert step["reason_codes"] == [{"code": "step.scrape.medium_gone", "params": {"name": "Primer"}}]


def test_a_medium_left_as_it_is_says_why_in_its_run_and_its_output(
    test_config, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused rescrape is no failure: the run succeeds, and names what the recorded id designates."""
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    _db_path, item_id, _folder = _held_item(test_config)
    why = StepReason(StepReasonCode.SCRAPE_IDENTITY_MISMATCH, {"name": "Primer", "fetched": "Brask Harbor (2011)"})
    action = RescrapeAction(
        path="Primer (2004)",
        title="Primer",
        media_type="movie",
        disk="drive_a",
        category="movies",
        actions_taken=[],
        actions_skipped=["id_mismatch"],
        errors=[],
        tmdb_id="14337",
        id_source="nfo",
        match_confidence=None,
        failures=[why],
    )
    result = LibraryRescrapeResult(
        rescraped_at="2026",
        disk_filter=None,
        category_filter=None,
        only_filter=None,
        dry_run=False,
        fixed_count=0,
        skipped_count=1,
        error_count=0,
        items=[action],
        candidate_count=1,
    )
    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", lambda *_a, **_k: result)

    code = rescrape_item(
        test_config, MagicMock(), item_id, console=Console(), run_row=cli_run_row, step_boundary=_step_boundary
    )

    with sqlite3.connect(test_config.app_db_path) as conn:
        [(outcome, steps)] = conn.execute("SELECT outcome, steps_json FROM pipeline_run").fetchall()
    [step] = json.loads(steps)
    assert (code, outcome, step["counts"]["skipped"]) == (0, "success", 1)
    assert step["reason_codes"] == [{"code": why.code.value, "params": why.params}]
    assert reason_in_words(why) in capsys.readouterr().out.replace("\n", " ")


@pytest.mark.parametrize(
    ("lost", "said"),
    [
        ("merged", {"code": "step.scrape.row_replaced", "params": {"name": "Primer"}}),
        ("identified again", {"code": "step.scrape.row_replaced", "params": {"name": "Primer"}}),
        ("folder", {"code": "step.scrape.folder_unreadable", "params": {"name": "Primer"}}),
        ("folder, scanned since", {"code": "step.scrape.folder_removed", "params": {"name": "Primer"}}),
        ("disk", {"code": "step.scrape.folder_unreadable", "params": {"name": "Primer"}}),
        ("never", {"code": "step.scrape.row_unknown", "params": {"id": 2}}),
    ],
)
def test_a_medium_not_deleted_whose_rescrape_finds_nothing_fails_with_its_cause(
    test_config, monkeypatch: pytest.MonkeyPatch, lost: str, said: dict[str, object]
) -> None:
    """A row merged into another, a missing folder, an absent disk, an id nothing bore: none is a deletion."""
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    db_path, item_id, folder = _held_item(test_config)
    if lost == "merged":
        with sqlite3.connect(db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "INSERT INTO deleted_item (kind, original_id, deleted_at, reason, payload_json) VALUES (?, ?, 1, ?, ?)",
                ("item", item_id, MERGE_REASON, json.dumps({"merged_into": 9, "title": "Primer"})),
            )
            conn.execute("DELETE FROM media_item WHERE id = ?", (item_id,))
    elif lost == "identified again":
        remove_items(db_path, [item_id], journal=None, actor="tunnel", reason=RETIRED_REASON)
    elif lost == "folder, scanned since":
        with sqlite3.connect(db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            _retire(conn, GhostItem(item_id, "Primer", "movie", str(folder), GHOST_REASON), 1)
    elif lost == "folder":
        folder.rename(folder.with_name("Elsewhere"))
    elif lost == "disk":
        test_config.disks[0].path.rename(test_config.disks[0].path.with_name("unplugged"))
    else:
        item_id += 1

    code, outcome, error, steps = _rescraped(test_config, item_id)

    assert (code, outcome, error) == (1, "error", "1")
    assert [step["reason_codes"] for step in steps] == [[said]]


def test_a_row_deleted_whose_id_another_medium_took_since_is_not_said_gone(
    test_config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index gives an id again: a tombstone says nothing of the medium that bears it now."""
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    db_path, item_id, folder = _held_item(test_config)
    remove_items(db_path, [item_id], journal=None, actor="web:1", reason=TOMBSTONE_REASON)
    with sqlite3.connect(db_path) as conn:
        again = scan_and_stage_dir(conn, folder, test_config.disks[0], "movies", "movie")
    assert again == item_id
    folder.rename(folder.with_name("Elsewhere"))

    code, outcome, _error, _steps = _rescraped(test_config, item_id)

    assert (code, outcome) == (1, "error")


@pytest.mark.parametrize("asked_from", ["interface", "command line"])
def test_a_rescrape_with_a_missing_image_is_no_success_in_the_history(
    test_config, monkeypatch: pytest.MonkeyPatch, asked_from: str
) -> None:
    """The message said the failure, the history « réussi » over the same run (review of 2026-12-29).

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a rescrape that left an item in error reads as incomplete in the history, its step and its run.
    """
    library_db = _migrated_index(test_config)
    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    result = LibraryRescrapeResult("2026", None, None, None, False, 0, 0, 1, candidate_count=1)
    missing = StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"name": "Harbour", "part": "poster", "cause": "failed"})
    result.items = [_action([missing])]
    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", lambda *a, **kw: result)

    code = rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(quiet=True),
        run_row=(
            cli_run_row
            if asked_from == "command line"
            else worker.request_run_row(RunUid("run-1"), trigger=RunTrigger.WEB)
        ),
        step_boundary=_step_boundary,
    )

    [(uid,)] = sqlite3.connect(test_config.app_db_path).execute("SELECT run_uid FROM pipeline_run").fetchall()
    run = RunHistory(test_config.app_db_path, library_db).run(uid)
    assert run is not None
    [step] = run.steps
    assert (code, run.outcome, step.status, step.error_count) == (0, RunOutcome.INCOMPLETE, "incomplete", 1)


def test_a_rescrape_tells_plex_of_what_it_wrote(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The images it put in place were never read by Plex."""
    _migrated_index(test_config)
    told: list[Path] = []
    monkeypatch.setattr("personalscraper.api.plex.PlexClient.changed", lambda _self, folder: told.append(folder))
    result = LibraryRescrapeResult("2026", None, None, None, False, 1, 0, 0, candidate_count=1)
    result.items = [_kept_action()]
    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", lambda *a, **kw: result)

    @contextmanager
    def run_row(config: object, command: str):
        yield None

    rescrape_item(
        test_config,
        Settings(_env_file=None, plex_url="http://plex.test", plex_token="token"),  # type: ignore[call-arg]
        42,
        console=Console(quiet=True),
        run_row=run_row,
        step_boundary=_step_boundary,
    )

    assert told == [Path("/disk/Show (2024)")]
