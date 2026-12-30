"""The whole-work guard of a filing that replaces library videos: the file IS the work, not only OF the work.

:mod:`personalscraper.dispatch._identity` proves which work the arriving medium is; a bonus, a trailer or one disc of
two carries the very same ids. Before anything is destroyed, the length of what arrives is compared to the length of
what it would destroy (:func:`~personalscraper.core.whole_work.much_shorter`): on a doubt nothing is filed, both stay,
and the card gives both lengths. Neither the size nor the quality is ever looked at: the last copy to arrive replaces a
better one, which is the operator's wish.

It is part of each family's guard, so the supervised journeys, the hand commands and the relaunch all pass through it,
the dry run included, and a journey asks it again under the folder's lock.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_sample_path, is_trailer_path
from personalscraper.core.video_length import video_minutes
from personalscraper.core.whole_work import much_shorter, same_parts
from personalscraper.dispatch._types import GuardVeto
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import film_runtime
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

__all__ = ["shorter_merge", "shorter_replace"]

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


def _together(videos: Sequence[Path]) -> float | None:
    """The length of one work several files may hold.

    Args:
        videos: Its files: the parts of it, or copies.

    Returns:
        The sum of the parts when they are all there, else the longest; ``None`` when none can be read.
    """
    lengths = [video_minutes(one) for one in videos]
    known = [length for length in lengths if length]
    if not known:
        return None
    if len(known) == len(lengths) and same_parts([one.stem for one in videos]) is not None:
        return sum(known)
    return max(known)


def _veto(staged: Path, held: Path, new: float | None, old: float | None) -> GuardVeto:
    """Word the refusal, both lengths in it.

    Args:
        staged: The staged medium.
        held: The library's video that would go.
        new: The arriving length.
        old: The held one, or the work's runtime when it cannot be read.

    Returns:
        The refusal.
    """
    params: dict[str, ReasonParam] = {"name": staged.name, "file": held.name}
    if new:
        params["minutes"] = max(1, round(new))
    if old:
        params["expected"] = max(1, round(old))
    log.warning("dispatch.shorter_kept", staged=str(staged), held=str(held), minutes=new, held_minutes=old)
    lengths = f"{params.get('minutes', '?')} min against {params.get('expected', '?')}"
    return GuardVeto(
        f"Not filed: what arrives is much shorter than {held.name} ({lengths})",
        StepReason(StepReasonCode.DISPATCH_SHORTER_KEPT, params),
    )


def shorter_replace(staging_dir: Path, target_dir: Path) -> GuardVeto | None:
    """Refuse a film's replace by a video too short to be the film held.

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
    new, old, runtime = _together(arriving), _together(held), film_runtime(staging_dir)
    return _veto(staging_dir, held[0], new, old or runtime) if much_shorter(new, old, runtime) else None


def _episodes_in(video: Path) -> frozenset[_Episode]:
    """The episodes a video covers, as the merge reads its name.

    Args:
        video: It.

    Returns:
        Them; the marked ones when the name says more than can be read.
    """
    from personalscraper.dispatch._item import _covered_episodes  # noqa: PLC0415 — it imports the guards' callers

    return frozenset(_covered_episodes(video.name) or _covered_episodes(video.name, marked_only=True) or ())


def _length_of(videos: Iterable[Path]) -> float | None:
    """The length of the episodes several videos hold: each episode's files together, then added up.

    Args:
        videos: Them.

    Returns:
        It; ``None`` when that of an episode cannot be read.
    """
    by_episodes: dict[frozenset[_Episode], list[Path]] = {}
    for one in videos:
        by_episodes.setdefault(_episodes_in(one), []).append(one)
    total = 0.0
    for group in by_episodes.values():
        length = _together(group)
        if length is None:
            return None
        total += length
    return total


def _exchanges(destroyed: Iterable[Path], arriving: Iterable[Path]) -> list[tuple[list[Path], list[Path]]]:
    """Put each library video that would go beside what arrives in its place, those that share an episode together.

    Args:
        destroyed: The library videos the merge destroys.
        arriving: The staged videos it files.

    Returns:
        The pairs: a double is as long as the two episodes it replaces.
    """
    groups: list[tuple[frozenset[_Episode], list[Path], list[Path]]] = []
    for video, new in [*((one, False) for one in destroyed), *((one, True) for one in arriving)]:
        keys = _episodes_in(video)
        joined = [group for group in groups if group[0] & keys]
        groups = [group for group in groups if group not in joined]
        olds, news = [one for group in joined for one in group[1]], [one for group in joined for one in group[2]]
        (news if new else olds).append(video)
        groups.append((keys.union(*(group[0] for group in joined)), olds, news))
    return [(olds, news) for _, olds, news in groups if olds and news]


def shorter_merge(staging_dir: Path, target_dir: Path) -> GuardVeto | None:
    """Refuse a show's merge when one of its videos is too short to be the episode it would destroy.

    Args:
        staging_dir: The staged show.
        target_dir: The library folder the merge would write into.

    Returns:
        The refusal, of the first such episode; ``None`` when the merge may proceed.
    """
    from personalscraper.dispatch._item import (  # noqa: PLC0415 — as above
        _covered_episodes,
        _is_library_content,
        _merge_impact,
    )
    from personalscraper.verify.unplaced import is_unplaced, unplaced_entries  # noqa: PLC0415 — idem

    leave = unplaced_entries(staging_dir)
    destroyed, _ = _merge_impact(staging_dir, target_dir, leave)
    if not destroyed:
        return None
    below = [one.relative_to(staging_dir) for one in sorted(staging_dir.rglob("*")) if one.is_file()]
    arriving = [staging_dir / one for one in below if _is_library_content(one) and not is_unplaced(one, leave)]
    brought: frozenset[_Episode] = frozenset().union(*map(_episodes_in, arriving))
    # A library file holding more than what arrives stays (``purge_episode_conflicts``): nothing takes its place.
    going = [
        one
        for one in destroyed
        if (staging_dir / one.relative_to(target_dir)).exists()
        or ((covered := _covered_episodes(one.name)) and brought.issuperset(covered))
    ]
    for olds, news in _exchanges(going, arriving):
        before, after = _length_of(olds), _length_of(news)
        if much_shorter(after, before):
            return _veto(staging_dir, olds[0], after, before)
    return None
