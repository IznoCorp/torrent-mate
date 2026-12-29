"""Core port for the scrape decisions: the writes the scraper makes to ``scrape_decision`` (k9 P17a).

The scraper and the pipeline's tunnels live BELOW the application layer. They record a match they need
the operator to settle, or one they settled alone, through this structural port; the concrete
:class:`~personalscraper.scraper.decision_writer.DecisionWriter` satisfies it by shape and writes the
environment's ``app.db``.

These four writes are **fail-soft by contract**: they log a failure and never raise, so a decision-write
error can never abort a run. The operator's verdicts (resolve, dismiss, reopen…) belong to the
application's tunnel and are not part of the port.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol


class DecisionPort(Protocol):
    """What the scraper writes to the decision queue."""

    def upsert(
        self,
        staging_path: Path | str,
        media_kind: str,
        extracted_title: str,
        extracted_year: int | None,
        trigger: str,
        candidates_json: str,
        run_uid: str | None,
        reopen: bool = False,
    ) -> int | None:
        """File a pending decision for a folder, or refresh the one already pending; its id, ``None`` on failure."""
        ...

    def mark_superseded_orphans(self) -> None:
        """Mark the pending decisions whose staging folder no longer exists."""
        ...

    def record_engine_match(
        self,
        staging_path: Path | str,
        media_kind: str,
        extracted_title: str,
        extracted_year: int | None,
        candidates_json: str,
        provider: str,
        provider_id: int,
        run_uid: str | None,
    ) -> int | None:
        """Record an identification the engine made alone: a ``resolved`` row settled by ``engine``."""
        ...

    def follow(self, old_path: Path | str, new_path: Path | str) -> None:
        """Re-point the decisions of a folder that was renamed."""
        ...


#: What a decision's folder reads once its medium was deleted: ``released:<decision>:<epoch>:<folder>``.
_RELEASED: Final = "released:"


@dataclass(frozen=True, slots=True)
class ReleasedFolder:
    """The library folder a decision settled, which it no longer holds: its medium was deleted.

    Kept in the decision's own row in place of the folder, it names no folder of the disk, so the folder is free for
    the decision of a medium filed there since, and the history still says where the former one was.

    Attributes:
        decision_id: The decision.
        at: When the decision last moved, epoch seconds: its journeys are those opened by then.
        folder: The folder.
    """

    decision_id: int
    at: float
    folder: str

    def __str__(self) -> str:
        """As the row keeps it.

        Returns:
            It, unique to the decision.
        """
        return f"{_RELEASED}{self.decision_id}:{self.at!r}:{self.folder}"

    @classmethod
    def read(cls, kept: str) -> ReleasedFolder | None:
        """Read what a row keeps.

        Args:
            kept: The row's folder.

        Returns:
            The folder released; ``None`` for one the decision holds.
        """
        if not kept.startswith(_RELEASED):
            return None
        decision_id, at, folder = kept.removeprefix(_RELEASED).split(":", 2)
        return cls(int(decision_id), float(at), folder)


__all__ = ["DecisionPort", "ReleasedFolder"]
