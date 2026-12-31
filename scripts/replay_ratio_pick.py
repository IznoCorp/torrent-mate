"""Replay past picks with ``acquire.prefer_low_ratio_cost`` off, then on, to judge the setting on figures.

    python scripts/replay_ratio_pick.py --db COPY.db [--config DIR] [--list]

READ-ONLY: it opens the base with SQLite's read-only mode, writes nothing, asks no tracker and no torrent client. It
runs the engine's own pick (``rank_candidates``, then ``order_by_cost``) twice over the candidates each request's last
search stored, under the request's quality profile and the medium's original language, and the configuration's ranking,
accepted audio, size ceilings and freeleech-only trackers as they are TODAY, and the trackers' last readings. So what
differs is the setting's doing alone, and neither side is what was taken then: a ratio has moved since, and a film's
release naming no year is not put behind the others.

The label a tracker put beside a release's name is not stored. A release the audio filter now refuses was kept for that
label (or under an audio accepted then): its request cannot be picked again as it was, and is counted apart.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from personalscraper.acquire._tracker_store import _TrackerObservationSubStore
from personalscraper.acquire._filters import DEFAULT_ACCEPTED_AUDIO, screen
from personalscraper.acquire.cost_limits import BYTES_PER_GIGABYTE, CostLimits, cost_limits_of
from personalscraper.acquire.cost_order import order_by_cost
from personalscraper.acquire.desired import (
    effective_quality,
    quality_profile_from_json,
    source_criteria_from_json,
)
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.acquire.refusals import RefusalCause, WantedKind
from personalscraper.acquire.standing import RatioStanding, seed_time_resolver, tracker_economies
from personalscraper.acquire.store import _write_tx
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.units import ByteSize


@dataclass(frozen=True)
class Change:
    """A request whose pick the setting changes.

    Attributes:
        wanted_id: The request's row.
        kind: What it asks.
        was: The release taken with the setting off.
        now: The one taken with it on.
        reason: Why cost put it first.
    """

    wanted_id: int
    kind: str
    was: TrackerResult
    now: TrackerResult
    reason: str | None


@dataclass
class Report:
    """What the replay found.

    Attributes:
        requests: The requests that hold a pick.
        without_pick: Requests whose stored releases are all refused today: in no figure.
        not_replayable_requests: Requests holding a release whose audio is not told by what is stored: in no figure.
        not_replayable_releases: Those releases.
        changes: Those whose pick changes.
        picks_now: Tracker → picks with the setting off.
        picks_then: The same with it on.
        counted_bytes_now: Tracker → bytes its account counts for those picks, setting off.
        counted_bytes_then: The same with it on.
        unknown: Requests whose cost is unknown on one side: in neither volume.
        disk_bytes_now: What the picks weigh, setting off.
        disk_bytes_then: The same with it on.
    """

    requests: int = 0
    without_pick: int = 0
    not_replayable_requests: int = 0
    not_replayable_releases: int = 0
    changes: list[Change] = field(default_factory=list)
    picks_now: dict[str, int] = field(default_factory=dict)
    picks_then: dict[str, int] = field(default_factory=dict)
    counted_bytes_now: dict[str, int] = field(default_factory=dict)
    counted_bytes_then: dict[str, int] = field(default_factory=dict)
    unknown: int = 0
    disk_bytes_now: int = 0
    disk_bytes_then: int = 0


def open_read_only(path: Path) -> sqlite3.Connection:
    """Open a base that nothing here can write.

    Args:
        path: The base.

    Returns:
        The connection.
    """
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _offered(row: sqlite3.Row) -> TrackerResult:
    """Make a stored candidate the release its tracker offered.

    Args:
        row: The ``wanted_candidate`` row.

    Returns:
        The release.
    """
    quality = parse_title_quality(row["title"])
    freeleech = row["freeleech"]
    return TrackerResult(
        provider=row["provider"],
        tracker_id=str(row["rank"]),
        title=row["title"],
        size=ByteSize(row["size_bytes"]),
        seeders=row["seeders"],
        leechers=0,
        info_hash=row["info_hash"],
        is_freeleech=bool(freeleech),
        freeleech_stated=freeleech is not None,
        is_silverleech=row["download_factor"] == 0.5,
        download_factor=row["download_factor"],
        resolution=row["resolution"],
        source=row["source"],
        language=row["language"],
        codec=quality.get("codec"),
        format=quality.get("format"),
        audio=quality.get("audio"),
    )


def replay(
    conn: sqlite3.Connection,
    *,
    ranking: RankingConfig,
    limits: CostLimits,
    economies: Mapping[str, TrackerEconomyConfig],
    accepted_audio: frozenset[str] = DEFAULT_ACCEPTED_AUDIO,
) -> Report:
    """Pick again, off then on, for every request that holds stored candidates.

    Args:
        conn: The base, read-only.
        ranking: The ranking.
        limits: The size ceilings and freeleech-only trackers.
        economies: Tracker name → its economy, what a ratio stands against.
        accepted_audio: The configuration's accepted audio, for a profile that lists none.

    Returns:
        The report.
    """
    standing = RatioStanding(_TrackerObservationSubStore(conn, _write_tx), economies)
    rows = conn.execute(
        "SELECT w.kind AS kind, w.criteria_json, f.quality_profile_json, f.original_language, c.* "
        "FROM wanted_candidate c JOIN wanted w ON w.id = c.wanted_id "
        "LEFT JOIN followed_series f ON f.id = w.followed_id ORDER BY c.wanted_id, c.rank"
    ).fetchall()
    requests: dict[int, list[sqlite3.Row]] = {}
    for row in rows:
        requests.setdefault(row["wanted_id"], []).append(row)

    report = Report()
    for wanted_id, stored in requests.items():
        kind: WantedKind = stored[0]["kind"]
        language = stored[0]["original_language"]
        profile = effective_quality(
            quality_profile_from_json(stored[0]["quality_profile_json"]),
            source_criteria_from_json(stored[0]["criteria_json"]),
        )
        offered = [_offered(row) for row in stored]
        untold = screen(offered, profile, None, original_language=language, accepted_audio=accepted_audio).refusals.get(
            RefusalCause.LANGUAGE, 0
        )
        if untold:
            report.not_replayable_requests += 1
            report.not_replayable_releases += untold
            continue
        picks = []
        for on in (False, True):
            _, ranked = rank_candidates(
                offered,
                profile,
                None,
                ranking,
                tracker_ratio_state_of=standing.of,
                original_language=language,
                accepted_audio=accepted_audio,
                cost_limits=replace(limits.asked(kind), prefer_low_ratio_cost=on),
                seed_time_of=seed_time_resolver(economies),
            )
            ranked = order_by_cost(ranked, len(ranked), standing_of=standing.of)
            picks.append(ranked[0][0] if ranked else None)
        was, now = picks
        if was is None or now is None:
            report.without_pick += 1
            continue
        report.requests += 1
        report.picks_now[was.provider] = report.picks_now.get(was.provider, 0) + 1
        report.picks_then[now.provider] = report.picks_then.get(now.provider, 0) + 1
        report.disk_bytes_now += was.size.bytes
        report.disk_bytes_then += now.size.bytes
        if (was.provider, was.tracker_id) != (now.provider, now.tracker_id):
            report.changes.append(Change(wanted_id, kind, was, now, now.first_for_cost))
        before, after = (RatioCost(one.size.bytes, one.download_factor).cost_bytes for one in (was, now))
        if before is None or after is None:
            report.unknown += 1
            continue
        report.counted_bytes_now[was.provider] = report.counted_bytes_now.get(was.provider, 0) + before
        report.counted_bytes_then[now.provider] = report.counted_bytes_then.get(now.provider, 0) + after
    return report


def _gb(size: int) -> str:
    """Write bytes in decimal gigabytes, the unit a ceiling is set in."""
    return f"{size / BYTES_PER_GIGABYTE:.2f} GB"


def _said(release: TrackerResult) -> str:
    """Write one release with its tracker, weight and counted volume."""
    counted = RatioCost(release.size.bytes, release.download_factor).cost_bytes
    cost = "unknown" if counted is None else _gb(counted)
    return f"{release.title} [{release.provider}, {_gb(release.size.bytes)}, counted {cost}]"


def render(report: Report, *, listed: bool) -> str:
    """Write the report.

    Args:
        report: What the replay found.
        listed: Whether each changed pick is written too.

    Returns:
        The text.
    """
    lines = [
        f"Requests replayed: {report.requests}; picks changed by the setting: {len(report.changes)}",
        f"Requests with no pick today (every stored release refused), in no figure: {report.without_pick}",
        f"Requests not replayable (a release's audio is not told by what is stored), in no figure: "
        f"{report.not_replayable_requests}, for {report.not_replayable_releases} such releases",
    ]
    for tracker in sorted({*report.picks_now, *report.picks_then}):
        now, then = report.counted_bytes_now.get(tracker, 0), report.counted_bytes_then.get(tracker, 0)
        lines.append(
            f"  {tracker}: picks {report.picks_now.get(tracker, 0)} -> {report.picks_then.get(tracker, 0)}, "
            f"counted {_gb(now)} -> {_gb(then)}"
        )
    spared = sum(report.counted_bytes_now.values()) - sum(report.counted_bytes_then.values())
    lines.append(f"Ratio: {_gb(abs(spared))} {'spared' if spared >= 0 else 'more counted'}")
    disk = report.disk_bytes_then - report.disk_bytes_now
    lines.append(f"Weight: {_gb(abs(disk))} {'more' if disk > 0 else 'less'} on disk")
    lines.append(f"Requests of unknown cost, in no counted volume: {report.unknown}")
    if listed:
        for change in report.changes:
            lines.append(f"- request {change.wanted_id} ({change.kind}, {change.reason or 'other copy'})")
            lines.append(f"    off: {_said(change.was)}")
            lines.append(f"    on:  {_said(change.now)}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the replay.

    Args:
        argv: The command line.

    Returns:
        0, or 1 when the base cannot be read.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="the acquisition base, or a copy of it")
    parser.add_argument("--config", type=Path, help="the configuration folder (default: the active one)")
    parser.add_argument("--list", action="store_true", help="write each changed pick")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    try:
        conn = open_read_only(args.db)
        try:
            report = replay(
                conn,
                ranking=config.ranking,
                limits=cost_limits_of(config.acquire),
                economies=tracker_economies(config.tracker.providers),
                accepted_audio=frozenset(config.acquire.accepted_audio),
            )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        print(f"The base could not be read: {exc}", file=sys.stderr)
        return 1
    print(render(report, listed=args.list))
    return 0


if __name__ == "__main__":
    sys.exit(main())
