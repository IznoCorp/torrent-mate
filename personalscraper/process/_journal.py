"""The destructive journal around each destroying call of the clean and cleanup steps (R-5).

Every call in ``process/`` that deletes or overwrites a staged file writes its intent row BEFORE the act,
then the act's own row once done, a :data:`~personalscraper.indexer.destructive_journal.FAILED_PREFIX`
row when it raised or destroyed nothing, or a :data:`~personalscraper.indexer.destructive_journal.PARTIAL_PREFIX`
row when it stopped part-way: the prefixes the dispatch and the deletions use. An intent no row closes is
an act the process stopped in the middle of.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from personalscraper.core.destruction_port import DestructionPort
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, PARTIAL_PREFIX


class JournalUnreachable(OSError):
    """The journal does not answer: the act it must trace is not done (R-5)."""


def journaled[T](
    journal: DestructionPort,
    *,
    op: str,
    path: Path,
    actor: str,
    detail: str,
    act: Callable[[], T],
    failure: Callable[[T], tuple[str, str] | None] | None = None,
) -> T:
    """Run one destroying act between its intent row and its closing row.

    Args:
        journal: The destructive journal.
        op: The operation kind (``delete``, ``overwrite``).
        path: What the act destroys, or writes over.
        actor: The step acting (``clean``, ``cleanup``).
        detail: What the act is, the same words on every row.
        act: The destroying call.
        failure: Reads what ``act`` returned: the closing prefix and the words of what it left undone, or
            ``None`` when it is done. An act left undone closes its intent with that prefix and those words.

    Returns:
        What ``act`` returns.

    Raises:
        JournalUnreachable: The journal does not answer; nothing is recorded and ``act`` is not called.
        Exception: Whatever ``act`` raised, after its ``failed`` row.
    """
    if not journal.reachable():
        raise JournalUnreachable("the destructive journal does not answer")
    journal.record(op=op, path=path, actor=actor, detail=f"{INTENT_PREFIX}{detail}")
    try:
        outcome = act()
    except BaseException:
        journal.record(op=op, path=path, actor=actor, detail=f"{FAILED_PREFIX}{detail}")
        raise
    undone = failure(outcome) if failure is not None else None
    closing = detail if undone is None else f"{undone[0]}{detail}: {undone[1]}"
    journal.record(op=op, path=path, actor=actor, detail=closing)
    return outcome


def merge_failure(source: Path) -> Callable[[tuple[int, int]], tuple[str, str] | None]:
    """Read a folder merge's ``(moved, failed)``: a merge that left items in ``source`` is not done.

    ``_merge_dirs`` moves what it can and leaves each item it cannot move in ``source``; the words name
    both, so the journal says what reached the target and what stayed. A merge that moved something
    closes ``partial`` (a moved item may have replaced the target's copy), one that moved nothing
    closes ``failed`` (nothing was destroyed).

    Args:
        source: The folder merged away, listed now, before the merge.

    Returns:
        The ``failure`` reader of :func:`journaled` for that merge.
    """
    listed = _files(source)

    def undone(outcome: tuple[int, int]) -> tuple[str, str] | None:
        """Name what moved and what stayed, or ``None`` when nothing failed.

        Args:
            outcome: The merge's ``(moved, failed)``.

        Returns:
            The closing prefix and the words of the row, or ``None``.
        """
        if not outcome[1]:
            return None
        stayed = _files(source)
        moved = listed - stayed
        prefix = PARTIAL_PREFIX if moved else FAILED_PREFIX
        return prefix, f"moved {', '.join(sorted(moved))}; stayed {', '.join(sorted(stayed))}"

    return undone


def _files(folder: Path) -> set[str]:
    """List a folder's files by their path inside it.

    Args:
        folder: The folder.

    Returns:
        Each file's POSIX path relative to ``folder``; empty when the folder is gone.
    """
    return {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}
