"""The images and the episode sheets a filed medium is owed, each kind over the one reading of what a folder lacks.

A kind is one part of every medium: a show owed its episodes' images has them all asked for in one try. An image of the
video standing in for a real one is still owed: the real one is asked for along the same dates.
"""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.library.lacks import lacks_of_folder
from personalscraper.app.owed.image_marks import ImageMarks
from personalscraper.app.owed.model import DAY_S, HOUR_S, Attempt, Outcome, OwedContext, OwedKind, OwedMedium, owed_part
from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from personalscraper.scraper.missing_images import repair_missing_image

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

__all__ = ["IMAGES"]

#: How long one reading serves every kind: the pass asks the same folder once a kind, and a reading decodes images.
_READ_SERVES_S: Final = 30 * 60.0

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


def _worst(said: list[StepReason]) -> Attempt:
    """Say one outcome for every image of a part still missing after a try.

    Args:
        said: Why each is still missing.

    Returns:
        A failure, or no provider that could be asked, is tried along the ladder, which ends; a disk or a journal that
        refuses is a wait; else no provider has any.
    """
    causes = {str(one.params.get("cause")): one for one in said}
    detail = ", ".join(sorted(f"{cause} ({one.params.get('errorClass', '')})" for cause, one in causes.items()))
    if not causes.keys() - {"gone"}:
        # Its episode's file went meanwhile: nothing is owed for it.
        return Attempt(Outcome.OBTAINED)
    if causes.keys() & {"failed", "unasked"}:
        return Attempt(Outcome.FAILED, detail)
    if causes.keys() <= {"none", "gone"}:
        return Attempt(Outcome.NOTHING, detail)
    return Attempt(Outcome.UNANSWERED, detail)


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
        reasons = _missing(context.config, medium)
        missing = _of_part(reasons, part)
        _read.pop(medium.folder, None)
        if not missing:
            return Attempt(Outcome.UNANSWERED if _unjudged(reasons, part) else Outcome.OBTAINED)
        if part is MissingPart.EPISODE_NFO:
            context.ask_rescrape(medium.item.item_id)
            return Attempt(Outcome.ASKED, f"{len(missing)} episode sheets")
        said = [
            still
            for one in missing
            if (
                still := repair_missing_image(
                    medium.folder,
                    part,
                    config=context.config,
                    registry=context.registry,
                    journal=context.journal,
                    season=_number(one, "season"),
                    episode=_number(one, "episode"),
                )
            )
            is not None
        ]
        return _worst(said) if said else Attempt(Outcome.OBTAINED)

    if part is MissingPart.EPISODE_NFO:
        # The rescrape writes every sheet its catalogue can: what three of them left will not come.
        return OwedKind(
            id=kind, lane="rescrape", obtain=obtain, lacks=lacks, retries=lambda _: (HOUR_S, DAY_S, 7 * DAY_S)
        )
    return OwedKind(id=kind, lane="images", obtain=obtain, lacks=lacks)


IMAGES: Final[tuple[OwedKind, ...]] = (
    _image(OwedKindId.POSTER, MissingPart.POSTER),
    _image(OwedKindId.LANDSCAPE, MissingPart.LANDSCAPE),
    _image(OwedKindId.SEASON_POSTER, MissingPart.SEASON_POSTER),
    _image(OwedKindId.EPISODE_IMAGE, MissingPart.EPISODE_IMAGE),
    _image(OwedKindId.EPISODE_NFO, MissingPart.EPISODE_NFO),
)
