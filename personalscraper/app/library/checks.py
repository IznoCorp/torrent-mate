"""The library's checks, one by one: each one's last result, its findings, and one launched alone.

A check is one rule of the verification ``library-validate`` runs on the storage disks. The command keeps what
each check it ran found (:func:`record_results`), under the environment's data directory; this service reads those
results back, names each finding's medium by its provider id, and asks for one check alone as a blank run of the
command: nothing is moved, renamed or deleted by it.
"""

from __future__ import annotations

import json
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppBadRequest, AppNotFound, RefusalCode
from personalscraper.app.library.identity import MediaKind, Provider, ref_key
from personalscraper.app.library.listing import open_reader
from personalscraper.app.supervisor.model import MaintenanceJob
from personalscraper.io_utils import read_json
from personalscraper.logger import get_logger
from personalscraper.verify.checks.base import CheckName

if TYPE_CHECKING:
    from personalscraper.app.maintenance.runs import MaintenanceRuns
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.service import RunAsked
    from personalscraper.indexer.library_view import IndexItem, LibraryIndex
    from personalscraper.verify.library_checks import LibraryValidationResult

log = get_logger("app.library.checks")

#: The command that runs the checks.
_COMMAND: Final = "library-validate"

#: Every check of the library, in the order they are declared.
CHECK_NAMES: Final[tuple[str, ...]] = tuple(name.value for name in CheckName)

#: Under the data directory: one file for each check that ran.
_RESULTS_DIR: Final = "library_checks"


def record_results(
    data_dir: Path, result: LibraryValidationResult, only: frozenset[str] | None, *, unread: int
) -> None:
    """Keep what each check of a whole-library verification found, over what it found before.

    Called for a verification of every disk and category alone: a narrowed one says nothing of the rest.

    Args:
        data_dir: The environment's data directory.
        result: The verification.
        only: The checks it ran; ``None`` for all of them.
        unread: How many disks and folders it could not read.
    """
    folder = data_dir / _RESULTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    checked_at = time.time()
    for name in CHECK_NAMES:
        if only is not None and name not in only:
            continue
        findings = [
            {"path": item.path, "title": item.title, "year": item.year, "kind": item.media_type}
            for item in result.items
            if name in item.errors or name in item.warnings
        ]
        # Written aside then renamed: a read never meets half a file.
        aside = folder / f"{name}.tmp"
        kept = {"checkedAt": checked_at, "unread": unread, "findings": findings}
        aside.write_text(json.dumps(kept), encoding="utf-8")
        aside.replace(folder / f"{name}.json")


@dataclass(frozen=True)
class CheckState:
    """One check as it stands.

    Attributes:
        name: The check.
        checked_at: When it last ran over the whole library, epoch seconds; ``None`` when it never did.
        findings: How many media it found fault with then.
        unread: How many disks and folders that run could not read.
        running: Whether a run of it waits or runs now.
    """

    name: str
    checked_at: float | None
    findings: int
    unread: int
    running: bool


@dataclass(frozen=True)
class CheckFinding:
    """One medium a check found fault with.

    Attributes:
        title: Its title.
        year: Its year, when known.
        kind: ``"movie"`` or ``"show"``.
        ref: The id its sheet is read at; ``None`` for a folder no provider id names.
    """

    title: str
    year: int | None
    kind: MediaKind
    ref: tuple[Provider, str] | None


@dataclass(frozen=True)
class CheckReport:
    """One check with what it found.

    Attributes:
        state: The check.
        findings: The media, by title.
    """

    state: CheckState
    findings: tuple[CheckFinding, ...]


class LibraryChecks:
    """Reads the checks' results and asks for one to run."""

    def __init__(self, *, data_dir: Path, index: LibraryIndex, store: AppStore, maintenance: MaintenanceRuns) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            data_dir: The environment's data directory, where the results are kept.
            index: The library index, which names a folder's medium.
            store: The environment's ``app.db``, the queue's.
            maintenance: What asks a maintenance run.
        """
        self._data_dir = data_dir
        self._index = index
        self._store = store
        self._maintenance = maintenance

    @requires("readMaintenanceChecks")
    def list(self, actor: Actor) -> tuple[CheckState, ...]:
        """Every check with its last result.

        Args:
            actor: Who reads; needs the right to view the system.

        Returns:
            The checks, in their declared order.

        Raises:
            AppForbidden: ``right.missing``.
        """
        running = self._running()
        return tuple(self._state(name, self._kept(name), running) for name in CHECK_NAMES)

    @requires("readMaintenanceCheck")
    def read(self, actor: Actor, name: str) -> CheckReport:
        """One check with the media it found fault with.

        Args:
            actor: Who reads; needs the right to view the system.
            name: The check.

        Returns:
            The report.

        Raises:
            AppForbidden: ``right.missing``.
            AppNotFound: ``maintenance.action_unknown``, no check of that name.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        self._known(name)
        kept = self._kept(name)
        found = [] if kept is None else kept["findings"]
        items = self._items([one["path"] for one in found])
        findings = [self._finding(one, items.get(_folder_key(one["path"]))) for one in found]
        return CheckReport(
            self._state(name, kept, self._running()),
            tuple(sorted(findings, key=lambda one: (one.title.casefold(), one.year or 0))),
        )

    @requires("runMaintenanceAction")
    def run(self, actor: Actor, action: str, name: str, *, dry_run: bool | None) -> RunAsked:
        """Ask one run of one check over the whole library; it changes nothing.

        Args:
            actor: Who asks; needs the right to pilot the pipeline.
            action: The maintenance action asked: a check is run by the verification's alone.
            name: The check.
            dry_run: The mode asked; a check alone is only ever a blank run.

        Returns:
            The queued request.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
            AppBadRequest: ``request.invalid``, a check asked of another action, or asked to fix.
            AppNotFound: ``maintenance.action_unknown``, no check of that name.
            AppConflict: ``maintenance.duplicate``, this check already waits or runs.
        """
        if action != _COMMAND or dry_run is False:
            field = "check" if action != _COMMAND else "dryRun"
            raise AppBadRequest(
                "A check alone is a blank run of the verification.",
                code=RefusalCode.REQUEST_INVALID,
                params={"fields": [field]},
            )
        self._known(name)
        return self._maintenance.run(actor, _COMMAND, dry_run=True, options={"check": name})

    def _known(self, name: str) -> None:
        """Refuse a name that is no check.

        Args:
            name: The name asked about.

        Raises:
            AppNotFound: ``maintenance.action_unknown``.
        """
        if name not in CHECK_NAMES:
            raise AppNotFound("No check carries that name.", code=RefusalCode.MAINTENANCE_ACTION_UNKNOWN)

    def _kept(self, name: str) -> dict[str, Any] | None:
        """The last result kept of a check.

        Args:
            name: The check.

        Returns:
            It; ``None`` when none was kept, or the file cannot be read.
        """
        path = self._data_dir / _RESULTS_DIR / f"{name}.json"
        try:
            return read_json(path)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("library_check_result_unreadable", path=str(path), error=str(exc))
            return None

    def _running(self) -> set[str]:
        """The checks a run waiting or running covers: one asked alone, or the whole verification.

        Returns:
            Their names.
        """
        with self._store.snapshot():
            requests = (*self._store.runs.running(), *self._store.runs.queued())
        covered: set[str] = set()
        for request in requests:
            job = request.asked_job
            if not isinstance(job, MaintenanceJob) or job.action != _COMMAND:
                continue
            options = dict(job.options)
            # A run narrowed to a disk or a category keeps no result, so it is no run of a check.
            if not options:
                covered.update(CHECK_NAMES)
            elif set(options) == {"check"}:
                covered.add(str(options["check"]))
        return covered

    def _state(self, name: str, kept: dict[str, Any] | None, running: set[str]) -> CheckState:
        """One check's state.

        Args:
            name: The check.
            kept: Its last result, if any.
            running: The checks a run covers now.

        Returns:
            The state.
        """
        if kept is None:
            return CheckState(name, None, 0, 0, name in running)
        return CheckState(name, float(kept["checkedAt"]), len(kept["findings"]), int(kept["unread"]), name in running)

    def _items(self, paths: Sequence[str]) -> dict[str, IndexItem]:
        """The indexed media of some folders.

        Args:
            paths: The folders.

        Returns:
            ``{folder key: item}`` for the folders an identified medium holds.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        if not paths:
            return {}
        wanted = {_folder_key(path) for path in paths}
        with open_reader(self._index) as reader:
            return {
                _folder_key(folder): item for folder, item in reader.items_by_folder() if _folder_key(folder) in wanted
            }

    def _finding(self, kept: dict[str, Any], item: IndexItem | None) -> CheckFinding:
        """One kept finding, named by the index where it knows the folder.

        Args:
            kept: The finding as the run kept it.
            item: The folder's medium, if indexed.

        Returns:
            The finding.
        """
        if item is None:
            kind: MediaKind = "show" if kept["kind"] == "tvshow" else "movie"
            return CheckFinding(str(kept["title"]), kept["year"], kind, None)
        ref = item.media_ref()
        return CheckFinding(item.title, item.year, item.kind, None if ref is None else ref_key(ref))


def _folder_key(path: str) -> str:
    """A folder's path as two spellings of it compare: the disks and the index may compose accents differently.

    Args:
        path: The folder.

    Returns:
        The key.
    """
    return unicodedata.normalize("NFC", path)
