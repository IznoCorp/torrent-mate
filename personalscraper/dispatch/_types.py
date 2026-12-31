"""Shared dispatch types — data structures and exceptions.

Extracted from ``dispatcher.py`` during the module split so that
``_movie.py``, ``_tv.py``, and ``dispatcher.py`` can import these
without circular-dependency issues.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from personalscraper.reports.reasons import StepReason, StepReasonCode

#: One episode of a show, as its file names it: ``(season, episode)``.
type EpisodeKey = tuple[int, int]


class DispatchError(Exception):
    """Error during dispatch operation."""


class ExistingCopyUnknown(Exception):
    """A configured disk could not be read, so whether the medium already lives on it is unknown.

    A disk that is not mounted, or whose root cannot be listed, is not a disk without the
    medium: reading it as absent would file the medium a second time on another disk.

    Attributes:
        disks: The ids of the disks that could not be read.
    """

    def __init__(self, disks: list[str]) -> None:
        """Name the disks that could not be read.

        Args:
            disks: The ids of the disks that could not be read.
        """
        super().__init__(f"disks not readable: {', '.join(disks)}")
        self.disks = disks


class GuardVeto(str):
    """A dispatch guard's refusal that carries its own step reason (wave 3, row 933).

    The text stays the guard's sentence, read as the result's ``reason`` and compared as any string; the
    report says the step reason, so a refusal for a merge landing or a folder that cannot be listed is never
    told as an identity that could not be verified.

    Attributes:
        step_reason: The reason the report says.
    """

    step_reason: StepReason

    def __new__(cls, text: str, step_reason: StepReason) -> "GuardVeto":
        """Bind the refusal's sentence to the reason the report says.

        Args:
            text: The guard's sentence.
            step_reason: The reason the report says.

        Returns:
            The refusal.
        """
        veto = super().__new__(cls, text)
        veto.step_reason = step_reason
        return veto

    # str's own answer is the text alone: this one adds the reason, which mypy reads as a narrower override.
    def __getnewargs__(self) -> tuple[str, StepReason]:  # type: ignore[override]
        """Hand ``copy`` and ``pickle`` both arguments of :meth:`__new__`, so a copy keeps its reason.

        Returns:
            The sentence and the step reason.
        """
        return (str(self), self.step_reason)


@dataclass
class DispatchResult:
    """Result of dispatching a single media item.

    Attributes:
        source: Source directory path.
        destination: Destination path (None if skipped).
        disk: Target disk name (None if skipped).
        action: Operation performed.
        reason: Reason for skip or error.
        files_copied: Number of files transferred.
        size_mb: Total size transferred in MB.
        winner: The release line in place a later choice holds it with, when the
            action is ``superseded`` (a filing precedence was handed).
        episodes_filed: The episodes a show's filing placed, when a filing
            precedence was handed; empty otherwise.
        kept_newer: The episodes a show's filing left in place because a later
            choice holds them (a filing precedence was handed).
        item_size_gb: The item's size in GB, when it was skipped for lack of room.
        needed_gb: The free space the filing needed, when no disk it may file on had it; ``None``
            for every other result. A tunnel blocks ``library_full`` on it (K4b P9).
        needed_disk: The one disk that must have that room: the disk of the copy in place a
            supersede files over; ``None`` when any disk of the category may take the item.
        copied_gb: What an interrupted attempt copied already on ``disk``, room the item has there; ``0.0`` for none.
        step_reason: Why the item was not filed, for the step report; ``None`` when it was.
        specials_kept: Each special filed beside others of its number, whose words are not its own, with their names:
            nothing of theirs was replaced.
    """

    source: Path
    destination: Path | None = None
    disk: str | None = None
    action: str = "error"
    reason: str | None = None
    files_copied: int = 0
    size_mb: float = 0
    item_size_gb: float | None = None
    needed_gb: float | None = None
    needed_disk: str | None = None
    copied_gb: float = 0.0
    winner: str | None = None
    episodes_filed: tuple[EpisodeKey, ...] = ()
    kept_newer: tuple[EpisodeKey, ...] = ()
    step_reason: StepReason | None = None
    specials_kept: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def remarks(self) -> list[StepReason]:
        """What a filing that passed has to say.

        Returns:
            One reason per special kept beside others of its number.
        """
        return [
            StepReason(
                StepReasonCode.DISPATCH_SPECIAL_KEPT, {"name": self.source.name, "file": file, "files": list(others)}
            )
            for file, others in self.specials_kept
        ]


class FilingPrecedencePort(Protocol):
    """The last chosen wins, bound to the release being filed (K4b DESIGN § 2.8, BK4).

    A tunnel's dispatch is handed it (``app.tunnels.model.ReleasePrecedence``); the batch's never is,
    and files as it always did.
    """

    @property
    def brought_by(self) -> Mapping[str, frozenset[EpisodeKey]]:
        """What the releases a staged show holds unplaced brought, by release key, as their journeys know it.

        Returns:
            Their episodes (:func:`personalscraper.verify.unplaced.releases_left` reads them).
        """
        ...

    def held_by(self, season: int | None, episode: int | None) -> str | None:
        """Name the release a later choice holds a unit with.

        Args:
            season: The episode's season; ``None`` for a film.
            episode: The episode; ``None`` for a film.

        Returns:
            The release line in place when it was chosen later than the one being filed;
            ``None`` when the one being filed goes over it.
        """
        ...

    def filed(self, result: DispatchResult) -> None:
        """Record what the dispatch filed, while it still holds the destination disk's lock.

        The next dispatch of the same medium waits on that lock, then asks :meth:`held_by`: the
        record is in place before it reads. Never raises: the medium is filed whatever it does.

        Args:
            result: The filed dispatch's result (``moved``, ``replaced`` or ``merged``).
        """
        ...
