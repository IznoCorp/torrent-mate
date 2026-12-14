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

from pathlib import Path
from typing import Protocol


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


__all__ = ["DecisionPort"]
