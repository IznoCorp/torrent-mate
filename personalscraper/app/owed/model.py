"""The words of what is owed: a medium, a kind of thing it may miss, and what one try gave."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import ItemId
    from personalscraper.indexer.library_view import IndexItem

__all__ = [
    "DAY_S",
    "HOUR_S",
    "NAMED_BY",
    "NEW_FOR_S",
    "Attempt",
    "Cause",
    "Outcome",
    "OwedContext",
    "OwedKind",
    "OwedKindId",
    "OwedMedium",
    "TAKEN_EARLY_S",
    "TRAILER_LANE",
    "first_try",
    "medium_keys",
    "owed_part",
]

HOUR_S: Final = 3600.0
DAY_S: Final = 24 * HOUR_S
#: How early the hourly pass takes what is about to fall due: half its period. Left for a minute, it would wait an hour.
TAKEN_EARLY_S: Final = HOUR_S / 2
#: The source of the trailers: refused once, all of them wait.
TRAILER_LANE: Final = "youtube"
#: How long after its filing a medium found without something is new, and not of the backlog.
NEW_FOR_S: Final = 2 * DAY_S

#: The provider that names a medium first, by kind; the rest are its other names.
NAMED_BY: Final = {"show": ("tvdb", "tmdb", "imdb"), "movie": ("tmdb", "tvdb", "imdb")}


class Cause(StrEnum):
    """Why the last try gave nothing, by the outcome of the same name (:class:`Outcome`)."""

    NONE_FOUND = "none_found"
    FAILED = "failed"
    ASKED = "asked"
    UNANSWERED = "unanswered"
    BLOCKED = "blocked"


class Outcome(StrEnum):
    """What one try gave.

    ``OBTAINED``: the medium misses it no more. ``NOTHING``: it exists nowhere today. ``FAILED``: it exists, or may,
    and did not come. ``ASKED``: another act was asked to do it, and the next try looks whether it did. ``REFUSED``:
    the source refuses this machine, whatever the medium: its whole lane waits and no try is spent. ``UNANSWERED``: a
    source is down: this medium waits and no try is spent. ``BLOCKED``: the medium's own disk or folder is away or
    refuses it: the same, and its place in the pass goes to the next. ``MORE``: a part of it was tried, and the next
    pass goes on: no try is spent. ``BUSY``: the folder is in use: the next pass looks again.
    """

    OBTAINED = "obtained"
    NOTHING = "nothing"
    FAILED = "failed"
    ASKED = "asked"
    REFUSED = "refused"
    UNANSWERED = "unanswered"
    BLOCKED = "blocked"
    MORE = "more"
    BUSY = "busy"


@dataclass(frozen=True, slots=True)
class Attempt:
    """What one try gave.

    Attributes:
        outcome: It.
        detail: Its own words, technical.
        until: For a refusal, when the source says it may be asked again (epoch), if it does.
        progress: Where it stopped, for the next pass to go on from.
        came: Whether something was put in the folder, whatever is still missing.
        disk_full: Whether the disk has no room: the other media it holds are not tried in this pass.
        unfiled: Whether what is still missing belongs to files that are not filed yet: past the time a filing is
            waited for, they were given up, and nothing is owed for them.
    """

    outcome: Outcome
    detail: str | None = None
    until: float | None = None
    progress: str | None = None
    came: bool = False
    disk_full: bool = False
    unfiled: bool = False


@dataclass(frozen=True, slots=True)
class OwedMedium:
    """A medium of the library, where it is filed.

    Attributes:
        keys: Its names, ``"<movie|tvshow>:<provider>:<id>"``, the one it is remembered under first.
        item: Its row of the index.
        folder: Its folder, resolved inside its disk.
        progress: Where the last try stopped, when it goes on over several passes.
    """

    keys: tuple[str, ...]
    item: IndexItem
    folder: Path
    progress: str | None = None


@dataclass(frozen=True)
class OwedContext:
    """What a try may use.

    Attributes:
        config: The configuration.
        registry: The metadata providers.
        event_bus: Where what is written is told.
        ask_rescrape: Asks the rescrape of one item of the library; it runs after this pass lets go of the folder.
        journal: The destructive journal: a file written over in the library is traced there.
        holding: Takes the folder of the medium being tried, for a kind that holds it for its writes alone; it raises
            ``FolderBusy`` when another work has it. The pass gives it.
    """

    config: Config
    registry: ProviderRegistry
    event_bus: EventBus
    ask_rescrape: Callable[[ItemId], object]
    journal: DestructionPort
    holding: Callable[[], AbstractContextManager[None]] = nullcontext


@dataclass(frozen=True)
class OwedKind:
    """One kind of thing a medium may miss: what the mechanism needs to know of it.

    Attributes:
        id: Its name.
        lane: The source it comes from: refused once, every kind of this lane waits.
        obtain: Tries to get it into the medium's folder, whose locks are held unless ``holds_folder`` says no. It
            answers ``OBTAINED`` when it is already there, and never replaces what is.
        lacks: Whether the medium misses it, read on the disk; ``None`` when the disk does not show it: only what the
            filing noted is then tried. It answers ``None`` when it cannot tell.
        enabled: Whether the configuration wants it.
        retries: The waits after each failed try, seconds; past the last, none is made.
        none_found: The same after a try that found that nothing exists.
        per_run: How many tries one pass makes.
        backlog_per_run: How many of them go to media filed long ago.
        pause_s: The wait between two tries.
        holds_folder: Whether the folder is held during the whole try. A kind of many files takes it by itself, for each
            write: a filing never waits behind its downloads.
    """

    id: OwedKindId
    lane: str
    obtain: Callable[[OwedContext, OwedMedium], Attempt]
    lacks: Callable[[Config, OwedMedium], bool | None] | None = None
    enabled: Callable[[Config], bool] = lambda _config: True
    retries: Callable[[Config], tuple[float, ...]] = lambda _config: (
        HOUR_S,
        3 * HOUR_S,
        12 * HOUR_S,
        DAY_S,
        7 * DAY_S,
        30 * DAY_S,
    )
    none_found: Callable[[Config], tuple[float, ...]] = lambda _config: (8 * DAY_S, 30 * DAY_S)
    per_run: int = 4
    backlog_per_run: int = 2
    pause_s: float = 30.0
    holds_folder: bool = True


def medium_keys(kind: Literal["movie", "show"], ids: dict[str, int | str]) -> tuple[str, ...]:
    """Every name of a medium, as its sheet names it (:func:`personalscraper.written_files.media_named_by`).

    Args:
        kind: Its kind.
        ids: Its provider ids.

    Returns:
        Its keys, the one it is remembered under first.
    """
    said = "tvshow" if kind == "show" else "movie"
    return tuple(f"{said}:{one}:{ids[one]}" for one in NAMED_BY[kind] if one in ids)


def first_try(filed_at: float, now: float, looked_at: float | None = None) -> float:
    """When what a medium lacks is first asked for again.

    Args:
        filed_at: When the medium came into the library.
        now: The time.
        looked_at: When the whole library was last looked at, for a medium the retry does not know yet.

    Returns:
        An hour after its filing, which asked a moment ago; for a medium filed long ago, once the library is looked at.
    """
    if now - filed_at <= NEW_FOR_S:
        return max(now, filed_at + HOUR_S)
    return max(now, looked_at + DAY_S) if looked_at is not None else now


def owed_part(reason: StepReason) -> str | None:
    """The kind a reason of what a folder lacks belongs to.

    Args:
        reason: The reason.

    Returns:
        Its part, which names the kind; ``None`` for a special's sheet, which no rescrape writes, and for an image
        nothing could judge, which may be a real one.
    """
    part = reason.params.get("part")
    if reason.code is StepReasonCode.SCRAPE_IMAGE_UNREAD:
        return None
    if part == OwedKindId.EPISODE_NFO and reason.params.get("season") == 0:
        return None
    return str(part) if part is not None else None
