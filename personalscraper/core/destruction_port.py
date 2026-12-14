"""Core port for the destructive journal: the append the engine makes before and after it destroys (k9 P17a).

The dispatch, the disk cleaner, the verifier and the maintenance actions record what they overwrite,
delete, move or refresh through this structural port; the concrete
:class:`~personalscraper.indexer.destructive_journal.AppDestructionJournal` satisfies it by shape and
appends to ``destructive_op`` in the environment's ``app.db``.

The append is **best-effort by contract**: a journal failure must never break the destruction it
records. The reprise's carried write is the exception (it must know what it wrote) and is not part of
the port.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class DestructionPort(Protocol):
    """What the engine appends to the destructive journal."""

    def record(
        self,
        *,
        op: str,
        path: Path | str,
        actor: str,
        detail: str | None = None,
        run_uid: str | None = None,
    ) -> None:
        """Append one row; never raises."""
        ...

    def reachable(self) -> bool:
        """Say whether the journal answers, asked BEFORE an irreversible act that it must trace."""
        ...


__all__ = ["DestructionPort"]
