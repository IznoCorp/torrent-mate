"""The images and the episode sheets a filed medium is owed, each kind over the one reading of what a folder lacks.

A kind is one part of every medium: a show owed its episodes' images has them all asked for in one try. An image of the
video standing in for a real one is still owed: the real one is asked for along the same dates.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.owed.image_marks import ImageMarks
from personalscraper.app.owed.model import DAY_S, HOUR_S, Attempt, Outcome, OwedContext, OwedKind, OwedMedium, owed_part
from personalscraper.lock import FolderBusy
from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from personalscraper.scraper.lacks import lacks_of_folder
from personalscraper.scraper.missing_images import TITLE_UNREAD, ProvidersAsked, repair_missing_image

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

__all__ = ["IMAGES"]

#: How long one reading serves every kind: the pass asks the same folder once a kind, and a reading opens images.
_READ_SERVES_S: Final = 30 * 60.0

#: How many images one try asks for, and how long it goes on: a show may lack hundreds of them.
_MOST_A_TRY: Final = 12
_TRY_S: Final = 120.0

#: What would refuse the next image as it refused this one: a disk with no room, a journal that does not answer.
_NOTHING_FITS: Final = frozenset({"full", "untraced"})

#: What an image also says when its folder went away with its disk.
_MAY_BE_AWAY: Final = frozenset({"gone", "disk"})
_AWAY: Final = "the folder cannot be read"

#: The readings of this process, by folder: when, and what was missing.
_read: dict[Path, tuple[float, tuple[StepReason, ...]]] = {}


@lru_cache(maxsize=1)
def _marks_of(app_db: Path) -> ImageMarks:
    """The judgements of one store, read once a process.

    Args:
        app_db: ``app.db``.

    Returns:
        Them.
    """
    return ImageMarks(app_db)


def _missing(config: Config, medium: OwedMedium) -> tuple[StepReason, ...]:
    """Read what a medium's folder lacks.

    Args:
        config: The configuration, naming the store of the judgements.
        medium: The medium.

    Returns:
        One reason a part, as its sheet says them.

    Raises:
        OSError: The folder cannot be read, which is not a folder that lacks nothing.
    """
    marks = _marks_of(config.app_db_path)
    lacks = lacks_of_folder(medium.folder, show=medium.item.kind == "show", judge=marks.state)
    marks.keep()
    if not _there(medium.folder):
        # Read while its disk went away: what was not seen is not what came.
        raise FileNotFoundError(f"{medium.folder.name}: {_AWAY}")
    return lacks


def _of_part(reasons: tuple[StepReason, ...], part: MissingPart) -> list[StepReason]:
    """Keep the reasons of one part.

    Args:
        reasons: What a folder lacks.
        part: The part.

    Returns:
        Them; not the specials' sheets, which no rescrape writes.
    """
    return [one for one in reasons if owed_part(one) == part.value]


def _unjudged(reasons: tuple[StepReason, ...], part: MissingPart) -> bool:
    """Whether an image of a part is there that nothing could judge.

    Args:
        reasons: What a folder lacks.
        part: The part.

    Returns:
        Whether one is.
    """
    return any(one.code is StepReasonCode.SCRAPE_IMAGE_UNREAD and one.params.get("part") == part for one in reasons)


def _number(reason: StepReason, name: str) -> int | None:
    """One number of a reason.

    Args:
        reason: The reason.
        name: ``season`` or ``episode``.

    Returns:
        It; ``None`` when the part has none.
    """
    value = reason.params.get(name)
    return value if isinstance(value, int) else None


@dataclass(frozen=True)
class _Progress:
    """Where a try of many images stopped, and what kept those it asked for from coming.

    Attributes:
        last: The season and the episode of the last one asked for; ``None`` before the first.
        causes: Why some are still missing, and the class of what failed.
    """

    last: tuple[int, int] | None = None
    causes: dict[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, kept: str | None) -> _Progress:
        """Read it back.

        Args:
            kept: What :meth:`kept` wrote; ``None`` for a try that begins.

        Returns:
            It.
        """
        if kept is None:
            return cls()
        season, episode, causes = json.loads(kept)
        return cls((season, episode), causes)

    def kept(self) -> str | None:
        """Write it for the next pass.

        Returns:
            It; ``None`` when nothing was asked for yet.
        """
        return None if self.last is None else json.dumps([*self.last, self.causes])


def _place_of(reason: StepReason) -> tuple[int, int]:
    """Where an image goes among those of its part.

    Args:
        reason: It.

    Returns:
        Its season and its episode, 0 for the one it does not have.
    """
    return _number(reason, "season") or 0, _number(reason, "episode") or 0


def _there(folder: Path) -> bool:
    """Whether a medium's folder can still be read, and holds something: an empty one is a disk that went away.

    Args:
        folder: It.

    Returns:
        Whether it is there.
    """
    try:
        return next(folder.iterdir(), None) is not None
    except OSError:
        return False


def _worst(causes: Mapping[str, str], *, came: bool) -> Attempt:
    """Say one outcome for every image of a part still missing once all were asked for.

    Args:
        causes: Why each is still missing, and the class of what failed.
        came: Whether some came.

    Returns:
        A failure, or no provider that could be asked, is tried along the ladder, which ends; a disk or a journal that
        refuses is a wait, as a title that was not read is; else no provider has any.
    """
    detail = ", ".join(sorted(f"{cause} ({error})" for cause, error in causes.items())) or "still missing"
    if causes.get("failed") == TITLE_UNREAD and "unasked" not in causes:
        return Attempt(Outcome.UNANSWERED, detail, came=came)
    if not causes.keys() - {"gone"} or causes.keys() & {"failed", "unasked"}:
        return Attempt(Outcome.FAILED, detail, came=came)
    if causes.keys() <= {"none", "gone"}:
        return Attempt(Outcome.NOTHING, detail, came=came)
    return Attempt(Outcome.BLOCKED, detail, came=came)


class _Round:
    """One try of a part: a few of its images, the next pass going on after the last one."""

    def __init__(self, context: OwedContext, medium: OwedMedium, part: MissingPart) -> None:
        """Begin where the last pass stopped.

        Args:
            context: What a try may use.
            medium: The medium.
            part: The part.
        """
        self._context, self._medium, self._part = context, medium, part
        begun = _Progress.read(medium.progress)
        self._last, self._causes = begun.last, dict(begun.causes)
        self._asked, self._came, self._made, self._started = ProvidersAsked(), False, 0, time.monotonic()

    def run(self, missing: list[StepReason]) -> Attempt:
        """Ask for what is missing after the last one asked for.

        Args:
            missing: One reason an image.

        Returns:
            What it gave.
        """
        since = self._last
        for one in sorted(missing, key=_place_of):
            if since is not None and _place_of(one) <= since:
                continue
            if self._made >= _MOST_A_TRY or (self._made and time.monotonic() - self._started > _TRY_S):
                return self._stop(Outcome.MORE, f"{self._made} asked for")
            if (stopped := self._ask(one)) is not None:
                return stopped
        return self._end()

    def _stop(self, outcome: Outcome, detail: str, *, disk_full: bool = False) -> Attempt:
        """Stop before the end, keeping where.

        Args:
            outcome: Why.
            detail: The same, in words.
            disk_full: Whether the disk has no room.

        Returns:
            What the next pass goes on from.
        """
        kept = _Progress(self._last, self._causes).kept()
        return Attempt(outcome, detail, progress=kept, came=self._came, disk_full=disk_full)

    def _ask(self, one: StepReason) -> Attempt | None:
        """Ask for one image.

        Args:
            one: It.

        Returns:
            Why the others cannot be asked for now; ``None`` to go on.
        """
        try:
            still = repair_missing_image(
                self._medium.folder,
                self._part,
                config=self._context.config,
                registry=self._context.registry,
                journal=self._context.journal,
                season=_number(one, "season"),
                episode=_number(one, "episode"),
                asked=self._asked,
                holding=self._context.holding,
            )
        except FolderBusy as exc:
            return self._stop(Outcome.MORE, str(exc)) if self._made else Attempt(Outcome.BUSY, str(exc))
        if still is None:
            self._came = True
        else:
            cause = str(still.params.get("cause"))
            if cause in _NOTHING_FITS:
                # The next one would meet the same refusal: it is asked for again from here.
                return self._stop(Outcome.BLOCKED, cause, disk_full=cause == "full")
            if cause in _MAY_BE_AWAY and not _there(self._medium.folder):
                return self._stop(Outcome.BLOCKED, _AWAY)
            if still.code is not StepReasonCode.SCRAPE_IMAGE_UNREAD:
                # An image no one can judge came meanwhile: it is not one that is missing.
                self._causes[cause] = str(still.params.get("errorClass", ""))
        self._made, self._last = self._made + 1, _place_of(one)
        return None

    def _end(self) -> Attempt:
        """Say what the whole part gave, read again on the disk.

        Returns:
            It: what is not missing any more came, or its episode went; a disk that went away says neither.
        """
        try:
            reasons = _missing(self._context.config, self._medium)
        except OSError:
            return self._stop(Outcome.BLOCKED, _AWAY)
        if _of_part(reasons, self._part):
            return _worst(self._causes, came=self._came)
        return Attempt(Outcome.BLOCKED if _unjudged(reasons, self._part) else Outcome.OBTAINED, came=self._came)


def _image(kind: OwedKindId, part: MissingPart) -> OwedKind:
    """Make the kind of one part.

    Args:
        kind: Its name.
        part: The part, as the reasons name it.

    Returns:
        The kind.
    """

    def lacks(config: Config, medium: OwedMedium) -> bool | None:
        now = time.monotonic()
        read = _read.get(medium.folder)
        if read is None or now - read[0] > _READ_SERVES_S:
            try:
                read = (now, _missing(config, medium))
            except OSError:
                return None
            _read[medium.folder] = read
        if _of_part(read[1], part):
            return True
        # An image nothing could judge is not one that is missing, nor one that came.
        return None if _unjudged(read[1], part) else False

    def obtain(context: OwedContext, medium: OwedMedium) -> Attempt:
        # Read anew: another kind, or a person, may have filled the folder since.
        try:
            reasons = _missing(context.config, medium)
        except OSError:
            return Attempt(Outcome.BLOCKED, _AWAY, progress=medium.progress)
        missing = _of_part(reasons, part)
        _read.pop(medium.folder, None)
        if not missing:
            return Attempt(Outcome.BLOCKED if _unjudged(reasons, part) else Outcome.OBTAINED)
        if part is MissingPart.EPISODE_NFO:
            context.ask_rescrape(medium.item.item_id)
            return Attempt(Outcome.ASKED, f"{len(missing)} episode sheets")
        return _Round(context, medium, part).run(missing)

    if part is MissingPart.EPISODE_NFO:
        # The rescrape writes every sheet its catalogue can: what three of them left will not come.
        return OwedKind(
            id=kind, lane="rescrape", obtain=obtain, lacks=lacks, retries=lambda _: (HOUR_S, DAY_S, 7 * DAY_S)
        )
    return OwedKind(id=kind, lane="images", obtain=obtain, lacks=lacks, holds_folder=False)


IMAGES: Final[tuple[OwedKind, ...]] = (
    _image(OwedKindId.POSTER, MissingPart.POSTER),
    _image(OwedKindId.LANDSCAPE, MissingPart.LANDSCAPE),
    _image(OwedKindId.SEASON_POSTER, MissingPart.SEASON_POSTER),
    _image(OwedKindId.EPISODE_IMAGE, MissingPart.EPISODE_IMAGE),
    _image(OwedKindId.EPISODE_NFO, MissingPart.EPISODE_NFO),
)
