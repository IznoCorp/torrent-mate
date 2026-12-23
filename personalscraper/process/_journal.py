"""The destructive journal around each destroying call of the clean and cleanup steps (R-5).

Every call in ``process/`` that deletes or overwrites a staged file writes its intent row BEFORE the act,
then the act's own row once done, or a :data:`~personalscraper.indexer.destructive_journal.FAILED_PREFIX`
row when it raised: the prefixes the dispatch uses (torrent-mate#1397). An intent no row closes is an
act the process stopped in the middle of.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from personalscraper.core.destruction_port import DestructionPort
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX


def journaled[T](journal: DestructionPort, *, op: str, path: Path, actor: str, detail: str, act: Callable[[], T]) -> T:
    """Run one destroying act between its intent row and its closing row.

    Args:
        journal: The destructive journal.
        op: The operation kind (``delete``, ``overwrite``).
        path: What the act destroys, or writes over.
        actor: The step acting (``clean``, ``cleanup``).
        detail: What the act is, the same words on every row.
        act: The destroying call.

    Returns:
        What ``act`` returns.

    Raises:
        Exception: Whatever ``act`` raised, after its ``failed`` row.
    """
    journal.record(op=op, path=path, actor=actor, detail=f"{INTENT_PREFIX}{detail}")
    try:
        outcome = act()
    except BaseException:
        journal.record(op=op, path=path, actor=actor, detail=f"{FAILED_PREFIX}{detail}")
        raise
    journal.record(op=op, path=path, actor=actor, detail=detail)
    return outcome
