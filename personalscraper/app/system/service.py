"""The system and maintenance reads for a signed-in actor (K8 DESIGN § 2.1).

Each method authorises its actor against its operation, then asks
:class:`~personalscraper.app.system.reads.SystemReads`; none changes anything and none looks at a service
or a dependency itself (one look for everyone, the watch's: NE-DOIT-PAS-8).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.app.accounts.authorise import requires

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.system.reads import (
        ComponentFact,
        DeletionJournal,
        DiskFact,
        Errors,
        IndexFact,
        Locks,
        SchedulerFact,
        SystemReads,
    )

__all__ = ["SystemService"]


class SystemService:
    """The eight reads of the system and maintenance screens."""

    def __init__(self, reads: SystemReads) -> None:
        """Wire the acts.

        Args:
            reads: The process's one :class:`~personalscraper.app.system.reads.SystemReads`, which
                remembers the last walk for temporary entries between two calls.
        """
        self._reads = reads

    @requires("readServices")
    def services(self, actor: Actor) -> tuple[ComponentFact, ...]:
        """Read this site's services.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            One fact per service.
        """
        return self._reads.services()

    @requires("readDependencies")
    def dependencies(self, actor: Actor) -> tuple[ComponentFact, ...]:
        """Read what the engine depends on.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            One fact per dependency.
        """
        return self._reads.dependencies()

    @requires("readErrors")
    def errors(self, actor: Actor) -> Errors:
        """Count the runs that failed over the last seven days.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            The tally and the latest failure.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        return self._reads.errors()

    @requires("readDisks")
    def disks(self, actor: Actor) -> tuple[DiskFact, ...]:
        """Read each disk.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            One fact per disk, the staging disk last.
        """
        return self._reads.disks()

    @requires("readIndexHealth")
    def index_health(self, actor: Actor) -> tuple[IndexFact, ...]:
        """Count the index's health.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            The figures.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        return self._reads.index_health()

    @requires("readLocks")
    def locks(self, actor: Actor) -> Locks:
        """Read the pipeline's lock, the two pauses and the temporary entries left behind.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            The locks.
        """
        return self._reads.locks()

    @requires("readSchedulers")
    def schedulers(self, actor: Actor) -> tuple[SchedulerFact, ...]:
        """Read each scheduled job.

        Args:
            actor: Who asks; needs ``system.view``.

        Returns:
            One fact per job.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        return self._reads.schedulers()

    @requires("readDeletionJournal")
    def deletion_journal(self, actor: Actor, *, limit: int, offset: int) -> DeletionJournal:
        """Read one page of the journal of deletions.

        Args:
            actor: Who asks; needs ``system.view``.
            limit: The most rows.
            offset: How many to skip.

        Returns:
            The page and the journal's total.

        Raises:
            AppUnavailable: ``library.unavailable``.
        """
        return self._reads.deletion_journal(limit=limit, offset=offset)

    def join_sweep(self) -> None:
        """Wait for the walk for temporary entries in flight."""
        self._reads.join_sweep()
