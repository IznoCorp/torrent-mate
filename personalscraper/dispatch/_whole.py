"""The whole-work guard of a filing that replaces library videos: the file IS the work, not only OF the work.

:mod:`personalscraper.dispatch._identity` proves which work the arriving medium is; a bonus, a trailer or one disc of
two carries the very same ids. Before anything is destroyed, the length of what arrives is compared to the length of
what it would destroy (:func:`~personalscraper.core.whole_work.doubt_of`): on a doubt nothing is filed, both stay,
and the card says it. Neither the size nor the quality is ever looked at: the last copy to arrive replaces a better
one, which is the operator's wish.

WHICH FILE IS JUDGED AGAINST WHICH. A film: the film that arrives, its parts added up, against the film held, its parts
added up. A show: each episode file that arrives, on its own, against the length its episodes have in the files it
destroys: all of it for a file of the same episodes, its share for one that held more (a double's half), their sum
where it takes the place of several. One bad file holds the show. A file that destroys nothing is not judged: a double
too short for the singles it names, or cut, goes beside them (:mod:`personalscraper.dispatch.doubles`). A part takes
the place of the same part alone.

WHERE THE SOUND OR THE SUBTITLES OF AN ARRIVAL GO ON after its pictures, the pictures are compared too: nothing in the
file proves they are all there, a held copy whose own go further says that they may not be.

It is part of each family's guard, so the supervised journeys, the hand commands and the relaunch all pass through it,
the dry run included, and a journey asks it again under the folder's lock.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_sample_path, is_trailer_path
from personalscraper.core.video_length import (
    LIBRARY_BLOCKS,
    Damage,
    damage_of_arrival,
    empty_part,
    outlasted,
    pictures_minutes,
    played_minutes,
    shows_less,
    video_minutes,
)
from personalscraper.core.whole_work import Doubt, doubt_of, is_named_part, part_suffix, same_parts
from personalscraper.dispatch._types import GuardVeto
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import film_runtime
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

__all__ = ["replacing", "shorter_merge", "shorter_replace"]

log = get_logger("dispatcher.whole")

#: A season and an episode.
_Episode = tuple[int, int]


def _films_in(movie_dir: Path) -> list[Path]:
    """The videos at a film folder's root that are its film, or its parts.

    Args:
        movie_dir: The folder.

    Returns:
        Them, sorted.

    Raises:
        OSError: It cannot be listed.
    """
    return sorted(
        one
        for one in movie_dir.iterdir()
        if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and not one.name.startswith(".")
        and not is_trailer_path(movie_dir, one)
        and not is_sample_path(movie_dir, one)
        and one.is_file()
    )


def _together(videos: Sequence[Path], minutes: Callable[[Path], float | None]) -> float | None:
    """The length of one film several files may hold.

    Args:
        videos: Its files: the parts of it, or copies.
        minutes: What reads one.

    Returns:
        The sum of the parts, else the longest copy; ``None`` when nothing could tell one, 0 when one part is no video.
    """
    lengths = [minutes(one) for one in videos]
    if None in lengths:
        return None
    known = [length or 0.0 for length in lengths]
    if same_parts([one.stem for one in videos]) is not None:
        return sum(known) if all(known) else 0.0
    return max(known)


def _veto(staged: Path, doubt: Doubt, arriving: Path, held: Path, new: float | None, old: float | None) -> GuardVeto:
    """Word the refusal.

    Args:
        staged: The staged medium.
        doubt: Why.
        arriving: The staged video.
        held: The library's video that would go.
        new: The arriving length.
        old: The held one, or its share of it, or the work's runtime when it cannot be read.

    Returns:
        The refusal: both lengths, or which of the two files could not be read.
    """
    log.warning(
        "dispatch.not_whole", staged=str(arriving), held=str(held), doubt=doubt.value, minutes=new, held_minutes=old
    )
    if doubt is not Doubt.SHORTER or not new or not old:
        # Our failure to read is worth another try; an arrival that is cut is not.
        cause = "held" if new else "arrival" if new == 0 else "arrival_unmeasured"
        shown = doubt is Doubt.ARRIVAL_UNREAD and bool(new)  # it reads whole, and shows less than the copy held
        if shown or (cause == "arrival" and damage_of_arrival(arriving) is Damage.OUTLASTED):
            cause = "arrival_outlasted"
        unread = held if new and not shown else arriving
        return GuardVeto(
            f"Not filed: {unread.name} cannot be read to its end, nothing is replaced ({cause})",
            StepReason(
                StepReasonCode.DISPATCH_LENGTH_UNREAD, {"name": staged.name, "file": unread.name, "cause": cause}
            ),
        )
    params: dict[str, ReasonParam] = {
        **{"name": staged.name, "file": held.name},
        **{"minutes": max(1, round(new)), "expected": max(1, round(old))},
    }
    if empty_part(held, blocks=LIBRARY_BLOCKS):  # neither is whole: another version is what is needed
        params["held"] = "damaged"
    return GuardVeto(
        f"Not filed: what arrives is much shorter than {held.name} ({params['minutes']} min against "
        f"{params['expected']})",
        StepReason(StepReasonCode.DISPATCH_SHORTER_KEPT, params),
    )


def _part_of_another(arriving: Sequence[Path], held: Iterable[Path]) -> bool:
    """Whether what arrives is one part of a work, and would destroy something else than that very part.

    Args:
        arriving: The files of one arriving work.
        held: What it would destroy.

    Returns:
        Whether it is.
    """
    if len(arriving) != 1 or not is_named_part(arriving[0].stem):
        return False
    return any(part_suffix(one.stem) != part_suffix(arriving[0].stem) for one in held)


def shorter_replace(staging_dir: Path, target_dir: Path) -> GuardVeto | None:
    """Refuse a film's replace by a video too short to be the film held, or not known to be whole.

    Args:
        staging_dir: The staged film.
        target_dir: The library folder the replace would destroy.

    Returns:
        The refusal, a folder that cannot be listed included; ``None`` when it may proceed.
    """
    try:
        arriving, held = _films_in(staging_dir), _films_in(target_dir)
    except OSError as exc:
        log.warning("dispatch.lengths_unlisted", staged=str(staging_dir), target=str(target_dir), error=str(exc))
        return GuardVeto(
            f"Not replaced: {staging_dir} or {target_dir} cannot be listed, what it holds is unknown",
            StepReason(StepReasonCode.DISPATCH_FOLDER_UNLISTED, {"name": staging_dir.name, "path": str(target_dir)}),
        )
    if not arriving or not held:
        return None  # nothing to compare
    new, old, runtime = _together(arriving, played_minutes), _together(held, video_minutes), film_runtime(staging_dir)
    doubt = Doubt.SHORTER if _part_of_another(arriving, held) else doubt_of(new, old, runtime, parts=len(arriving) > 1)
    if doubt is None and any(map(outlasted, arriving)):
        less = shows_less(_together(arriving, pictures_minutes), _together(held, pictures_minutes))
        doubt = Doubt.ARRIVAL_UNREAD if less else None
    return _veto(staging_dir, doubt, arriving[0], held[0], new, old or runtime) if doubt else None


def _episodes_in(video: Path) -> frozenset[_Episode]:
    """The episodes a video covers, as the merge reads its name.

    Args:
        video: It.

    Returns:
        Them; the marked ones when the name says more than can be read.
    """
    from personalscraper.dispatch._item import _covered_episodes  # noqa: PLC0415 — it imports the guards' callers

    return frozenset(_covered_episodes(video.name) or _covered_episodes(video.name, marked_only=True) or ())


@dataclass(frozen=True)
class _Work:
    """One episode, or one file of several: a video, or the parts of one, all there.

    Attributes:
        files: The videos.
        episodes: What they cover.
    """

    files: tuple[Path, ...]
    episodes: frozenset[_Episode]


def _works(videos: Iterable[Path]) -> list[_Work]:
    """Put the parts of one work together, every other video being one alone.

    Args:
        videos: The videos.

    Returns:
        The works.
    """
    alike: dict[tuple[Path, frozenset[_Episode], bool], list[Path]] = {}
    for one in videos:
        alike.setdefault((one.parent, _episodes_in(one), part_suffix(one.stem) is not None), []).append(one)
    works: list[_Work] = []
    for (_, episodes, _), files in alike.items():
        parts = len(files) > 1 and same_parts([one.stem for one in files]) is not None
        works += [_Work(tuple(files), episodes)] if parts else [_Work((one,), episodes) for one in files]
    return works


def _expected(episodes: frozenset[_Episode], rivals: Sequence[tuple[_Work, float | None]]) -> float | None:
    """How long the episodes of an arriving file are in what it destroys.

    A held file gives each of its episodes an equal share of its length; an episode held twice, alone and in a double,
    is counted once, at its longest; one held nowhere is taken to be as long as the others.

    Args:
        episodes: What the arriving file covers; none when its name does not say, its rival then bearing its name.
        rivals: The works it destroys, each with its length.

    Returns:
        It; ``None`` when nothing could tell the length of one of them, 0 when none is a readable video.
    """
    if any(length is None for _, length in rivals):
        return None
    if not episodes:
        return max(length or 0.0 for _, length in rivals)
    shares: dict[_Episode, float] = {}
    for work, length in rivals:
        for one in work.episodes & episodes:
            shares[one] = max(shares.get(one, 0.0), (length or 0.0) / len(work.episodes))
    known = [share for share in shares.values() if share]
    return sum(known) / len(known) * len(episodes) if known else 0.0


def _rivalries(staging_dir: Path, target_dir: Path) -> list[tuple[_Work, list[_Work]]]:
    """Tell which arriving episode files take the place of library ones.

    Args:
        staging_dir: The staged show.
        target_dir: The library folder the merge would write into.

    Returns:
        Each such work with those it takes the place of.
    """
    from personalscraper.dispatch._item import (  # noqa: PLC0415 — as above
        _covered_episodes,
        _is_library_content,
        _merge_impact,
    )
    from personalscraper.scraper.episode_manager import may_be_another_special  # noqa: PLC0415 — idem
    from personalscraper.verify.unplaced import is_unplaced, unplaced_entries  # noqa: PLC0415 — idem

    leave = unplaced_entries(staging_dir)
    destroyed, _ = _merge_impact(staging_dir, target_dir, leave)
    if not destroyed:
        return []
    below = [one.relative_to(staging_dir) for one in sorted(staging_dir.rglob("*")) if one.is_file()]
    arriving = [staging_dir / one for one in below if _is_library_content(one) and not is_unplaced(one, leave)]
    brought: frozenset[_Episode] = frozenset().union(*map(_episodes_in, arriving))
    # A library file holding more than what arrives stays (``purge_episode_conflicts``): nothing takes its place.
    going = _works(
        one
        for one in destroyed
        if (staging_dir / one.relative_to(target_dir)).exists()
        or ((covered := _covered_episodes(one.name)) and brought.issuperset(covered))
    )

    def takes_the_place(new: _Work, old: _Work) -> bool:
        """Whether an arriving work is one of those a held one goes for: same season folder, an episode of it."""
        at, held_at = (one.files[0].relative_to(root) for one, root in ((new, staging_dir), (old, target_dir)))
        if at == held_at:
            return True
        return (
            at.parent == held_at.parent
            and bool(new.episodes & old.episodes)
            and not may_be_another_special(at.name, held_at.name)
        )

    met = ((new, [old for old in going if takes_the_place(new, old)]) for new in _works(arriving))
    return [(new, rivals) for new, rivals in met if rivals]


def shorter_merge(staging_dir: Path, target_dir: Path) -> GuardVeto | None:
    """Refuse a show's merge when one of its videos is not known to be as whole as what it would destroy.

    Args:
        staging_dir: The staged show.
        target_dir: The library folder the merge would write into.

    Returns:
        The refusal, of the first such video; ``None`` when the merge may proceed.
    """
    for new, rivals in _rivalries(staging_dir, target_dir):
        first, held = new.files[0], [one for old in rivals for one in old.files]
        length = _together(new.files, played_minutes)
        expected = _expected(new.episodes, [(old, _together(old.files, video_minutes)) for old in rivals])
        doubt = (
            Doubt.SHORTER if _part_of_another(new.files, held) else doubt_of(length, expected, parts=len(new.files) > 1)
        )
        if doubt is None and any(map(outlasted, new.files)):
            there = _expected(new.episodes, [(old, _together(old.files, pictures_minutes)) for old in rivals])
            doubt = Doubt.ARRIVAL_UNREAD if shows_less(_together(new.files, pictures_minutes), there) else None
        if doubt is not None:
            return _veto(staging_dir, doubt, first, held[0], length, expected)
    return None


def replacing(staging_dir: Path, target_dir: Path, *, show: bool) -> frozenset[Path]:
    """The arriving videos that take the place of library ones: a broken one among them is never filed.

    Args:
        staging_dir: The staged medium.
        target_dir: Its library folder.
        show: Whether it is a show.

    Returns:
        Them, by path below the staged folder.

    Raises:
        OSError: A folder cannot be listed.
    """
    if show:
        videos = [one for new, _ in _rivalries(staging_dir, target_dir) for one in new.files]
    else:
        videos = _films_in(staging_dir) if _films_in(target_dir) else []
    return frozenset(one.relative_to(staging_dir) for one in videos)
