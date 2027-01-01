"""Run-row recording for scheduled/manual CLIs (§1 / §5 observability).

Generic over any acquisition or maintenance CLI (follow-detect, grab,
library-index): see ``cli_run_row``.

``follow detect`` and ``grab`` historically wrote NO ``pipeline_run`` row: the
03:00 / 03:20 PM2 crons were invisible everywhere (the Dashboard schedulers
showed « Jamais exécuté » forever) and a manual web grab had no numeric result —
only a raw output tail. ``cli_run_row`` closes both gaps:

* **Self-owned row** (cron / human CLI): when ``PERSONALSCRAPER_RUN_UID`` is NOT
  set, the context manager inserts a ``pipeline_run`` row (``kind='maintenance'``,
  ``command=<cli>``, ``trigger='cron'`` under PM2, else ``'cli'``) and finalizes
  it success/error on exit — the schedulers panel and the acquisition surface
  read it.
* **Externally-owned row** (web runner): when ``PERSONALSCRAPER_RUN_UID`` IS set,
  the web runner already reserved + finalizes the row; the CLI only APPENDS its
  structured numeric result to that same row via ``record_counts``.

Either way, ``record_counts`` persists the §5 « résultat chiffré » (« X nouveaux
détectés, Z récupérés », …) as a ``steps_json`` entry with a ``counts`` mapping —
epoch timestamps, per the pipeline_run invariant.

Fail-soft everywhere: an unreadable indexer DB degrades to no recording, never
a crashed cron.
"""

from __future__ import annotations

import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.acquisition.runner import grab_options_json
from personalscraper.app.composition import build_engine_ports
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from personalscraper.conf.models.config import Config
    from personalscraper.core.run_history_port import RunHistoryPort
    from personalscraper.reports.reasons import StepReason

log = get_logger(__name__)


class CliRunRecorder:
    """Record one acquisition CLI run into ``pipeline_run`` (fail-soft)."""

    def __init__(self, writer: RunHistoryPort | None, run_uid: str, command: str, owns_row: bool) -> None:
        """Initialize the recorder.

        Args:
            writer: The pipeline-run writer, or ``None`` when recording is
                unavailable (no indexer DB) — every method no-ops.
            run_uid: The run identifier (self-generated or the web runner's).
            command: The CLI command name (``'follow-detect'`` / ``'grab'``).
            owns_row: Whether this recorder inserted (and must finalize) the row.
        """
        self._writer = writer
        self.run_uid = run_uid
        self._command = command
        self._owns_row = owns_row
        self._started_at = time.time()
        self._finalized = False

    def record_counts(
        self, counts: dict[str, int], *, wanted_ids: Sequence[int] = (), reasons: Sequence[StepReason] = ()
    ) -> None:
        """Persist the run's structured numeric result (§5 « résultat chiffré »).

        Args:
            counts: Count mapping (e.g. ``{"detectes": 3, "recuperes": 1}``).
            wanted_ids: The wanted rows a detection opened.
            reasons: Why what failed did; none is said by leaving them out.
        """
        if self._writer is None:
            return
        try:
            self._writer.update_step(
                self.run_uid,
                self._command,
                self._started_at,
                time.time(),
                "success",
                counts=counts,
                reason_codes=list(reasons) or None,
                wanted_ids=wanted_ids,
            )
        except Exception as exc:  # noqa: BLE001 — observability must never crash the CLI
            log.warning("acquire_run_counts_failed", run_uid=self.run_uid, error=str(exc))

    def finalize(self, *, error: str | None = None, outcome: str | None = None) -> None:
        """Finalize the self-owned row (no-op for an externally-owned row).

        Args:
            error: The failure description, or ``None`` on success.
            outcome: Force the outcome (``'killed'`` for an interrupt); default ``error`` when
                ``error`` is given, else ``success``.
        """
        if self._writer is None or not self._owns_row or self._finalized:
            return
        self._finalized = True
        try:
            self._writer.finalize(self.run_uid, outcome or ("error" if error else "success"), error=error)
        except Exception as exc:  # noqa: BLE001 — observability must never crash the CLI
            log.warning("acquire_run_finalize_failed", run_uid=self.run_uid, error=str(exc))


@contextmanager
def cli_run_row(
    config: Config, command: str, *, dry_run: bool = False, followed_id: int | None = None
) -> Iterator[CliRunRecorder]:
    """Record this CLI invocation as a ``pipeline_run`` row (see module doc).

    Args:
        config: The loaded config (``app_db_path`` hosts the run table).
        command: The CLI command name (``'follow-detect'`` / ``'grab'``).
        dry_run: Whether the command changes nothing: its row then says so, and is nobody's last pass.
        followed_id: The one follow the command was asked for, written on its row; ``None`` for every follow.

    Yields:
        An :class:`CliRunRecorder` — call ``record_counts`` with the
        run's numeric result; finalization is automatic.
    """
    db_path = config.app_db_path
    external_uid = os.environ.get("PERSONALSCRAPER_RUN_UID")

    writer: RunHistoryPort | None = None
    owns_row = False
    run_uid = external_uid or uuid.uuid4().hex
    # isinstance guard (finding 10.5/C1): a mocked config would stringify to a
    # '<MagicMock …>' filesystem path and leak a junk file — record only when
    # the db path is a real path-like value.
    if isinstance(db_path, (str, Path)):
        try:
            writer = build_engine_ports(config).run_history
            if external_uid is None:
                # PM2 sets PM2_HOME for its children — a scheduled cron app; a
                # human shell has no PM2 env. The web runner path always carries
                # PERSONALSCRAPER_RUN_UID, so it never reaches this branch.
                trigger = "cron" if os.environ.get("PM2_HOME") else "cli"
                writer.insert(
                    run_uid,
                    trigger=trigger,
                    dry_run=dry_run,
                    pid=os.getpid(),
                    kind="maintenance",
                    command=command,
                    options_json=None if followed_id is None else grab_options_json(followed_id),
                    if_absent=True,
                )
                owns_row = True
        except Exception as exc:  # noqa: BLE001 — observability must never crash the CLI
            log.warning("acquire_run_insert_failed", command=command, error=str(exc))
            writer = None

    recorder = CliRunRecorder(writer, run_uid, command, owns_row)
    try:
        yield recorder
    except KeyboardInterrupt:
        # PM2 stops an app with SIGINT: a stopped run is ``killed`` (as ``run_journal`` says), not a failure.
        recorder.finalize(error="KeyboardInterrupt", outcome="killed")
        raise
    except BaseException as exc:
        recorder.finalize(error=str(exc) or type(exc).__name__)
        raise
    recorder.finalize()
