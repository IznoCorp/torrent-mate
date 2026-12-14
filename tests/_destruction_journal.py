"""Test double — a destructive journal that keeps what it is told (k9 P17a).

The engine receives a :class:`~personalscraper.core.destruction_port.DestructionPort` from its composition
root. A test that does not read ``app.db`` hands it this recorder, and reads ``rows`` when it asserts the trace.
"""

from __future__ import annotations

from pathlib import Path


class RecordingJournal:
    """A :class:`~personalscraper.core.destruction_port.DestructionPort` that appends to a list.

    Attributes:
        rows: Each recorded line, as the keyword arguments of ``record``.
        answers: What ``reachable`` says.
    """

    def __init__(self, *, reachable: bool = True) -> None:
        """Start with no line.

        Args:
            reachable: What :meth:`reachable` answers.
        """
        self.rows: list[dict[str, object]] = []
        self.answers = reachable

    def record(
        self,
        *,
        op: str,
        path: Path | str,
        actor: str,
        detail: str | None = None,
        run_uid: str | None = None,
    ) -> None:
        """Keep one line.

        Args:
            op: The operation.
            path: What it acted on.
            actor: Who did it.
            detail: Its context.
            run_uid: The run it belongs to.
        """
        self.rows.append({"op": op, "path": str(path), "actor": actor, "detail": detail, "run_uid": run_uid})

    def reachable(self) -> bool:
        """Say whether the journal answers.

        Returns:
            The value given at construction.
        """
        return self.answers
