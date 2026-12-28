"""Neutral deletion-authority port types (RP3).

Import direction: stdlib + typing only (mirror core/_contracts.py).
Never imported by acquire/ implementation modules at the top level —
inject via the composition root.

The deleters (maintenance/disk_cleaner, dispatch/) depend ONLY on these
core port types. The concrete acquire/ implementation is injected at the
composition root. This ensures deleters never import acquire/.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem

    # Type-only import (no runtime coupling): record_dispatch returns opaque
    # bus events for the dispatch layer to emit — the events are constructed by
    # the concrete acquire/ recorder, so dispatch/ never references acquire/.
    from personalscraper.core.event_bus import Event


@dataclass(frozen=True)
class _Allow:
    """Singleton sentinel meaning the deletion is permitted."""

    def __repr__(self) -> str:
        return "ALLOW"


@dataclass(frozen=True)
class _Veto:
    """A deletion veto with a human-readable reason.

    Attributes:
        reason: Why the deletion is refused.
        owed_until: When the seeding owed is met, epoch seconds — the latest over the
            unmet obligations — or ``None`` when the permit does not know it. A datum for
            the deletion's report (operator ruling R2); it takes no part in equality.
        rules_unwritten_tracker: The tracker whose seeding rules are not written, when that is why
            the deletion is refused (row 832: nothing is known of what it is owed, so no date
            either); ``None`` otherwise. A datum for the report; it takes no part in equality.
        state_unrecorded: The folder holds a filed torrent whose seeding state is recorded nowhere
            (row 873: no obligation row, or one that names no tracker), so nothing is known of it. A
            datum for the report; it takes no part in equality.
        filing_unknown: A torrent still owed its seeding may be filed in the folder: neither its obligation nor
            its provenance says where it went, and what is known of it fits this folder. A datum for the
            report; it takes no part in equality.
    """

    reason: str
    owed_until: int | None = field(default=None, compare=False)
    rules_unwritten_tracker: str | None = field(default=None, compare=False)
    state_unrecorded: bool = field(default=False, compare=False)
    filing_unknown: bool = field(default=False, compare=False)

    def __repr__(self) -> str:
        return f"VETO({self.reason!r})"

    def __str__(self) -> str:
        return f"VETO: {self.reason}"


#: Singleton ALLOW sentinel returned by permit implementations.
ALLOW: _Allow = _Allow()

PermitDecision = _Allow | _Veto


def veto(
    reason: str,
    *,
    owed_until: int | None = None,
    rules_unwritten_tracker: str | None = None,
    state_unrecorded: bool = False,
    filing_unknown: bool = False,
) -> _Veto:
    """Construct a VETO decision with the given reason string.

    Args:
        reason: Human-readable explanation for the veto.
        owed_until: When the seeding owed is met, epoch seconds, when known.
        rules_unwritten_tracker: The tracker whose seeding rules are not written, when that is
            why the deletion is refused.
        state_unrecorded: The seeding state of a torrent filed there is recorded nowhere (row 873).
        filing_unknown: A torrent still owed its seeding may be filed there, nothing saying where it went.

    Returns:
        A _Veto instance carrying the reason.
    """
    return _Veto(
        reason=reason,
        owed_until=owed_until,
        rules_unwritten_tracker=rules_unwritten_tracker,
        state_unrecorded=state_unrecorded,
        filing_unknown=filing_unknown,
    )


class ObligationsUnreadable(Exception):
    """The seed obligations a permit consults could not be read.

    Raised by a permit that cannot tell what a path's seeding owes (its store absent,
    unreadable or locked, a check that fails): every deleter refuses the deletion on it
    (operator ruling R1, row 662 auditor ruling Q1).
    """


@runtime_checkable
class DeletePermit(Protocol):
    """Protocol for deletion-authority implementations.

    A ``DeletePermit`` is consulted before any media deletion.
    A lookup error MUST raise :class:`ObligationsUnreadable`, never answer ALLOW: every
    deleter refuses on it (row 662, auditor ruling Q1). VETO is only returned on a
    positively-known unmet seed obligation.
    """

    def may_delete(self, path: Path) -> PermitDecision:
        """Return ALLOW or a VETO for the given path.

        Args:
            path: The filesystem path about to be deleted.

        Returns:
            ``ALLOW`` if deletion is permitted, ``veto(reason)`` if it is not.
        """
        ...


@runtime_checkable
class SeedObligationRecorder(Protocol):
    """Protocol for recording a seed obligation at dispatch time.

    Implementations MUST be fail-soft: any write error is swallowed and
    logged; the caller is never interrupted by an obligation-write failure.
    """

    def record_dispatch(
        self,
        *,
        staging_source: Path,
        dispatched_dest: Path,
        left: frozenset[str] = frozenset(),
        torrents: frozenset[str] = frozenset(),
        staying: frozenset[str] = frozenset(),
    ) -> list[Event]:
        """Correlate staging_source to a live seeding torrent and record the obligation.

        Called BEFORE the FS move (write-before-move guarantee).

        Args:
            staging_source: Absolute path of the file in the staging area.
            dispatched_dest: Absolute path of the destination after dispatch.
            left: The keys (``release_key``) of the releases the filing leaves in the staging, none of their files
                going to *dispatched_dest*: their journeys stay open and their obligations take no library path.
            torrents: The lower-case info hashes the caller knows it files, whatever is recorded of the source's path.
            staying: Those it does not know filed, whatever their folder is named: none is recorded as filed.

        Returns:
            Bus events the caller should emit once the move succeeds, opaque to
            the dispatch layer (which emits them without referencing
            ``acquire/``). Empty when there is nothing to announce — the current
            recorder records only the seed obligation (the wanted-row closure +
            followed-film retirement moved to the post-dispatch reconcile
            subscriber, ACQUIRE-02), so it always returns an empty list; the
            ``list[Event]`` shape is kept so the dispatch emit loop is unchanged.
        """
        ...

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """Say what a filing over *path* would break of the seeding its veto protects.

        Asked by the dispatch flow after a veto, before anything is destroyed: the filing goes on only on
        :attr:`FilingBreak.NONE`, the positively known fact that every torrent the veto counts seeds its
        own copy elsewhere (the library is a copy). Anything else waits, and unknown is never free: a
        client that cannot be read is :attr:`FilingBreak.UNREADABLE`. Implementations MUST NOT raise.

        Args:
            path: Absolute path whose vetoing obligations are considered.
            destroyed: The paths the filing deletes or replaces under *path*; ``None`` is *path* whole.

        Returns:
            What the filing would break.
        """
        ...


class FilingBreak(StrEnum):
    """What a filing over a vetoed folder would break of the seeding the veto protects.

    Attributes:
        NONE: Known: every torrent the veto counts seeds from files the filing does not touch.
        OWED: A torrent whose seeding is owed, its rules written, seeds from files the filing destroys:
            the wait ends by itself once the seeding is met.
        RULES_UNWRITTEN: A torrent whose tracker's rules are not written seeds from files the filing
            destroys: nothing meets it, the wait ends only when the rules are written or the torrent leaves.
        STATE_UNRECORDED: A torrent filed there whose seeding no obligation row records seeds from files
            the filing destroys.
        UNREADABLE: The client could not be read (no client, a listing that raised, a torrent it lists
            nowhere or with no content path), or the store could not: where the torrents seed from is unknown.
    """

    NONE = "none"
    OWED = "owed"
    RULES_UNWRITTEN = "rules_unwritten"
    STATE_UNRECORDED = "state_unrecorded"
    UNREADABLE = "unreadable"


class ObligationState(StrEnum):
    """What is known of the seed a torrent's files owe: the three answers, never a boolean.

    Attributes:
        OWED: An unmet obligation, a running cross-seed or an open publication keeps the files.
        FREE: Positively known to owe nothing: its obligation row is met or released.
        UNKNOWN: Anything else — no row, a store that cannot be read, a tracker whose seed rule is
            not written. Every reader keeps the files on it.
    """

    OWED = "owed"
    FREE = "free"
    UNKNOWN = "unknown"


@runtime_checkable
class SeedObligationChecker(Protocol):
    """Protocol for reading the seed a torrent's files owe, before ingest's copy-or-move.

    Unlike :class:`DeletePermit` (which matches on a library ``dispatched_path``), the ingest
    source lives in the download dir keyed by info-hash. Ingest moves a torrent that is not
    seeding only on :attr:`ObligationState.FREE`; OWED and UNKNOWN copy (audit A1: unknown is
    never « nothing owed »).
    """

    def obligation_state(self, torrent: TorrentItem) -> ObligationState:
        """Return what is known of the seed *torrent*'s files owe.

        Args:
            torrent: The completed torrent.

        Returns:
            OWED, FREE or UNKNOWN.
        """
        ...


class AllowAllPermit:
    """No-op DeletePermit — always returns ALLOW.

    The default of a caller with no seed to guard (tests, dispatch when no store is
    wired), and the permit of a ``library-clean`` dry run whose authority cannot be
    built, which deletes nothing.
    Also implements SeedObligationRecorder and SeedObligationChecker as no-ops.
    """

    def obligation_state(self, torrent: TorrentItem) -> ObligationState:
        """No-op checker — knows of no seed, so it knows nothing of what any file owes ([d95a32] point 4).

        Knowing of no seed is not knowing that nothing is owed: ingest copies an UNKNOWN torrent.

        Args:
            torrent: Ignored.

        Returns:
            Always :attr:`ObligationState.UNKNOWN`.
        """
        return ObligationState.UNKNOWN

    def may_delete(self, path: Path) -> PermitDecision:
        """Always permit the deletion.

        Args:
            path: Ignored.

        Returns:
            Always ``ALLOW``.
        """
        return ALLOW

    def record_dispatch(
        self,
        *,
        staging_source: Path,
        dispatched_dest: Path,
        left: frozenset[str] = frozenset(),
        torrents: frozenset[str] = frozenset(),
        staying: frozenset[str] = frozenset(),
    ) -> list[Event]:
        """No-op recorder — records nothing and announces nothing.

        Args:
            staging_source: Ignored.
            dispatched_dest: Ignored.
            left: Ignored.
            torrents: Ignored.
            staying: Ignored.

        Returns:
            An empty list (no events to emit).
        """
        return []

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """Know of no seed, so of none a filing would break: this permit never vetoes.

        Args:
            path: Ignored.
            destroyed: Ignored.

        Returns:
            Always :attr:`FilingBreak.NONE`.
        """
        return FilingBreak.NONE


__all__ = [
    "ALLOW",
    "AllowAllPermit",
    "DeletePermit",
    "FilingBreak",
    "ObligationState",
    "ObligationsUnreadable",
    "PermitDecision",
    "SeedObligationChecker",
    "SeedObligationRecorder",
    "veto",
]
