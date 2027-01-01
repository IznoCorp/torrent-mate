"""The trailer a filed medium is owed: its download asked again, straight into the medium's folder."""

from __future__ import annotations

import importlib
from dataclasses import fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.app.owed.model import (
    DAY_S,
    HOUR_S,
    TRAILER_LANE,
    Attempt,
    Outcome,
    OwedContext,
    OwedKind,
    OwedMedium,
)
from personalscraper.core import MediaType
from personalscraper.core.completeness import trailer_present
from personalscraper.core.media_types import trailer_folders_in, trailers_in_folder
from personalscraper.lock import FolderBusy
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import season_number_from_dir
from personalscraper.nfo_utils import glob_nfo_candidates
from personalscraper.owed import OwedKindId
from personalscraper.trailers.orchestrator import TrailersOrchestrator
from personalscraper.trailers.scanner import ScanItem
from personalscraper.trailers.state import TrailerStateLocked, TrailerStateStore, make_state_key

if TYPE_CHECKING:
    from personalscraper.app.tunnels.repository import TunnelRepository
    from personalscraper.conf.models.config import Config

__all__ = ["TRAILER", "say_trailers_came"]

log = get_logger("app.owed.trailer")

#: The finder remembers for seven days that nothing was found: asked sooner, it answers without looking.
_FINDER_REMEMBERS_S: Final = 8 * DAY_S

#: What the trailer download says when the medium holds its trailer.
_THERE: Final = frozenset({"downloaded", "already_present", "already_present_on_disk"})
#: What it says when YouTube, or the breaker before it, refuses the machine whatever the medium.
_REFUSED: Final = frozenset({"bot_detected", "circuit_open", "youtube_paused"})


def _lacks(config: Config, medium: OwedMedium) -> bool | None:
    """Whether the folder holds no trailer, by the one rule of the placement.

    Args:
        config: The configuration.
        medium: The medium.

    Returns:
        It; ``None`` when the folder cannot be read.
    """
    try:
        next(medium.folder.iterdir(), None)
        if not trailer_present(medium.folder, "tvshow" if medium.item.kind == "show" else "movie"):
            return True
        return medium.item.kind == "show" and bool(_seasons_owed(medium.folder))
    except OSError:
        return None


def _seasons_owed(show: Path) -> list[int]:
    """The seasons that had a trailer and hold none: their ``Trailers/`` folder is there, empty of any.

    A season never given one has no such folder, and is not asked for.

    Args:
        show: The show's folder.

    Returns:
        Their numbers, in order.

    Raises:
        OSError: A folder cannot be read.
    """
    owed = []
    for season in show.iterdir():
        number = season_number_from_dir(season.name)
        # By the one spelling a season's trailer is written under: another would stay owed for ever.
        if number is None or season.name != f"Saison {number:02d}":
            continue
        folders = trailer_folders_in(season)
        if folders and not any(trailers_in_folder(one) for one in folders):
            owed.append(number)
    return sorted(owed)


def say_trailers_came(tunnels: TunnelRepository) -> int:
    """Close the trailer's line of the journeys that filed their medium without it, where the folder now holds one.

    The folder is asked, not the retry: a person may have put it there.

    Args:
        tunnels: The journeys.

    Returns:
        How many were closed.
    """
    came = 0
    for tunnel in tunnels.ended_without_trailer():
        folder = Path(str(tunnel.filed_path))
        kind: Literal["movie", "tvshow"] = "tvshow" if (folder / "tvshow.nfo").is_file() else "movie"
        try:
            there = trailer_present(folder, kind)
        except OSError:
            # A disk away says nothing: the next look will.
            continue
        if there:
            tunnels.trailer_came(tunnel.id)
            came += 1
    if came:
        log.info("owed.trailers_said", journeys=came)
    return came


def _scan_item(medium: OwedMedium) -> ScanItem:
    """The medium as the trailer download takes it.

    Args:
        medium: The medium.

    Returns:
        It, by every id it holds that the download reads.
    """
    item = medium.item
    ids = {name: str(value) for name, value in item.ids.items()}
    show = medium.folder / "tvshow.nfo"
    sheet = show if item.kind == "show" else next(iter(glob_nfo_candidates(medium.folder)), None)
    facts: dict[str, Any] = {
        "path": medium.folder,
        "media_type": "tvshow" if item.kind == "show" else "movie",
        "title": item.title,
        "year": item.year,
        "tmdb_id": ids.get("tmdb"),
        "imdb_id": ids.get("imdb"),
        "tvdb_id": ids.get("tvdb"),
        "nfo_path": sheet if sheet is not None and sheet.is_file() else None,
    }
    taken = {field.name for field in fields(ScanItem)}
    return ScanItem(**{name: value for name, value in facts.items() if name in taken})


def _paused_until(state_file: Path) -> float | None:
    """When the pause YouTube imposed ends, where the download keeps one.

    Args:
        state_file: The download's state file, beside which the pause is kept.

    Returns:
        The epoch; ``None`` without a pause, or where the download keeps none.
    """
    try:
        pause = importlib.import_module("personalscraper.trailers.discovery.youtube_pause")
        until = pause.YoutubePause(state_file.with_name("youtube_pause.json")).until()
    except Exception:  # noqa: BLE001 — the pause only refines the lane's own wait
        return None
    if until is None:
        return None
    return float(until.timestamp() if hasattr(until, "timestamp") else until)


def _obtain(context: OwedContext, medium: OwedMedium) -> Attempt:
    """Ask the trailer download for this one medium, in its library folder.

    The download never writes over a trailer, and holds the folder only to place the one it brings. What it remembers
    of an earlier try is dropped first: the dates are kept here.

    Args:
        context: What a try may use.
        medium: The medium.

    Returns:
        What it gave.
    """
    item = _scan_item(medium)
    wanted: list[int | None] = []
    if item.media_type == "tvshow":
        if not trailer_present(medium.folder, "tvshow"):
            wanted.append(None)
        try:
            wanted.extend(_seasons_owed(medium.folder))
        except OSError as exc:
            return Attempt(Outcome.BLOCKED, str(exc))
    attempts = []
    for season in wanted or [None]:
        attempts.append(_download_one(context, replace(item, season_number=season)))
        # The machine refused, or the folder is in use: the rest would meet the same.
        if attempts[-1].outcome in (Outcome.REFUSED, Outcome.BUSY, Outcome.BLOCKED):
            break
    came = any(one.outcome is Outcome.OBTAINED for one in attempts)
    # What came is told of the folder even when another of its trailers did not.
    return replace(next((one for one in attempts if one.outcome is not Outcome.OBTAINED), attempts[0]), came=came)


def _download_one(context: OwedContext, item: ScanItem) -> Attempt:
    """Ask the trailer download for one trailer of a medium: its own, or a season's.

    Args:
        context: What a try may use.
        item: The medium or the season, as the download takes it.

    Returns:
        What it gave.
    """
    config = context.config
    state_file = Path(str(config.trailers.state_file))
    key = make_state_key(
        media_type=MediaType.from_legacy(item.media_type),
        ids={"tmdb": item.tmdb_id, "tvdb": item.tvdb_id, "imdb": item.imdb_id},
        title=item.title,
        year=item.year,
        season_number=item.season_number,
        path=item.path,
    )
    download = TrailersOrchestrator(
        config, None, event_bus=context.event_bus, registry=context.registry, holding=context.holding
    )
    try:
        TrailerStateStore(state_file=state_file).clear(key)
        download.run(items=[item])
    except (TrailerStateLocked, FolderBusy) as exc:
        return Attempt(Outcome.BUSY, str(exc))

    said = next((reason or status for _, status, reason in download.item_results), None)
    failures = {kind: notes for _, kind, notes in download.failed_items}
    detail = " ".join(part for part in (said, *failures.values()) if part) or None
    if said in _THERE:
        return Attempt(Outcome.OBTAINED)
    if said in _REFUSED:
        return Attempt(Outcome.REFUSED, detail, until=_paused_until(state_file))
    if said == "no_trailer":
        return Attempt(Outcome.NOTHING)
    if said == "skipped_by_filter":
        return Attempt(Outcome.BLOCKED, "the disk has no room for a trailer", disk_full=True)
    # A search that failed says nothing of the trailer.
    if said is None and "unanswered" in failures:
        return Attempt(Outcome.UNANSWERED, detail)
    return Attempt(Outcome.FAILED, detail or "the download said nothing")


def _days(config: Config) -> tuple[float, ...]:
    """The configured waits.

    Args:
        config: The configuration.

    Returns:
        ``trailers.retry_after_days``, in seconds.
    """
    return tuple(days * DAY_S for days in config.trailers.retry_after_days)


TRAILER: Final = OwedKind(
    id=OwedKindId.TRAILER,
    lane=TRAILER_LANE,
    obtain=_obtain,
    lacks=_lacks,
    holds_folder=False,
    enabled=lambda config: config.trailers.enabled,
    # A refusal often lasts a few hours: two tries the same day, then the configured days.
    retries=lambda config: (3 * HOUR_S, 12 * HOUR_S, *_days(config)),
    none_found=lambda config: tuple(max(wait, _FINDER_REMEMBERS_S) for wait in _days(config)),
)
