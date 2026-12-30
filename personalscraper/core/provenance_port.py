"""Core port for the advisory acquisition-provenance registry (feature ``provenance``).

The pipeline steps (ingest / sort / dispatch) live BELOW the acquire lobe in the
layering and must not import ``acquire/`` (same rule as
:class:`~personalscraper.core.delete_permit.SeedObligationChecker`). They receive a
provenance WRITER through this structural port instead — the concrete
``personalscraper.acquire._provenance_store._ProvenanceSubStore`` satisfies it by
shape, injected at the composition root.

Every method is **advisory / best-effort by contract**: an implementation must never
raise to its caller (a provenance write must never fail a pipeline step), and a call
for a folder that holds nothing tracked is a silent no-op. Consumers still
guard the call defensively so a non-conforming writer can never break the step.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef


class StagingProvenanceWriter(Protocol):
    """The provenance writes a pipeline step performs on the staging journey."""

    def set_ingest(self, info_hash: str, *, ingest_path: str, ingested_at: int, run_uid: str | None = None) -> None:
        """Record the staging folder created for *info_hash* at ingest, a torrent added by hand included.

        ``run_uid`` (F3) is the ingesting run's ``pipeline_run.run_uid`` (hex), or None.
        """
        ...

    def kinds_under(self, folder: str) -> frozenset[str]:
        """Return the grab ``kind`` of every open tracked item at or under *folder*.

        The sort files a follow-driven grab by the kind
        its grab recorded (``movie`` / ``episode`` / ``season``) instead of guessing it
        from the release name. Empty for an untracked item; fail-soft (never raises).
        """
        ...

    def refs_under(self, folder: str) -> frozenset[MediaRef]:
        """Return the works the open tracked items at or under *folder* are known to be.

        The sort reads it so that two works of one title, told apart by no name, never share a staged folder. Empty
        when none is known; fail-soft (never raises).
        """
        ...

    def move_path(self, old_path: str, new_path: str) -> None:
        """Re-point the tracked SUBTREE at old_path onto new_path (a directory move).

        Every tracked item at *old_path* **or under it** now lives at *new_path* — the
        pipeline nests a TV release under its show folder and renames the ancestor, so an
        equality-only re-point loses the item. Resolves by path, writes by info-hash.
        """
        ...

    def record_part(self, old_path: str, new_path: str) -> None:
        """Record that the staged folder *new_path* took a part of *old_path*, which still holds the rest."""
        ...

    def set_scrape_run(self, staging_path: str, *, run_uid: str | None, scraped_at: int) -> None:
        """Record the scrape stage for everything the folder at *staging_path* holds (F3).

        Advances each row to ``status='scraped'`` + ``scraped_at``, stamps the scraping run,
        and re-points ``current_path`` onto the scraped folder (which is where the item now
        lives once the release directory has been flattened away). No-op when the folder
        holds nothing tracked. Advisory: never raises.
        """
        ...

    def set_scraped_ref(self, staging_path: str, ref: MediaRef) -> None:
        """Record which medium the folder at *staging_path* holds, when a person said so.

        Beside the medium its torrents were grabbed for, never over it: that one names the acquisition.
        No-op when the folder holds nothing tracked. Advisory: never raises.
        """
        ...

    def record_dispatch_by_path(
        self,
        staging_path: str,
        *,
        dispatch_path: str,
        dispatched_at: int,
        run_uid: str | None = None,
        hashes: list[str] | None = None,
    ) -> None:
        """Record the dispatch of every tracked item the folder at *staging_path* holds.

        ``run_uid`` (F3) is the dispatching run's ``pipeline_run.run_uid`` (hex), or None.
        ``hashes`` names those of them it filed, when it left others in the staging; all when None.
        Each journey is closed on its own ``info_hash``; an already-terminal row is left
        untouched (a completed journey is an audit record).
        """
        ...

    def set_resolution(
        self,
        staging_path: str,
        *,
        state: str,
        resolved_at: int,
        decision_id: int | None = None,
        trigger: str | None = None,
    ) -> None:
        """Project a scrape-arbiter decision verdict onto *staging_path* (path-keyed, F2).

        ``state`` is ``'awaiting'`` | ``'resolved'`` | ``'dismissed'``. No-op when the
        folder is untracked (a manual/direct item — its decision lives only in
        ``scrape_decision``). Advisory: must never raise to the caller.
        """
        ...
