"""Core port for the run history: the writes the engine makes to ``pipeline_run`` (k9 P17a, DESIGN § 2.6).

The pipeline, the maintenance runners and the CLI steps live BELOW the application layer and must not
import it. They receive a run-history WRITER through this structural port instead; the concrete
:class:`~personalscraper.pipeline_history.PipelineRunWriter` satisfies it by shape, and the composition
root (or, for a process that builds none, the ``Config``'s ``app.db`` path) hands it over.

Every write is **fail-soft by contract**: an implementation never raises to its caller (a history-write
error must never abort a run). The two reads of a supervisor settling a silent worker are the exception
and say so: a locked or broken store is retried, never taken for a missing row.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Final, Protocol

from personalscraper.reports.reasons import StepReason


class RunHistoryUnavailable(Exception):
    """``app.db`` cannot be read for the run history: absent, locked past the timeout, corrupt or unmigrated.

    Its ``__cause__`` is the ``sqlite3.Error`` when there is one.
    """


class RunErrorCode(StrEnum):
    """Why a run failed when the engine itself says so: a closed set the interface words.

    It is the contract's ``RunDetail.errorCode``.

    An exception's text and a child's output tail are not codes: they stay in ``error`` verbatim.
    Each code travels with its facts (``error_params``), so the interface words them in the
    reader's language. ``NFO_NO_ID`` is a tunnel's Plex check refused for want of an id in the filed
    folder's NFO (``folder``).

    The tunnel's other refusals, each raised by the rung's kernel with its facts: ``NO_FILED_FOLDER``,
    ``NO_TORRENT_CLIENT``, ``NO_MEDIUM`` (none), ``TORRENT_NOT_COMPLETED`` (``hash``), ``INGEST_REFUSED``
    (``kind``, ``reason``), ``SORT_REFUSED`` (``status``, ``detail``), ``CLEAN_FAILED`` and
    ``ENFORCE_FAILED`` (``problems``), ``SCRAPE_FAILED`` (``error``), ``PROVIDER_KEY_REFUSED`` (``provider``:
    every provider of the scrape's chain answered 401 or 403, said so instead of its own text),
    ``LIBRARY_FOLDER_TAKEN`` (``folder``: a filed medium scraped in place would take the name of another library
    folder, and the two are never merged), ``QUESTION_UNWRITTEN`` (none: the identity needs a person's choice and
    the question could not be written, so nobody would be asked), ``FOLDER_LOST`` (``folder``: a step was cut short
    and the staged folder is no longer at its name, nothing proving where it is), ``NOT_A_MEDIUM`` (``name``,
    ``directory``, ``movies``, ``shows``: neither a film nor a show, left where it is), ``VERIFY_BLOCKED`` and
    ``VERIFY_BLOCKED_AT_DISPATCH``
    (``status``, ``checks``), ``DISPATCH_REFUSED`` (``action``, ``reason``, and ``refusal``: ``outside_sandbox`` when
    a sandbox's guard refused the destination).

    A job the worker runs in its own process: ``JOB_FAILED`` when its body answered a failing exit code
    (``code``), ``CONFIG_INVALID`` when the providers' configuration refused to load, ``ENGINE_ERROR`` for
    any other exception (``kind``, its class), ``HEALTH_ANOMALIES`` when the health check found something
    (``count``, and whichever of ``services``, ``disks``, ``log_errors``, ``log_unreadable``,
    ``media_owed``, ``plex_gone`` it found). The
    exception's text and the anomaly lines stay in ``error``, which the interface shows as a detail.

    ``COHERENCE_CHECKED`` is no failure: the nightly check of what the screens say puts it on every run it
    ends (``count``, ``client_unread`` when the torrent client did not answer, and per rule found its count
    and ``<rule>_titles``), whether the run closed ``success``, ``warned`` or ``incomplete``.

    An acquisition pass that ends its job without an exception names why (none carries a fact):
    ``SEARCH_INCONCLUSIVE`` when the search could verify no item (the trackers did not answer: an outage
    is no absence), ``FOLLOW_NOT_ACTIVE`` when the follow the job names does not exist (one paused or
    removed while the job waited leaves nothing to do, and the job succeeds),
    ``RELEASE_GONE`` when the release a person picked is no longer offered, ``RELEASE_NOT_TAKEN`` when it
    was not taken for another reason, ``RELEASE_ALREADY_CHOSEN`` when another release was taken for the same
    request since the person picked; a pass that grabs with no torrent client is ``NO_TORRENT_CLIENT``.

    A pass refused before it ran names its obstacle: ``TORRENT_CATEGORY_MISSING``, the torrent client has no
    category for this instance (``category``); ``TORRENT_CATEGORY_MISPLACED``, the category files outside the
    instance's download folder (``category``); ``TORRENT_CLIENT_UNREAD``, the client did not answer when asked for its
    categories; ``LIBRARY_UNREAD``, the library could not be read, so what it owns already is not known.
    """

    QUEUE_TIMEOUT = "queue_timeout"
    REQUEUE_TIMEOUT = "requeue_timeout"
    STEP_TIMEOUT = "step_timeout"
    NFO_NO_ID = "nfo_no_id"
    NO_FILED_FOLDER = "no_filed_folder"
    NO_TORRENT_CLIENT = "no_torrent_client"
    TORRENT_NOT_COMPLETED = "torrent_not_completed"
    INGEST_REFUSED = "ingest_refused"
    SORT_REFUSED = "sort_refused"
    CLEAN_FAILED = "clean_failed"
    SCRAPE_FAILED = "scrape_failed"
    PROVIDER_KEY_REFUSED = "provider_key_refused"
    LIBRARY_FOLDER_TAKEN = "library_folder_taken"
    QUESTION_UNWRITTEN = "question_unwritten"
    FOLDER_LOST = "folder_lost"
    NOT_A_MEDIUM = "not_a_medium"
    ENFORCE_FAILED = "enforce_failed"
    VERIFY_BLOCKED = "verify_blocked"
    VERIFY_BLOCKED_AT_DISPATCH = "verify_blocked_at_dispatch"
    DISPATCH_REFUSED = "dispatch_refused"
    NO_MEDIUM = "no_medium"
    JOB_FAILED = "job_failed"
    CONFIG_INVALID = "config_invalid"
    ENGINE_ERROR = "engine_error"
    HEALTH_ANOMALIES = "health_anomalies"
    SEARCH_INCONCLUSIVE = "search_inconclusive"
    FOLLOW_NOT_ACTIVE = "follow_not_active"
    RELEASE_GONE = "release_gone"
    RELEASE_NOT_TAKEN = "release_not_taken"
    RELEASE_ALREADY_CHOSEN = "release_already_chosen"
    TORRENT_CATEGORY_MISSING = "torrent_category_missing"
    TORRENT_CATEGORY_MISPLACED = "torrent_category_misplaced"
    TORRENT_CLIENT_UNREAD = "torrent_client_unread"
    LIBRARY_UNREAD = "library_unread"
    COHERENCE_CHECKED = "coherence_checked"


#: The exit code by which a command says it ended without failing and without doing all it was asked:
#: a scan that left a requested disk unread, a repair that deferred items. Such a run is ``incomplete``.
INCOMPLETE_EXIT = 4

#: The exit code by which a check says it ran to its end and found something to look at. The run is
#: ``warned``: it did not fail, and it does not read as if all were well.
FINDINGS_EXIT = 5


#: How a run, and a step of it, are recorded when they went to their end.
RUN_SUCCESS: Final = "success"

#: How one that went to its end without doing all it was asked is said.
_INCOMPLETE: Final = "incomplete"


def ended_as(recorded: str | None, errors: int | None) -> str | None:
    """How a step, or a run, ended, once the items it counted in error are heard.

    A batch step that did not crash is recorded ``success`` whatever became of its items: read as it stands, it would
    say « done » over « 1 in error ». Told at the reading, the runs recorded before say it too, and nothing the
    supervisor settles a request on, nor any exit code, changes.

    Args:
        recorded: What the row holds.
        errors: How many items were counted in error; ``None`` for none counted.

    Returns:
        ``incomplete`` for a success with items in error, else what is recorded.
    """
    return _INCOMPLETE if recorded == RUN_SUCCESS and errors else recorded


class RunHistoryPort(Protocol):
    """The writes (and the two raising reads) of a run's row in ``pipeline_run``."""

    def insert(
        self,
        run_uid: str,
        trigger: str,
        dry_run: bool,
        pid: int,
        kind: str = "pipeline",
        command: str | None = None,
        options_json: str | None = None,
        if_absent: bool = False,
    ) -> None:
        """Insert a row with ``outcome="running"``; a row already there is kept when *if_absent*."""
        ...

    def insert_settled(
        self,
        run_uid: str,
        *,
        trigger: str,
        started_at: float,
        ended_at: float,
        outcome: str,
        steps: list[dict[str, object]],
        command: str,
        options_json: str,
        error: str | None = None,
        error_code: RunErrorCode | None = None,
        error_params: Mapping[str, str | int] | None = None,
    ) -> bool:
        """Insert a pipeline run already ended, in one statement; ``False`` when it was refused."""
        ...

    def update_pid(self, run_uid: str, pid: int) -> None:
        """Set the ``pid`` of an existing row."""
        ...

    def update_step(
        self,
        run_uid: str,
        step_name: str,
        started_at: float,
        ended_at: float,
        status: str,
        *,
        success_count: int | None = None,
        skip_count: int | None = None,
        error_count: int | None = None,
        unmatched_count: int | None = None,
        counts: dict[str, int] | None = None,
        reason_codes: list[StepReason] | None = None,
        wanted_ids: Sequence[int] | None = None,
    ) -> None:
        """Append a step's timing, counts, reason codes and opened wanted rows to the row's ``steps_json``."""
        ...

    def finalize(
        self,
        run_uid: str,
        outcome: str,
        error: str | None = None,
        output_tail: str | None = None,
        *,
        error_code: RunErrorCode | None = None,
        error_params: Mapping[str, str | int] | None = None,
    ) -> None:
        """Set ``ended_at`` and the outcome of a row, with the code and facts of a failure the engine composed."""
        ...

    def close_abandoned(
        self,
        run_uid: str,
        outcome: str,
        *,
        at_last_sign: bool = False,
        error: str | None = None,
    ) -> bool:
        """Close the row of a run whose process died; ``True`` when this call closed it."""
        ...

    def running_runs(self) -> list[tuple[str, int | None]]:
        """Read every row still ``running`` with its pid; raises :class:`RunHistoryUnavailable` when unreadable."""
        ...

    def outcome(self, run_uid: str) -> str | None:
        """Read one row's outcome (``None`` when no row); raises :class:`RunHistoryUnavailable` when unreadable."""
        ...


__all__ = ["RunErrorCode", "RunHistoryPort", "RunHistoryUnavailable"]
