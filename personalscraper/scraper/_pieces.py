"""The pieces among what the staging holds of a work: a bonus, a part whose others are missing, a cut-off copy.

Asked BEFORE anything is renamed: the scrape gives a file its work's name, and « 1917.2019.BONUS » once named « 1917 »
is told from the film by nobody. A piece keeps its name and stays in the staging, said; the parts of one work, all
there, are named as Plex joins them (« Title - cd1 », « S01E01 - Title - pt1 »). The rules are
:mod:`personalscraper.core.whole_work`'s.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from personalscraper.core.media_types import SUBTITLE_EXTENSIONS
from personalscraper.core.video_length import outlasted_short_of, played_minutes, video_minutes
from personalscraper.core.whole_work import (
    WHOLE_EPISODE,
    WHOLE_FILM,
    Doubt,
    Piece,
    Said,
    after_year,
    complete_parts,
    doubt_of,
    is_named_part,
    is_piece,
    part_suffix,
    said_by,
    same_parts,
)
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper._root_videos import rename_video, root_feature_videos
from personalscraper.scraper._shared import ScrapeResult, _find_video_file

__all__ = [
    "EpisodePieces",
    "FilmVideos",
    "episode_pieces",
    "film_videos",
    "in_parts",
    "name_parts",
    "piece_reason",
    "subtitles_of",
    "whole_copies",
]

log = get_logger("scraper")

#: Under this share of its film's runtime, a video nothing names is no film: the shortest of the library is at 0.71 of a
#: placeholder. A short film's runtime is rounded: it is not judged.
_NO_FILM_SHARE: Final = 1 / 3
_LONG_FILM_MINUTES: Final = 40

#: An episode the scrape has named: its words are its title's.
_PLACED_RE: Final = re.compile(r"^S\d{2,4}E\d{2,4}(?:-E\d{2,4})?\s*-\s", re.IGNORECASE)


def piece_reason(
    name: str | None, video: Path, piece: Piece, minutes: float | None, expected: float | None
) -> StepReason:
    """Say why a video was not taken for its work.

    Args:
        name: The staged medium's name; ``None`` where the step's report adds it.
        video: The video.
        piece: What it is.
        minutes: Its length.
        expected: The work's; ``None`` when nobody knows it.

    Returns:
        The reason, with the lengths known.
    """
    params: dict[str, ReasonParam] = {"file": video.name, "cause": piece.value}
    if name is not None:
        params["name"] = name
    if minutes:
        params["minutes"] = max(1, round(minutes))
    if expected:
        params["expected"] = round(expected)
    log.warning("work_piece_held", filename=video.name, piece=piece.value, minutes=minutes, expected=expected)
    return StepReason(StepReasonCode.SCRAPE_PIECE_HELD, params)


@dataclass(frozen=True)
class FilmVideos:
    """What a staged film's folder holds of it.

    Attributes:
        held: Why it is not the film; ``None`` when nothing says so.
        parts: The film's parts in order, when it is in several files and all are there.
        aside: The bonuses that lie beside the film.
    """

    held: StepReason | None = None
    parts: tuple[Path, ...] = ()
    aside: tuple[Path, ...] = ()


def film_videos(
    movie_dir: Path, titles: Iterable[str | None], years: Iterable[int | None], runtime: float | None
) -> FilmVideos:
    """Read whether a staged folder holds the whole film.

    Args:
        movie_dir: The folder, its files under the names they came with.
        titles: The titles the film is known by.
        years: Its years.
        runtime: Its length; ``None`` or 0 when the provider has none.

    Returns:
        What it holds. A folder of several videos that are not the film's parts is left to
        :func:`~personalscraper.scraper._root_videos.settle_root_videos`, which removes none it cannot prove.
    """
    try:
        videos = root_feature_videos(movie_dir)
    except OSError:
        return FilmVideos()  # ``settle_root_videos`` says it
    if not videos and (nested := _find_video_file(movie_dir)) is not None:
        videos = [nested]
    known = tuple(titles)
    dates = tuple(years)
    said = {one: said_by(after_year(one.stem, dates), known, film=one.stem) for one in videos}
    if not videos or (len(videos) > 1 and not any(said.values())):
        return FilmVideos()
    minutes = {one: video_minutes(one) for one in videos}
    # A bonus left from another day never holds back the film that arrives beside it.
    aside = tuple(
        one
        for one, kind in said.items()
        if kind and kind.kind is Piece.BONUS and is_piece(kind, minutes[one], runtime, WHOLE_FILM)
    )
    if aside and len(aside) < len(videos):
        videos = [one for one in videos if one not in aside]
        said = {one: said[one] for one in videos}
    else:
        aside = ()
    if parts := complete_parts(said, minutes, runtime, WHOLE_FILM):
        return FilmVideos(parts=tuple(parts), aside=aside)
    if len(videos) > 1:
        if all(one is not None and one.kind is Piece.PART for one in said.values()):
            total = [length for length in minutes.values() if length]
            return FilmVideos(piece_reason(movie_dir.name, videos[0], Piece.PART, sum(total), runtime))
        return FilmVideos(aside=aside)
    (video,) = videos
    named = said[video]
    if named is not None and is_piece(named, minutes[video], runtime, WHOLE_FILM):
        return FilmVideos(piece_reason(movie_dir.name, video, named.kind, minutes[video], runtime))
    length = minutes[video]
    if length and runtime and runtime >= _LONG_FILM_MINUTES and length < _NO_FILM_SHARE * runtime:
        return FilmVideos(piece_reason(movie_dir.name, video, Piece.SHORT, length, runtime))
    return FilmVideos(aside=aside)


def subtitles_of(video: Path) -> list[Path]:
    """The subtitles that bear a video's name, beside it.

    Args:
        video: It.

    Returns:
        Them.
    """
    return [
        one
        for one in video.parent.iterdir()
        if one.suffix.lstrip(".").lower() in SUBTITLE_EXTENSIONS
        and re.match(rf"{re.escape(video.stem)}(?![\w])", one.name)
    ]


def name_parts(parts: Sequence[Path], title: str, result: ScrapeResult, *, dry_run: bool) -> bool:
    """Name a film's parts as Plex joins them, each with the subtitles that bear its name.

    Nothing is written over: a name taken leaves the part as it is, said.

    Args:
        parts: Them, in order.
        title: The film's file name, without a part.
        result: The scrape's result, given what could not be renamed.
        dry_run: Rename nothing.

    Returns:
        Whether every part bears its name now.
    """
    whole = True
    for number, part in enumerate(parts, start=1):
        stem = f"{title} - cd{number}"
        if part.stem == stem or dry_run:
            continue
        beside = subtitles_of(part)
        if rename_video(part, part.with_name(f"{stem}{part.suffix}"), result) == part:
            whole = False
            continue
        for one in beside:
            rename_video(one, one.with_name(f"{stem}{one.name[len(part.stem) :]}"), result)
    return whole


@dataclass
class EpisodePieces:
    """What the staged videos of a show hold that is no whole episode.

    Attributes:
        held: Why each piece keeps its name and its place.
        parts: What the name of each part of a whole episode ends with (« - pt1 »).
    """

    held: dict[Path, StepReason] = field(default_factory=dict)
    parts: dict[Path, str] = field(default_factory=dict)


def _runtime_of(span: tuple[int, int, int], episodes: Mapping[tuple[int, int], Mapping[str, Any]]) -> float | None:
    """How long the episodes of a file run together.

    Args:
        span: Its season, its first and its last episode.
        episodes: The provider's episodes.

    Returns:
        It; ``None`` when one of them has no runtime.
    """
    season, first, last = span
    each = [episodes.get((season, number), {}).get("runtime_minutes") for number in range(first, last + 1)]
    return float(sum(one for one in each if one)) if all(each) else None


def episode_pieces(
    videos: Iterable[Path],
    episodes: Mapping[tuple[int, int], Mapping[str, Any]],
    share: tuple[float, float] = WHOLE_EPISODE,
) -> EpisodePieces:
    """Read which videos of a show are pieces of an episode, and which are the parts of a whole one.

    Only a name that says a piece is looked at, and its length then: nothing is read of any other file. A name the
    scrape gave says a title, and a part only beside its others. A special may be the bonus itself. A whole episode that
    arrives beside its parts, and parts that arrive beside it, take no place: they wait for the others to be filed.

    Args:
        videos: Them, under the names they came with.
        episodes: The provider's, by ``(season, episode)``.
        share: The shares of the runtimes these give between which an episode is whole.

    Returns:
        The pieces.
    """
    from personalscraper.scraper.episode_manager import (  # noqa: PLC0415 — it asks this module in turn
        episode_name_span,
        title_after_episode,
    )

    found = EpisodePieces()
    placed: dict[tuple[tuple[int, int, int], Path], list[Path]] = {}
    said: dict[tuple[int, int, int], dict[Path, Said]] = {}
    arrived: dict[tuple[int, int, int], list[Path]] = {}
    for video in videos:
        span = episode_name_span(video.name)
        if span is None:
            continue
        if _PLACED_RE.match(video.name):
            placed.setdefault((span, video.parent), []).append(video)
            continue
        arrived.setdefault(span, []).append(video)
        told = episodes.get(span[:2], {})
        one = said_by(title_after_episode(video.stem) or "", (told.get("title"), told.get("original_title")))
        if one is not None and not (span[0] == 0 and one.kind is Piece.BONUS):
            said.setdefault(span, {})[video] = one
    for (span, _), group in placed.items():
        if same_parts([one.stem for one in group]) is not None:
            found.parts.update({one: part_suffix(one.stem) or "" for one in group})
            for video in arrived.get(span, ()):
                length, runtime = video_minutes(video), _runtime_of(span, episodes)
                found.held[video] = piece_reason(None, video, Piece.BESIDE, length, runtime)
    for span, named in said.items():
        runtime = _runtime_of(span, episodes)
        minutes = {video: video_minutes(video) for video in named}
        of_parts = {video: one for video, one in named.items() if one.kind is Piece.PART}
        if parts := complete_parts(of_parts, minutes, runtime, share):
            if any(one not in named for one in arrived[span]) or any(at == span for at, _ in placed):
                total = sum(one or 0 for one in minutes.values())
                found.held.update({one: piece_reason(None, one, Piece.BESIDE, total, runtime) for one in parts})
            else:
                found.parts.update({video: f" - pt{number}" for number, video in enumerate(parts, start=1)})
        for video, one in named.items():
            if video not in found.parts and video not in found.held and is_piece(one, minutes[video], runtime, share):
                found.held[video] = piece_reason(None, video, one.kind, minutes[video], runtime)
    return found


def _covered(video: Path) -> frozenset[tuple[int, int]]:
    """The episodes a video covers.

    Args:
        video: It.

    Returns:
        Them; none when its name does not say.
    """
    from personalscraper.scraper.episode_manager import episode_name_span  # noqa: PLC0415 — as above

    span = episode_name_span(video.name)
    return frozenset() if span is None else frozenset((span[0], one) for one in range(span[1], span[2] + 1))


def whole_copies(copies: Sequence[Path], filed: Path | None = None) -> tuple[list[Path], list[StepReason]]:
    """The copies of one episode that may take another's place, each judged against those it would destroy.

    Those are the one already filed, or, when none is, the other copies that hold no more episodes than it: a double is
    never measured against a single, but against what the single is of it. Every length is read only when one could be
    lost.

    Args:
        copies: Those in the staging.
        filed: The one already filed, which the newest would replace.

    Returns:
        Them, and why each other one is not.
    """
    kept: list[Path] = []
    reasons: list[StepReason] = []
    for one in copies:
        its = _covered(one)
        others = (
            [filed] if filed is not None else [o for o in copies if o != one and _covered(o) and _covered(o) <= its]
        )
        reason = None
        for other in others:
            minutes, share = played_minutes(one), len(its) / max(1, len(_covered(other)))
            held = video_minutes(other)
            doubt = doubt_of(minutes, held and held * (share or 1))
            if doubt is None and outlasted_short_of(one, other, share or 1):
                doubt = Doubt.ARRIVAL_UNREAD
            if doubt is not None:
                piece = Piece.SHORT if doubt is Doubt.SHORTER else Piece.UNREAD
                reason = piece_reason(None, one, piece, minutes, held)
                break
        if reason is None:
            kept.append(one)
        else:
            reasons.append(reason)
    return kept, reasons


def in_parts(videos: Iterable[Path]) -> bool:
    """Whether some placed files are parts of one episode, or one of them is.

    Args:
        videos: Them.

    Returns:
        Whether they are.
    """
    stems = [one.stem for one in videos]
    return any(map(is_named_part, stems)) or same_parts(stems) is not None
