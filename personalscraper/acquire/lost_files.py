"""What becomes of an owed seeding when its torrent's files leave the disk, as one table.

A torrent seeds what the disk holds. When the files are deleted by hand, the download client may keep the torrent
for ever, seeding nothing, and its tracker counts the obligation broken. Two witnesses are heard at each pass of
the obligation sweep, and :data:`JUDGEMENT` alone says what they change:

* the DISK alone says the files are gone, or back: the client's word is late both ways (``missingFiles`` stays after
  a volume came back, and a torrent never read again still says it seeds);
* the client says only whether it seeds, which is when a loss is over;
* a witness that does not know changes nothing: an unmounted volume, a listing refused, a torrent the client does
  not list for one pass. The pair is absent from the table, and the row keeps the stage it had.

The table, ``=`` meaning « the stage it had »:

========================  =======================================  =======================  =======
the client                files there                              files absent             unknown
========================  =======================================  =======================  =======
says them missing         doubted → none; broken → back            none → doubted;          =
lists it, not seeding     doubted → none; broken → back            doubted → broken once    =
seeds it                  any → none                               the delay has passed;    =
does not list it          =                                        back → broken            =
did not answer            =                                        =                        =
========================  =======================================  =======================  =======

(« files absent » reads « = » for a torrent not listed too: its path is not known then.)

A stage is held by the ``watch_state`` marks of its obligation, and « broken » by its ``breached_at`` as well: a row
broken for another reason carries no mark, so nothing here withdraws it.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.listed_absent import absence
from personalscraper.core.sqlite import is_mounted, names_a_volume

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SeedObligation
    from personalscraper.api.torrent._base import TorrentItem

#: ``watch_state`` namespaces, each keyed by the obligation's id: when its files were first read absent…
DOUBTED_MARK: Final = "files_gone_since:"
#: …the ``breached_at`` this loss wrote: a breach with another date, or none, is not this loss's…
BROKEN_MARK: Final = "files_lost_at:"
#: …and when the files of a broken row were read back while the client seeds nothing yet.
BACK_MARK: Final = "files_back_since:"

#: The client's states in which it offers the torrent's files (qBittorrent, then Transmission), lower-case.
_SEEDING_STATES: Final = frozenset(
    {"uploading", "stalledup", "forcedup", "queuedup", "seeding", "seed_pending", "seed pending"}
)


class Loss(Enum):
    """Where the loss of an obligation's files stands."""

    NONE = "none"
    DOUBTED = "doubted"
    BROKEN = "broken"
    BACK = "back"


class Disk(Enum):
    """What the disk says of a torrent's files."""

    THERE = "there"
    ABSENT = "absent"
    UNKNOWN = "unknown"


class Client(Enum):
    """What the download client says of a torrent."""

    MISSING = "missing"
    IDLE = "idle"
    SEEDS = "seeds"
    UNLISTED = "unlisted"
    SILENT = "silent"


_GONE: Final[Mapping[Loss, Loss]] = {
    Loss.NONE: Loss.DOUBTED,
    Loss.DOUBTED: Loss.BROKEN,
    Loss.BROKEN: Loss.BROKEN,
    Loss.BACK: Loss.BROKEN,
}
_THERE_UNSEEDED: Final[Mapping[Loss, Loss]] = {
    Loss.NONE: Loss.NONE,
    Loss.DOUBTED: Loss.NONE,
    Loss.BROKEN: Loss.BACK,
    Loss.BACK: Loss.BACK,
}
_SEEDED: Final[Mapping[Loss, Loss]] = dict.fromkeys(Loss, Loss.NONE)

#: The judgement. A pair it does not name changes nothing.
JUDGEMENT: Final[Mapping[tuple[Client, Disk], Mapping[Loss, Loss]]] = {
    (Client.MISSING, Disk.THERE): _THERE_UNSEEDED,
    (Client.IDLE, Disk.THERE): _THERE_UNSEEDED,
    (Client.SEEDS, Disk.THERE): _SEEDED,
    (Client.MISSING, Disk.ABSENT): _GONE,
    (Client.IDLE, Disk.ABSENT): _GONE,
    (Client.SEEDS, Disk.ABSENT): _GONE,
}


def judge_loss(stage: Loss, client: Client, disk: Disk, *, confirmed: bool) -> Loss:
    """Say the stage a pass leaves, from the one it found and what the two witnesses say.

    Args:
        stage: The stage found.
        client: What the client says.
        disk: What the disk says.
        confirmed: Whether the files have been absent for the whole confirmation delay.

    Returns:
        The stage :data:`JUDGEMENT` gives; a doubt stays one until it is confirmed.
    """
    after = JUDGEMENT.get((client, disk), {}).get(stage, stage)
    return stage if stage is Loss.DOUBTED and after is Loss.BROKEN and not confirmed else after


def client_says(item: TorrentItem) -> Client:
    """Read what the client says of a torrent it lists.

    Args:
        item: The torrent.

    Returns:
        ``MISSING``, ``SEEDS`` or ``IDLE``: a torrent stopped, checked, moved or in error seeds nothing.
    """
    from personalscraper.api.torrent._base import TorrentErrorCode  # noqa: PLC0415 — the client layer, at use

    if item.error_code is TorrentErrorCode.MISSING_FILES:
        return Client.MISSING
    return Client.SEEDS if item.state.strip().lower() in _SEEDING_STATES else Client.IDLE


def disk_says(item: TorrentItem) -> Disk:
    """Read whether a torrent's content is on the disk.

    Args:
        item: The torrent, whose content and save folder the client names.

    Returns:
        ``ABSENT`` only when a listing at or below its save folder answers without it, on a mounted volume;
        ``UNKNOWN`` when no path is named, the volume is not mounted, the save folder is gone or a listing is
        refused.
    """
    if item.content_path is None or not item.save_path:
        return Disk.UNKNOWN
    if names_a_volume(item.save_path) and not is_mounted(item.save_path):
        return Disk.UNKNOWN
    if os.path.lexists(item.content_path):
        return Disk.THERE
    gone = absence(Path(item.content_path), Path(item.save_path))
    if gone is None:
        return Disk.UNKNOWN
    return Disk.ABSENT if gone else Disk.THERE


class LossMarks:
    """The stages of the open obligations, as their marks hold them."""

    def __init__(self, store: AcquireStore) -> None:
        """Read the marks once, for one pass or one answer.

        Args:
            store: The acquire store.
        """
        self._watch = store.watch
        self._doubted = store.watch.get_marks(DOUBTED_MARK)
        self._broken = store.watch.get_marks(BROKEN_MARK)
        self._back = store.watch.get_marks(BACK_MARK)

    def stage_of(self, row: SeedObligation) -> Loss:
        """Say where the loss of a row's files stands.

        Args:
            row: The obligation, as the store holds it.

        Returns:
            Its stage; ``NONE`` for a row broken for another reason.
        """
        key = str(row.id)
        if row.breached_at is not None:
            if self._broken.get(key) != row.breached_at:
                return Loss.NONE
            return Loss.BACK if key in self._back else Loss.BROKEN
        return Loss.DOUBTED if key in self._doubted else Loss.NONE

    def doubted_since(self, row: SeedObligation) -> int | None:
        """Say when a row's files were first read absent.

        Args:
            row: The obligation.

        Returns:
            Unix epoch seconds, or ``None`` when nothing was read.
        """
        since = self._doubted.get(str(row.id))
        return None if since is None else int(since)

    def write(self, row: SeedObligation, stage: Loss, now: int) -> None:
        """Hold a row's new stage. Called BEFORE the breach is written, so a breach never stands without its mark.

        Args:
            row: The obligation.
            stage: Its new stage.
            now: Unix epoch seconds of the pass.
        """
        key = str(row.id)
        held = {
            DOUBTED_MARK: (self._doubted, stage is Loss.DOUBTED),
            BROKEN_MARK: (self._broken, stage in (Loss.BROKEN, Loss.BACK)),
            BACK_MARK: (self._back, stage is Loss.BACK),
        }
        for prefix, (marks, kept) in held.items():
            # A mark left by a pass that ended before it wrote the breach is dated again with it.
            stale = prefix is BROKEN_MARK and row.breached_at is None
            if kept and (key not in marks or stale):
                self._watch.set_marks(prefix, {key: float(now)})
            elif not kept and key in marks:
                self._watch.set_marks(prefix, {}, delete={key})

    def forget_closed(self, open_ids: Collection[int]) -> None:
        """Drop the marks of the rows that are no longer open.

        Args:
            open_ids: The unreleased obligations' ids.
        """
        kept = {str(one) for one in open_ids}
        for prefix, marks in ((DOUBTED_MARK, self._doubted), (BROKEN_MARK, self._broken), (BACK_MARK, self._back)):
            closed = marks.keys() - kept
            if closed:
                self._watch.set_marks(prefix, {}, delete=closed)
