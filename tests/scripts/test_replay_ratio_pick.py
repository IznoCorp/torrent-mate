"""``scripts/replay_ratio_pick.py``: past picks replayed with ``acquire.prefer_low_ratio_cost`` off, then on.

Every title and figure below is invented.
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import ModuleType

import pytest

from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.acquire.domain import FollowedSeries, WantedCandidate, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.tracker._ranking import RankingBonuses, RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "replay_ratio_pick.py"
_GB = 1_000_000_000


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("replay_ratio_pick", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _candidate(rank: int, group: str, *, size_gb: int, provider: str, factor: float | None) -> WantedCandidate:
    return WantedCandidate(
        rank=rank,
        provider=provider,
        title=f"Quiet.Harbour.2021.MULTi.1080p.WEB.x264-{group}",
        info_hash=f"hash-{group}",
        size_bytes=size_gb * _GB,
        seeders=10,
        resolution="1080p",
        source="WEB",
        language="MULTI",
        score=10,
        season=None,
        episode=None,
        searched_at=1,
        freeleech=None if factor is None else factor == 0,
        download_factor=factor,
    )


@pytest.fixture
def base(tmp_path: Path) -> Iterator[Path]:
    """A base holding two searched films: one with a free release behind a lighter counted one, one without."""
    path = tmp_path / "acquire.db"
    store = build_acquire_store(AcquireConfig(db_path=path))
    try:
        for tmdb, rows in (
            (1, [("AAA", 4, "alpha", 1.0), ("FREE", 6, "beta", 0.0)]),
            (2, [("ONLY", 3, "alpha", 1.0)]),
        ):
            ref = MediaRef(tmdb_id=tmdb)
            follow = store.follow.add(FollowedSeries(media_ref=ref, title=f"Film {tmdb}", added_at=1, kind="movie"))
            wanted = store.wanted.add(
                WantedItem(media_ref=ref, kind="movie", status="available", enqueued_at=1, followed_id=follow)
            )
            store.candidates.replace(
                wanted,
                [
                    _candidate(rank, group, size_gb=size, provider=provider, factor=factor)
                    for rank, (group, size, provider, factor) in enumerate(rows, start=1)
                ],
            )
    finally:
        store.close()
    yield path


def test_the_replay_says_what_would_be_taken_instead_and_what_it_spares(base: Path) -> None:
    """One of two picks moves to the free release: 4 counted GB spared, 2 GB more on disk."""
    module = _script()
    conn = module.open_read_only(base)
    try:
        # No freeleech bonus: the ranking alone takes the lighter, counted release.
        ranking = RankingConfig(bonuses=RankingBonuses(freeleech=0, silverleech=0))
        report = module.replay(conn, ranking=ranking, limits=CostLimits(), economies={})
    finally:
        conn.close()

    assert (report.requests, len(report.changes)) == (2, 1)
    change = report.changes[0]
    assert (change.was.provider, change.now.provider, change.reason) == ("alpha", "beta", "freeleech")
    assert report.counted_bytes_now == {"alpha": 7 * _GB}
    assert report.counted_bytes_then == {"alpha": 3 * _GB, "beta": 0}
    text = module.render(report, listed=True)
    assert "4.00 GB spared" in text
    assert "2.00 GB more on disk" in text


def test_a_request_whose_releases_are_all_refused_is_counted_apart(base: Path) -> None:
    """A ceiling under every stored release leaves no pick: said, never silently dropped."""
    module = _script()
    conn = module.open_read_only(base)
    try:
        report = module.replay(conn, ranking=RankingConfig(), limits=CostLimits(max_film_gb=1), economies={})
    finally:
        conn.close()

    assert (report.requests, report.without_pick) == (0, 2)


def _searched(path: Path, *, original_language: str | None, rows: list[tuple[str, str]]) -> None:
    """Add a searched film whose stored releases are named by *rows* (group, name), all free."""
    store = build_acquire_store(AcquireConfig(db_path=path))
    try:
        ref = MediaRef(tmdb_id=3)
        follow = store.follow.add(
            FollowedSeries(media_ref=ref, title="Film 3", added_at=1, kind="movie", original_language=original_language)
        )
        wanted = store.wanted.add(
            WantedItem(media_ref=ref, kind="movie", status="available", enqueued_at=1, followed_id=follow)
        )
        store.candidates.replace(
            wanted,
            [
                replace(_candidate(rank, group, size_gb=4, provider="alpha", factor=0.0), title=title, language=None)
                for rank, (group, title) in enumerate(rows, start=1)
            ],
        )
    finally:
        store.close()


def test_an_unmarked_release_of_a_french_film_is_replayed(base: Path) -> None:
    """The film's original language is what took it: the replay reads it too."""
    _searched(base, original_language="fr", rows=[("BARE", "Quiet.Harbour.2021.1080p.WEB.x264-BARE")])
    module = _script()
    conn = module.open_read_only(base)
    try:
        report = module.replay(conn, ranking=RankingConfig(), limits=CostLimits(), economies={})
    finally:
        conn.close()

    assert (report.requests, report.not_replayable_requests) == (3, 0)


def test_a_release_kept_for_its_tracker_s_label_sets_its_request_apart(base: Path) -> None:
    """The label is not stored: the pick cannot be made again, and the report says so, a marked release beside it."""
    _searched(
        base,
        original_language="en",
        rows=[
            ("BARE", "Quiet.Harbour.2021.1080p.WEB.x264-BARE"),
            ("MARKED", "Quiet.Harbour.2021.MULTi.1080p.WEB.x264-MARKED"),
        ],
    )
    module = _script()
    conn = module.open_read_only(base)
    try:
        report = module.replay(conn, ranking=RankingConfig(), limits=CostLimits(), economies={})
    finally:
        conn.close()

    assert (report.requests, report.not_replayable_requests, report.not_replayable_releases) == (2, 1, 1)
    assert "not replayable" in module.render(report, listed=False)


def test_the_base_is_opened_read_only(base: Path) -> None:
    """A replay can write nothing."""
    conn = _script().open_read_only(base)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM wanted_candidate")
    finally:
        conn.close()
