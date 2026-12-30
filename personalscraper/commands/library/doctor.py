"""Health-check Typer command for the library indexer database.

Runs a suite of targeted checks against the indexer SQLite database and
reports results in a Rich table (default) or JSON (``--format json``).
Output format respects the global ``--format`` flag.  Exits 0 when all
checks pass, non-zero otherwise.

Health checks implemented (SH-8 / BD-Y / CL-M):

- **integrity_check** — ``PRAGMA integrity_check`` returns ``ok``.
- **foreign_keys_pragma** — ``PRAGMA foreign_keys`` returns 1 (FK enforcement on).
- **foreign_key_check** — ``PRAGMA foreign_key_check`` returns zero rows (no orphans).
- **schema_version_coherent** — ``schema_version`` table value matches ``user_version``.
- **no_stuck_scan_run** — no ``scan_run`` row stuck in ``status='running'`` for > 1 h.
- **repair_queue_backlog** — ``repair_queue`` pending rows < threshold (default 100).
- **index_outbox_lag** — oldest pending ``index_outbox`` row < threshold seconds old
  (default 3600 s).
- **index_outbox_failed** — no ``index_outbox`` row failed past its retry window
  (a failed row is retried by every drain for 24 h after it was written).
- **filings_unindexed** — no filed or corrected folder has waited more than a day to be fully
  read by the library (:mod:`personalscraper.app.tunnels.filed_index`).
- **merkle_drift** — live-recomputed merkle root matches stored value for all disks
  (zero drifted disks).
- **canonical_provider_populated** — ``canonical_provider`` set on > 50 % of items
  (post Phase 2.6 bootstrap).
- **videos_without_tracks** — no video in place whose tracks nobody could read
  (:mod:`personalscraper.indexer.unread_videos`).
- **phantom_paths** — zero phantom paths (``path`` rows whose resolved absolute path
  is gone from the filesystem, for mounted disks only).
- **whole_videos** — no video cut, damaged, or far shorter than its film (:mod:`personalscraper.indexer.whole_videos`).
  Reads the files the index points at, or every one when asked (``--read-videos``).
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_state import state
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import FINDINGS_EXIT
from personalscraper.i18n import Language, t, t_code, use_language

if TYPE_CHECKING:
    from personalscraper.indexer.whole_videos import Left

# ---------------------------------------------------------------------------
# Check result model
# ---------------------------------------------------------------------------


class CheckStatus(str, Enum):
    """Per-check outcome.

    Attributes:
        OK: Check passed — no issue detected.
        WARN: Soft failure; the operator should be aware but the DB is usable.
        FAIL: Hard failure; the DB may be unusable or data may be lost.
        SKIP: Check was skipped (e.g. table does not exist yet).
    """

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass
class CheckResult:
    """Result of a single health check.

    Attributes:
        name: Short identifier for the check (snake_case).
        status: One of ``ok``, ``warn``, ``fail``, ``skip``.
        message: Human-readable description of the finding.
        detail: Optional diagnostic detail (counts, sample rows, etc.).
        count: How many things the check found, for a reader that words them itself; ``None`` when
            the finding has no count.
        disks: The disks the check could not read, by name.
        unread: Whether what the check reads could not be read at all: nothing was counted.
        files_unread: How many of the files it had to read could not be.
    """

    name: str
    status: CheckStatus
    message: str
    detail: str = ""
    count: int | None = None
    disks: tuple[str, ...] = ()
    unread: bool = False
    files_unread: int = 0

    def as_dict(self) -> dict[str, str]:
        """Serialise to a plain dict for JSON output.

        Returns:
            Dict with ``name``, ``status``, ``message``, ``detail`` keys.
        """
        return {
            "name": self.name,
            "status": self.status.value,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass
class DoctorReport:
    """Aggregate result of the ``library-doctor`` health check run.

    Attributes:
        checks: Ordered list of :class:`CheckResult` objects, one per check.
        elapsed_s: Wall-clock seconds taken to run all checks.
    """

    checks: list[CheckResult] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def overall_status(self) -> CheckStatus:
        """Worst status across all checks (fail > warn > skip > ok).

        Returns:
            The most severe :class:`CheckStatus` found in ``checks``.
        """
        priority = {CheckStatus.FAIL: 3, CheckStatus.WARN: 2, CheckStatus.SKIP: 1, CheckStatus.OK: 0}
        worst = CheckStatus.OK
        for c in self.checks:
            if priority[c.status] > priority[worst]:
                worst = c.status
        return worst

    @property
    def exit_code(self) -> int:
        """Return 0 if overall_status is ok or skip-only, :data:`FINDINGS_EXIT` otherwise.

        Returns:
            0 when all checks pass (or were skipped), :data:`FINDINGS_EXIT` otherwise: the diagnosis
            did not fail, it found something.
        """
        return 0 if self.overall_status in (CheckStatus.OK, CheckStatus.SKIP) else FINDINGS_EXIT

    def for_interface(self) -> dict[str, object]:
        """The report as the interface words it: codes, counts and disks' names, no sentence.

        Returns:
            Dict with the ``checks`` alone, each a name, a status and what it counted; the disks it could not
            read, that it read nothing, and how many files it could not read, when so.
        """
        return {
            "checks": [
                {"check": c.name, "status": c.status.value, "count": c.count}
                | ({"disks": list(c.disks)} if c.disks else {})
                | ({"unread": True} if c.unread else {})
                | ({"filesUnread": c.files_unread} if c.files_unread else {})
                for c in self.checks
            ]
        }

    def as_dict(self) -> dict[str, object]:
        """Serialise to a plain dict for JSON output.

        Returns:
            Dict with ``overall_status``, ``elapsed_s``, and ``checks`` list.
        """
        return {
            "overall_status": self.overall_status.value,
            "elapsed_s": round(self.elapsed_s, 3),
            "checks": [c.as_dict() for c in self.checks],
        }


# ---------------------------------------------------------------------------
# Individual check implementations
# ---------------------------------------------------------------------------


def _check_integrity(conn: sqlite3.Connection) -> CheckResult:
    """Run ``PRAGMA integrity_check`` and verify the result is ``ok``.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when SQLite reports no
        structural errors, ``fail`` otherwise.
    """
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        result = row[0] if row else "unknown"
    except sqlite3.DatabaseError as exc:
        return CheckResult(
            name="integrity_check",
            status=CheckStatus.FAIL,
            message=t("cli_library.doctor.integrity.raised"),
            detail=str(exc),
        )
    if result == "ok":
        return CheckResult(name="integrity_check", status=CheckStatus.OK, message=t("cli_library.doctor.integrity.ok"))
    return CheckResult(
        name="integrity_check",
        status=CheckStatus.FAIL,
        message=t("cli_library.doctor.integrity.not_ok"),
        detail=str(result),
    )


def _check_foreign_keys_pragma(conn: sqlite3.Connection) -> CheckResult:
    """Verify ``PRAGMA foreign_keys`` is 1 (FK enforcement is active).

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when FK enforcement is active,
        ``fail`` otherwise.
    """
    row = conn.execute("PRAGMA foreign_keys").fetchone()
    value = row[0] if row else None
    if value == 1:
        return CheckResult(
            name="foreign_keys_pragma",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.foreign_keys.enforced"),
        )
    return CheckResult(
        name="foreign_keys_pragma",
        status=CheckStatus.FAIL,
        message=t("cli_library.doctor.foreign_keys.disabled"),
        detail=t("cli_library.doctor.foreign_keys.disabled_detail", value=repr(value)),
    )


def _check_fk_orphans(conn: sqlite3.Connection) -> CheckResult:
    """Run ``PRAGMA foreign_key_check`` and verify zero orphan rows.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when zero orphans are found,
        ``fail`` with sample rows otherwise.
    """
    orphans = conn.execute("PRAGMA foreign_key_check").fetchall()
    if not orphans:
        return CheckResult(
            name="foreign_key_check", status=CheckStatus.OK, message=t("cli_library.doctor.fk_orphans.none")
        )
    sample = str(orphans[:5])
    return CheckResult(
        name="foreign_key_check",
        status=CheckStatus.FAIL,
        message=t("cli_library.doctor.fk_orphans.found", number=len(orphans)),
        count=len(orphans),
        detail=t("cli_library.doctor.fk_orphans.found_detail", sample=sample),
    )


def _check_schema_version(conn: sqlite3.Connection) -> CheckResult:
    """Verify ``schema_version`` table value matches ``PRAGMA user_version``.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when values match,
        ``warn`` when the ``schema_version`` table is missing (pre-migration DB),
        ``fail`` when values are present but diverge.
    """
    user_version = conn.execute("PRAGMA user_version").fetchone()[0]
    try:
        row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        sv = row[0] if row and row[0] is not None else 0
    except sqlite3.OperationalError:
        # Table does not exist yet — pre-migration DB is acceptable.
        return CheckResult(
            name="schema_version_coherent",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.schema_version.table_missing"),
            detail=t("cli_library.doctor.schema_version.table_missing_detail", user_version=user_version),
        )
    if sv == user_version:
        return CheckResult(
            name="schema_version_coherent",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.schema_version.matches", version=sv),
        )
    return CheckResult(
        name="schema_version_coherent",
        status=CheckStatus.FAIL,
        message=t("cli_library.doctor.schema_version.diverges"),
        detail=t("cli_library.doctor.schema_version.diverges_detail", schema_version=sv, user_version=user_version),
    )


def _check_no_stuck_scan_run(conn: sqlite3.Connection, stuck_threshold_s: int = 3600) -> CheckResult:
    """Check for scan_run rows stuck in ``status='running'`` for longer than threshold.

    A scan_run row is considered stuck when its ``started_at`` is more than
    ``stuck_threshold_s`` seconds ago and its ``status`` is still ``'running'``
    (i.e. ``finished_at`` is NULL).  This indicates a crashed or orphaned scanner
    process.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        stuck_threshold_s: Seconds after which a running scan is considered stuck.
            Default: 3600 (1 hour).

    Returns:
        :class:`CheckResult` with status ``ok`` when no stuck runs exist,
        ``warn`` otherwise (stuck runs do not corrupt data but block new scans).
    """
    cutoff = int(time.time()) - stuck_threshold_s
    try:
        rows = conn.execute(
            "SELECT id, mode, started_at FROM scan_run WHERE status='running' AND started_at < ?",
            (cutoff,),
        ).fetchall()
    except sqlite3.OperationalError:
        # scan_run table may not exist in an empty/pre-migration DB.
        return CheckResult(
            name="no_stuck_scan_run",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.stuck_scan.table_missing"),
        )
    if not rows:
        return CheckResult(
            name="no_stuck_scan_run", status=CheckStatus.OK, message=t("cli_library.doctor.stuck_scan.none")
        )
    sample = [(r[0], r[1], r[2]) for r in rows[:5]]
    return CheckResult(
        name="no_stuck_scan_run",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.stuck_scan.found", number=len(rows), threshold=stuck_threshold_s),
        count=len(rows),
        detail=t("cli_library.doctor.stuck_scan.found_detail", sample=str(sample)),
    )


def _check_repair_queue_backlog(conn: sqlite3.Connection, threshold: int = 100) -> CheckResult:
    """Check that pending ``repair_queue`` rows are below threshold.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        threshold: Maximum acceptable pending repair rows before warning.
            Default: 100.

    Returns:
        :class:`CheckResult` with status ``ok`` when count < threshold,
        ``warn`` otherwise.
    """
    try:
        row = conn.execute("SELECT COUNT(*) FROM repair_queue WHERE status='pending'").fetchone()
    except sqlite3.OperationalError:
        return CheckResult(
            name="repair_queue_backlog",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.repair_queue.table_missing"),
        )
    count = row[0] if row else 0
    if count < threshold:
        return CheckResult(
            name="repair_queue_backlog",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.repair_queue.ok", number=count, limit=f"< {threshold}"),
        )
    return CheckResult(
        name="repair_queue_backlog",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.repair_queue.backlog", number=count, threshold=threshold),
        count=count,
        detail=t("cli_library.doctor.repair_queue.backlog_detail", number=count),
    )


def _check_index_outbox_lag(conn: sqlite3.Connection, lag_threshold_s: int = 3600) -> CheckResult:
    """Check that the oldest pending ``index_outbox`` row is not too old.

    An old pending row indicates the outbox drainer is stalled or has not
    run recently.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        lag_threshold_s: Maximum age in seconds for the oldest pending row.
            Default: 3600 (1 hour).

    Returns:
        :class:`CheckResult` with status ``ok`` when lag is acceptable,
        ``warn`` when the oldest pending row exceeds the threshold,
        ``ok`` also when there are no pending rows.
    """
    try:
        row = conn.execute("SELECT MIN(created_at) FROM index_outbox WHERE status='pending'").fetchone()
    except sqlite3.OperationalError:
        return CheckResult(
            name="index_outbox_lag",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.index_outbox.table_missing"),
        )
    oldest_ts = row[0] if row else None
    if oldest_ts is None:
        # No pending rows — outbox is draining correctly.
        return CheckResult(
            name="index_outbox_lag",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.index_outbox.empty"),
        )
    age_s = int(time.time()) - oldest_ts
    if age_s < lag_threshold_s:
        return CheckResult(
            name="index_outbox_lag",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.index_outbox.fresh", age=age_s, limit=f"< {lag_threshold_s}"),
        )
    return CheckResult(
        name="index_outbox_lag",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.index_outbox.lagging", age=age_s, threshold=lag_threshold_s),
        detail=t("cli_library.doctor.index_outbox.lagging_detail", created_at=oldest_ts, age=age_s),
    )


def _check_index_outbox_failed(conn: sqlite3.Connection) -> CheckResult:
    """Count the ``index_outbox`` rows whose change is lost.

    Every drain retries a failed row for
    :data:`~personalscraper.indexer.outbox._drain.FAILED_RETRY_WINDOW_S` after it was
    written; past it the row stays failed and its change never reaches the index,
    unless a later row for the same file replaced it (that one lost nothing and is not
    counted; the next drain marks it done). A full ``library-index`` whose walk of the
    row's disk goes to its end retires it (``retire_lost_rows``); the detail names that
    remedy.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when no row failed for good,
        ``warn`` with their count otherwise or when the read fails, ``skip`` when the
        table is missing.
    """
    from personalscraper.indexer.outbox._drain import FAILED_RETRY_WINDOW_S, lost_failed_rows  # noqa: PLC0415

    try:
        lost = lost_failed_rows(conn, int(time.time()))
    except sqlite3.OperationalError as exc:
        # Only « no such table » is a pre-migration store; any other error (a locked
        # store first) is reported as itself, not as a cause it is not.
        if "no such table" in str(exc):
            return CheckResult(
                name="index_outbox_failed",
                status=CheckStatus.SKIP,
                message=t("cli_library.doctor.index_outbox.table_missing"),
            )
        return CheckResult(
            name="index_outbox_failed",
            status=CheckStatus.WARN,
            message=t("cli_library.doctor.index_outbox.failed_unread", error=str(exc)),
            unread=True,
        )
    count = len(lost)
    if not count:
        return CheckResult(
            name="index_outbox_failed",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.index_outbox.failed_none"),
        )
    return CheckResult(
        name="index_outbox_failed",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.index_outbox.failed_for_good", number=count, window=FAILED_RETRY_WINDOW_S),
        count=count,
        detail=t(
            "cli_library.doctor.index_outbox.failed_for_good_detail",
            created_at=min(row.created_at for row in lost),
        ),
    )


def _check_filings_unindexed(data_dir: Path | None) -> CheckResult:
    """Count the filed or corrected folders the library has been owed something of for more than a day.

    The supervisor tries each again by itself; past a day the library page still shows it wrong or not at all.

    Args:
        data_dir: The environment's data directory, which holds the records; ``None`` when none is given.

    Returns:
        :class:`CheckResult` with status ``ok`` when there is none, ``warn`` naming them, ``skip`` without a directory.
    """
    from personalscraper.app.tunnels.filed_index import overdue  # noqa: PLC0415 — keeps --help light

    if data_dir is None:
        return CheckResult(
            name="filings_unindexed", status=CheckStatus.SKIP, message=t("cli_library.doctor.filings.skip")
        )
    waiting = overdue(data_dir, time.time())
    if not waiting:
        return CheckResult(name="filings_unindexed", status=CheckStatus.OK, message=t("cli_library.doctor.filings.ok"))
    return CheckResult(
        name="filings_unindexed",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.filings.found", number=len(waiting)),
        count=len(waiting),
        detail=", ".join(waiting[:10]),
    )


def _check_merkle_drift(
    conn: sqlite3.Connection,
    fs_type_overrides: dict[str, str] | None = None,
) -> CheckResult:
    """Live-recompute merkle roots and verify they match stored values.

    The live recomputation is delegated to
    :func:`~personalscraper.indexer.reconcile.detect_merkle_drift`, which
    buckets each ``mtime_ns`` to the per-disk filesystem-capability granularity
    exactly as the scanner does.  *fs_type_overrides* is threaded through so the
    operator ``DiskConfig.fs_type`` override is honoured here just as on the scan
    path — without it, a coarse-FS disk (exFAT/HFS+) whose stored root is
    bucketed would emit a *false* drift warning after every clean scan.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        fs_type_overrides: Optional ``{DiskConfig.id: fs_type}`` map built from
            config via
            :func:`~personalscraper.indexer.commands._bootstrap.build_fs_type_overrides`.
            ``None`` means pure per-disk auto-detection (matches the scanner for
            the no-override case).

    Returns:
        :class:`CheckResult` with status ``ok`` when all disk merkle roots match,
        ``warn`` when one or more disk(s) have drifted.
    """
    try:
        from personalscraper.indexer.reconcile import detect_merkle_drift  # noqa: PLC0415
    except ImportError as exc:
        return CheckResult(
            name="merkle_drift",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.merkle.unavailable"),
            detail=str(exc),
        )
    try:
        drifted = detect_merkle_drift(conn, fs_type_overrides=fs_type_overrides)
    except sqlite3.OperationalError as exc:
        return CheckResult(
            name="merkle_drift",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.merkle.failed"),
            detail=str(exc),
        )
    if not drifted:
        return CheckResult(name="merkle_drift", status=CheckStatus.OK, message=t("cli_library.doctor.merkle.match"))
    return CheckResult(
        name="merkle_drift",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.merkle.drifted", number=len(drifted)),
        count=len(drifted),
        detail=t("cli_library.doctor.merkle.drifted_detail", disks=str(drifted)),
    )


def _check_canonical_provider_populated(conn: sqlite3.Connection, threshold_pct: float = 50.0) -> CheckResult:
    """Check that ``canonical_provider`` is set on more than ``threshold_pct`` of items.

    After the Phase 2.6 bootstrap (``library-init-canonical``), most items
    should have ``canonical_provider`` populated.  A low percentage indicates
    the bootstrap has not run or the column migration has not been applied.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        threshold_pct: Minimum percentage of items that must have
            ``canonical_provider`` set. Default: 50.0.

    Returns:
        :class:`CheckResult` with status ``ok`` when percentage >= threshold,
        ``warn`` when below threshold,
        ``skip`` when the table or column does not exist yet.
    """
    try:
        row = conn.execute("SELECT COUNT(*) FROM media_item").fetchone()
    except sqlite3.OperationalError:
        return CheckResult(
            name="canonical_provider_populated",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.canonical.table_missing"),
        )
    total = row[0] if row else 0
    if total == 0:
        # Empty library — the check is vacuously satisfied.
        return CheckResult(
            name="canonical_provider_populated",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.canonical.empty"),
        )

    try:
        row = conn.execute("SELECT COUNT(*) FROM media_item WHERE canonical_provider IS NOT NULL").fetchone()
    except sqlite3.OperationalError:
        # Column was added in migration 005 — skip if not present.
        return CheckResult(
            name="canonical_provider_populated",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.canonical.column_missing"),
        )
    populated = row[0] if row else 0
    pct = (populated / total) * 100.0 if total else 0.0
    if pct >= threshold_pct:
        return CheckResult(
            name="canonical_provider_populated",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.canonical.populated", pct=f"{pct:.1f}", populated=populated, total=total),
        )
    return CheckResult(
        name="canonical_provider_populated",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.canonical.low", pct=f"{pct:.1f}"),
        count=total - populated,
        detail=t("cli_library.doctor.canonical.low_detail", populated=populated, total=total, threshold=threshold_pct),
    )


def _check_nfo_missing(conn: sqlite3.Connection) -> CheckResult:
    """Report items flagged as having a missing or incomplete NFO.

    Surfaces the ``nfo_missing`` / ``nfo_incomplete`` ``item_issue`` rows the
    scanner writes when a directory was indexed via the folder-name fallback
    (DESIGN decision #2/#3). NFO-less items are never dropped — they are
    indexed and flagged so the operator can repair them with a targeted
    re-scrape.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``warn`` when one or more items lack a
        valid NFO, ``ok`` when none do, ``skip`` when the ``item_issue`` table
        does not exist yet (pre-migration DB).
    """
    try:
        row = conn.execute(
            "SELECT COUNT(DISTINCT item_id) FROM item_issue WHERE type IN ('nfo_missing','nfo_incomplete')"
        ).fetchone()
    except sqlite3.OperationalError:
        return CheckResult(
            name="nfo_missing",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.nfo.table_missing"),
        )
    count = row[0] if row else 0
    if count == 0:
        return CheckResult(
            name="nfo_missing",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.nfo.ok"),
        )
    return CheckResult(
        name="nfo_missing",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.nfo.missing", number=count),
        count=count,
    )


def _check_videos_without_tracks(conn: sqlite3.Connection) -> CheckResult:
    """Count the videos in place no track of which is known: no quality, no language, no duration on any screen.

    The enrich pass takes each again by itself, up to a bound; the count says the index is not whole.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when there is none, ``warn`` with their count and some of them with
        their cause otherwise, ``skip`` when the tables do not exist yet.
    """
    from personalscraper.indexer.unread_videos import causes_of, count_unread  # noqa: PLC0415

    try:
        unread = count_unread(conn)
        some = causes_of(conn, 10) if unread.total else []
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return CheckResult(
            name="videos_without_tracks", status=CheckStatus.SKIP, message=t("cli_library.doctor.tracks.table_missing")
        )
    if not unread.total:
        return CheckResult(
            name="videos_without_tracks", status=CheckStatus.OK, message=t("cli_library.doctor.tracks.none")
        )
    return CheckResult(
        name="videos_without_tracks",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.tracks.found", number=unread.total, given_up=unread.given_up),
        count=unread.total,
        detail=", ".join(some),
    )


def _check_phantom_paths(conn: sqlite3.Connection) -> CheckResult:
    """Check for phantom paths (path rows whose resolved absolute path is gone).

    Only a disk whose volume verifies is read.  A disk that does not verify is not
    « no phantom path »: its paths were not checked, so the check WARNs naming it
    and is never ``ok`` while one such disk holds paths.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.

    Returns:
        :class:`CheckResult` with status ``ok`` when every disk was read and zero
        phantom paths exist, ``warn`` otherwise.
    """
    try:
        from personalscraper.indexer.reconcile import scan_path_missing  # noqa: PLC0415
    except ImportError as exc:
        return CheckResult(
            name="phantom_paths",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.phantom.unavailable"),
            detail=str(exc),
        )
    try:
        found = scan_path_missing(conn)
    except sqlite3.OperationalError as exc:
        return CheckResult(
            name="phantom_paths",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.phantom.failed"),
            detail=str(exc),
        )
    missing = found.missing
    detail = t("cli_library.doctor.phantom.found_detail", ids=str(missing[:10])) if missing else ""
    if found.unverified_disks:
        unverified = t("cli_library.doctor.phantom.unverified", disks=", ".join(found.unverified_disks))
        if missing:
            unverified = f"{unverified}; {t('cli_library.doctor.phantom.found', number=len(missing))}"
        return CheckResult(
            name="phantom_paths",
            status=CheckStatus.WARN,
            message=unverified,
            detail=detail,
            count=len(missing),
            disks=tuple(found.unverified_disks),
        )
    if not missing:
        return CheckResult(name="phantom_paths", status=CheckStatus.OK, message=t("cli_library.doctor.phantom.none"))
    return CheckResult(
        name="phantom_paths",
        status=CheckStatus.WARN,
        message=t("cli_library.doctor.phantom.found", number=len(missing)),
        count=len(missing),
        detail=detail,
    )


def _check_whole_videos(conn: sqlite3.Connection, read_videos: bool) -> CheckResult:
    """Check for videos that are not whole: cut, damaged, or far shorter than the film they are filed as.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        read_videos: Read every video, and not only those the index points at.

    Returns:
        :class:`CheckResult` with status ``ok`` when there is none, ``warn`` naming every one with what is wrong with it
        otherwise, ``skip`` on a database without the tables.
    """
    from personalscraper.indexer.whole_videos import videos_not_whole  # noqa: PLC0415 — keeps --help light

    try:
        found = videos_not_whole(conn, every=read_videos)
    except sqlite3.OperationalError:
        return CheckResult(
            name="whole_videos", status=CheckStatus.SKIP, message=t("cli_library.doctor.whole_videos.table_missing")
        )
    said = (
        t("cli_library.doctor.whole_videos.found", number=len(found.faults))
        if found.faults
        else t("cli_library.doctor.whole_videos.none")
    )
    if found.unread:
        said += " " + t("cli_library.doctor.whole_videos.unread", number=found.unread)
    if found.away:
        said += " " + t("cli_library.doctor.whole_videos.away", disks=", ".join(found.away))
    if not read_videos:
        said += " " + t("cli_library.doctor.whole_videos.not_all")
    return CheckResult(
        name="whole_videos",
        status=CheckStatus.WARN if found.faults or found.unread or found.away else CheckStatus.OK,
        message=said,
        count=len(found.faults),
        disks=found.away,
        files_unread=found.unread,
        detail="\n".join(
            t(
                "cli_library.doctor.whole_videos.one",
                path=str(path),
                fault=_left_in_words(found.left[path])
                if path in found.left
                else t_code("cli_library.doctor.whole_videos", fault),
            )
            for path, fault in found.faults.items()
        ),
    )


def _left_in_words(left: Left) -> str:
    """Say what is left of an episode.

    Args:
        left: It.

    Returns:
        How long it lasts, of how much when known, and the whole video beside it when there is one.
    """
    seconds = f"{left.seconds:.1f}" if left.seconds < 1 else str(round(left.seconds))
    said = (
        t("cli_library.doctor.whole_videos.seconds_of", seconds=seconds, minutes=round(left.minutes))
        if left.minutes
        else t("cli_library.doctor.whole_videos.seconds", seconds=seconds)
    )
    return (
        said if left.beside is None else t("cli_library.doctor.whole_videos.beside", said=said, file=left.beside.name)
    )


def _check_acquire_quarantine(acquire_db: Path | None) -> CheckResult:
    """Check for quarantined copies of ``acquire.db`` lying beside it (row 696).

    While one stays, the acquire store refuses to open and every deleter refuses: the operator
    moves it aside or restores a backup. Read from the directory alone, nothing opened.

    Args:
        acquire_db: Path of the environment's ``acquire.db``; ``None`` when none is configured.

    Returns:
        :class:`CheckResult` with status ``fail`` naming the quarantine files, or the store's folder
        when it cannot be listed; ``ok`` when there is none, ``skip`` when no acquire store is configured.
    """
    from personalscraper.acquire.store import quarantine_files  # noqa: PLC0415 — keeps --help light

    if acquire_db is None:
        return CheckResult(
            name="acquire_quarantine",
            status=CheckStatus.SKIP,
            message=t("cli_library.doctor.acquire_quarantine.skip"),
        )
    try:
        quarantined = quarantine_files(acquire_db)
    except OSError:
        # A folder that cannot be listed cannot tell whether a quarantine lies in it (row 696, a1 #1).
        return CheckResult(
            name="acquire_quarantine",
            status=CheckStatus.FAIL,
            message=t("cli_library.doctor.acquire_quarantine.unlistable", folder=str(acquire_db.parent)),
        )
    if not quarantined:
        return CheckResult(
            name="acquire_quarantine",
            status=CheckStatus.OK,
            message=t("cli_library.doctor.acquire_quarantine.ok"),
        )
    return CheckResult(
        name="acquire_quarantine",
        status=CheckStatus.FAIL,
        message=t("cli_library.doctor.acquire_quarantine.found", files=", ".join(p.name for p in quarantined)),
        count=len(quarantined),
    )


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


def run_doctor(
    conn: sqlite3.Connection,
    *,
    repair_queue_threshold: int = 100,
    outbox_lag_threshold_s: int = 3600,
    canonical_provider_threshold_pct: float = 50.0,
    stuck_scan_threshold_s: int = 3600,
    fs_type_overrides: dict[str, str] | None = None,
    acquire_db_path: Path | None = None,
    data_dir: Path | None = None,
    read_videos: bool = False,
) -> DoctorReport:
    """Run all health checks and return a :class:`DoctorReport`.

    Args:
        conn: Open :class:`sqlite3.Connection` on the indexer DB.
        repair_queue_threshold: Max acceptable pending repair_queue rows.
        outbox_lag_threshold_s: Max age in seconds for oldest pending outbox row.
        canonical_provider_threshold_pct: Minimum percent of items that must have
            ``canonical_provider`` set.
        stuck_scan_threshold_s: Seconds after which a running scan is stuck.
        fs_type_overrides: Optional ``{DiskConfig.id: fs_type}`` override map
            forwarded to the Merkle-drift check so its live recomputation buckets
            mtimes with the same per-disk capability the scanner used.  ``None``
            means per-disk auto-detection.
        acquire_db_path: The environment's ``acquire.db``, whose quarantined copies the last check
            looks for; ``None`` skips that check.
        data_dir: The environment's data directory, which holds what the library is owed of the filings;
            ``None`` skips that check.
        read_videos: Read every video in place, which takes hours on a large library.

    Returns:
        Populated :class:`DoctorReport` with one :class:`CheckResult` per check.
    """
    start = time.monotonic()
    checks: list[CheckResult] = [
        _check_integrity(conn),
        _check_foreign_keys_pragma(conn),
        _check_fk_orphans(conn),
        _check_schema_version(conn),
        _check_no_stuck_scan_run(conn, stuck_threshold_s=stuck_scan_threshold_s),
        _check_repair_queue_backlog(conn, threshold=repair_queue_threshold),
        _check_index_outbox_lag(conn, lag_threshold_s=outbox_lag_threshold_s),
        _check_index_outbox_failed(conn),
        _check_filings_unindexed(data_dir),
        _check_merkle_drift(conn, fs_type_overrides),
        _check_canonical_provider_populated(conn, threshold_pct=canonical_provider_threshold_pct),
        _check_videos_without_tracks(conn),
        _check_phantom_paths(conn),
        _check_nfo_missing(conn),
        _check_whole_videos(conn, read_videos),
        _check_acquire_quarantine(acquire_db_path),
    ]
    elapsed = time.monotonic() - start
    return DoctorReport(checks=checks, elapsed_s=elapsed)


# ---------------------------------------------------------------------------
# CLI command
# ---------------------------------------------------------------------------


@app.command("library-doctor", help=t("cli_library.doctor.command_help"))
@handle_cli_errors
def library_doctor(
    ctx: typer.Context,
    repair_queue_threshold: int = typer.Option(
        100,
        "--repair-queue-threshold",
        help=t("cli_library.doctor.repair_queue_threshold_help"),
    ),
    outbox_lag_threshold_s: int = typer.Option(
        3600,
        "--outbox-lag-threshold-s",
        help=t("cli_library.doctor.outbox_lag_threshold_help"),
    ),
    canonical_threshold_pct: float = typer.Option(
        50.0,
        "--canonical-threshold-pct",
        help=t("cli_library.doctor.canonical_threshold_help"),
    ),
    stuck_scan_threshold_s: int = typer.Option(
        3600,
        "--stuck-scan-threshold-s",
        help=t("cli_library.doctor.stuck_scan_threshold_help"),
    ),
    read_videos: bool = typer.Option(False, "--read-videos", help=t("cli_library.doctor.read_videos_help")),
    config: Path | None = typer.Option(None, "--config", "-c", help=t("cli_library.doctor.config_help")),
) -> None:
    """Run health checks on the library indexer database.

    Executes a suite of targeted checks covering database integrity, schema
    coherence, scan-run lifecycle, outbox lag, Merkle drift, canonical-provider
    coverage, and phantom paths.  Output format respects the global
    ``--format`` flag (``personalscraper --format json library-doctor``).

    Exit code is 0 when all checks pass (status ok or skip), non-zero when any
    check is WARN or FAIL.

    Examples:
        personalscraper library-doctor
        personalscraper --format json library-doctor
        personalscraper library-doctor --repair-queue-threshold 50
        personalscraper library-doctor --outbox-lag-threshold-s 7200
    """
    import os as _os  # noqa: PLC0415

    from personalscraper.cli_helpers.output import emit, for_interface, print_payload  # noqa: PLC0415
    from personalscraper.conf.loader import load_config  # noqa: PLC0415
    from personalscraper.indexer import migrations as _migrations_pkg  # noqa: PLC0415
    from personalscraper.indexer.commands._bootstrap import build_fs_type_overrides  # noqa: PLC0415
    from personalscraper.indexer.db import apply_migrations, open_db  # noqa: PLC0415

    effective_config: Path | None = config or (ctx.obj.config_override if ctx.obj else None)
    cfg = ctx.obj.config if ctx.obj is not None else load_config(effective_config)

    if cfg.indexer.db_path is None:
        typer.echo(t("cli_library.doctor.db_path_not_configured"), err=True)
        raise typer.Exit(code=1)

    db_path = Path(cfg.indexer.db_path)
    migrations_dir = _os.path.dirname(_migrations_pkg.__file__)

    # Build the per-disk fs-type override map from config (keyed on the STABLE
    # DiskConfig.id == DiskRow.label) so the Merkle-drift check recomputes live
    # roots with the SAME capability the scanner stored them under — avoiding a
    # false drift warning on a coarse-FS (exFAT/HFS+) disk after a clean scan.
    fs_type_overrides = build_fs_type_overrides(cfg.disks)

    event_bus = EventBus()
    conn = open_db(db_path, event_bus=event_bus)
    apply_migrations(conn, Path(migrations_dir))

    # A script parses --format json: its sentences stay English whatever the process language.
    sentences = use_language(Language.EN) if state["format"] == "json" else contextlib.nullcontext()
    try:
        with sentences:
            report = run_doctor(
                conn,
                repair_queue_threshold=repair_queue_threshold,
                outbox_lag_threshold_s=outbox_lag_threshold_s,
                canonical_provider_threshold_pct=canonical_threshold_pct,
                stuck_scan_threshold_s=stuck_scan_threshold_s,
                fs_type_overrides=fs_type_overrides,
                acquire_db_path=cfg.acquire.db_path,
                data_dir=cfg.paths.data_dir,
                read_videos=read_videos,
            )
    finally:
        conn.close()

    emit(
        report.as_dict(),
        rich_renderer=lambda: print_payload(report.for_interface()) if for_interface() else _print_table(report),
    )

    raise typer.Exit(code=report.exit_code)


def _print_table(report: DoctorReport) -> None:
    """Render the doctor report as a Rich table to the terminal.

    Rows are colour-coded:

    - Green (``[green]``) for ``ok``
    - Yellow (``[yellow]``) for ``warn`` and ``skip``
    - Red (``[red]``) for ``fail``

    Args:
        report: The :class:`DoctorReport` to render.
    """
    from rich.table import Table  # noqa: PLC0415

    console = state["console"]

    _STATUS_COLORS = {
        CheckStatus.OK: "green",
        CheckStatus.WARN: "yellow",
        CheckStatus.FAIL: "red",
        CheckStatus.SKIP: "yellow",
    }
    _STATUS_LABELS = {
        CheckStatus.OK: t("cli_library.doctor.status_ok"),
        CheckStatus.WARN: t("cli_library.doctor.status_warn"),
        CheckStatus.FAIL: t("cli_library.doctor.status_fail"),
        CheckStatus.SKIP: t("cli_library.doctor.status_skip"),
    }

    table = Table(title=t("cli_library.doctor.table_title"), show_header=True, header_style="bold")
    table.add_column(t("cli_library.doctor.column_check"), style="bold", no_wrap=True)
    table.add_column(t("cli_library.doctor.column_status"), justify="center", no_wrap=True)
    table.add_column(t("cli_library.doctor.column_message"))
    table.add_column(t("cli_library.doctor.column_detail"), overflow="fold")

    for c in report.checks:
        color = _STATUS_COLORS[c.status]
        label = _STATUS_LABELS[c.status]
        table.add_row(
            c.name,
            f"[{color}]{label}[/{color}]",
            c.message,
            c.detail,
        )

    console.print(table)
    overall = report.overall_status
    color = _STATUS_COLORS[overall]
    label = _STATUS_LABELS[overall]
    console.print(
        "\n"
        + t(
            "cli_library.doctor.overall",
            status=f"[{color}]{label}[/{color}]",
            checks=len(report.checks),
            elapsed=f"{report.elapsed_s:.3f}",
        )
    )
