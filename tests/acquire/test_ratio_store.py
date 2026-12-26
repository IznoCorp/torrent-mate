"""``grab_cost`` and ``torrent_upload`` (migration 054): written once, sampled daily, bounded, served."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._ratio_store import DAY_RETENTION_SECONDS, GONE_RETENTION_SECONDS
from personalscraper.acquire.ratio_cost import CountedDownload, GrabCost, RatioCost, UploadPoint, UploadReading
from personalscraper.acquire.store import _MIGRATIONS_DIR, ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.trackers.ratio_measures import RatioMeasureService
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.sqlite._migrate import _migration_version

_DAY = 86_400
#: Noon in Paris, 15 January 2027.
_NOON = 1_800_010_800

_VIEWER = Actor(
    account_id=AccountId("account-1"),
    name="account",
    role_id=RoleId("role-1"),
    role_kind=RoleKind.ORDINARY,
    role_rights=frozenset({Right.TRACKERS_VIEW}),
    ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
)


@pytest.fixture
def config(tmp_path: Path) -> AcquireConfig:
    """Name an ``acquire.db`` of the test's own.

    Args:
        tmp_path: The test's directory.

    Returns:
        The section.
    """
    return AcquireConfig(db_path=tmp_path / "acquire.db")


@pytest.fixture
def store(config: AcquireConfig) -> Iterator[ConcreteAcquireStore]:
    """Yield the store over it.

    Args:
        config: The section.

    Yields:
        The store.
    """
    held = build_acquire_store(config)
    try:
        yield held
    finally:
        held.close()


def _since(config: AcquireConfig, at: int) -> None:
    """Date the start of the recording.

    Args:
        config: The section naming the store, already opened once.
        at: Unix epoch seconds.
    """
    with sqlite3.connect(config.db_path) as conn:
        conn.execute("UPDATE watch_state SET value = ? WHERE key = 'grab_cost_since'", (str(at),))


def _reading(info_hash: str, counter: int) -> UploadReading:
    """Build one reading.

    Args:
        info_hash: The torrent.
        counter: What it sent.

    Returns:
        The reading.
    """
    return UploadReading(info_hash, "Invented.Release", "c411", 1_000, _NOON - _DAY, counter)


def test_the_migration_keeps_every_candidate_and_knows_only_what_was_said(tmp_path: Path) -> None:
    """A freeleech candidate stored before 054 has the factor 0; a counted one was whole or half: unknown."""
    before = tmp_path / "before"
    before.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if _migration_version(script) < 54:
            shutil.copy(script, before / script.name)
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, before)
    follow = conn.execute(
        "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind)"
        " VALUES ('{}', 'Silo', 1, 10, 'show')"
    ).lastrowid
    wanted = conn.execute(
        "INSERT INTO wanted (media_ref_json, kind, status, enqueued_at, followed_id)"
        " VALUES ('{}', 'movie', 'pending', 1, ?)",
        (follow,),
    ).lastrowid
    for rank, freeleech in ((1, 1), (2, 0), (3, None)):
        conn.execute(
            "INSERT INTO wanted_candidate (wanted_id, rank, provider, title, size_bytes, seeders, score,"
            " searched_at, freeleech) VALUES (?, ?, 'c411', 'Silo.1080p', 1, 1, 1, 1, ?)",
            (wanted, rank, freeleech),
        )

    apply_migrations(conn, _MIGRATIONS_DIR)

    kept = conn.execute("SELECT freeleech, download_factor FROM wanted_candidate ORDER BY rank").fetchall()
    dated = conn.execute("SELECT value FROM watch_state WHERE key = 'grab_cost_since'").fetchone()
    conn.close()
    assert kept == [(1, 0.0), (0, None), (None, None)]
    assert int(dated[0]) > 0, "the recording is dated, so an earlier period is never read as nothing taken"


def test_a_grab_keeps_its_first_figures_and_a_second_take_is_a_second_download(store: ConcreteAcquireStore) -> None:
    """The cost is fixed at the take; the same hash taken later is counted again, and is the one shown."""
    store.grab_costs.record(GrabCost("A" * 40, 10, "c411", RatioCost(1_000, 1.0)))
    store.grab_costs.record(GrabCost("a" * 40, 10, "c411", RatioCost(1_000, 0.0)))
    store.grab_costs.record(GrabCost("a" * 40, 20, "c411", RatioCost(1_000, None)))

    taken = store.grab_costs.taken_since(0)
    assert [(one.taken_at, one.cost.download_factor) for one in taken] == [(10, 1.0), (20, None)]
    assert store.grab_costs.by_hashes(["A" * 40, "b" * 40]) == {"a" * 40: taken[1]}
    assert [one.taken_at for one in store.grab_costs.taken_since(20)] == [20]
    assert store.grab_costs.by_hashes([]) == {}


def test_a_day_holds_one_sample_and_the_last_pass_of_it(store: ConcreteAcquireStore) -> None:
    """Two passes of one Paris day are one row; midnight in Paris starts another."""
    store.torrent_uploads.sample([_reading("a", 100)], _NOON)
    store.torrent_uploads.sample([_reading("a", 150)], _NOON + 3_600)
    # 00:30 in Paris is still the day before in UTC.
    store.torrent_uploads.sample([_reading("a", 180)], _NOON + 12 * 3_600 + 1_800)

    [(kept, days)] = store.torrent_uploads.all()
    assert kept.uploaded_bytes == 180
    assert days == [UploadPoint(_NOON + 3_600, 150), UploadPoint(_NOON + 12 * 3_600 + 1_800, 180)]


def test_a_removed_torrent_is_kept_and_the_tables_stay_bounded(store: ConcreteAcquireStore) -> None:
    """A torrent no longer read keeps its total; its days go at their age, and itself after two years."""
    store.torrent_uploads.sample([_reading("a", 100), _reading("b", 5)], _NOON)

    store.torrent_uploads.sample([_reading("b", 9)], _NOON + DAY_RETENTION_SECONDS + 1)
    gone, held = store.torrent_uploads.all()
    assert (gone[0].reading.info_hash, gone[0].uploaded_bytes, gone[1]) == ("a", 100, [])
    assert [point.uploaded_bytes for point in held[1]] == [9]

    store.torrent_uploads.sample([_reading("b", 9)], _NOON + GONE_RETENTION_SECONDS + 1)
    assert [kept.reading.info_hash for kept, _ in store.torrent_uploads.all()] == ["b"]


def test_the_counted_download_is_served_by_tracker_and_by_period(
    config: AcquireConfig, store: ConcreteAcquireStore
) -> None:
    """A grab enters every period it falls in, and a period never starts before the recording did."""
    for info_hash, ago, factor in (("a", 1, 1.0), ("b", 10, 0.5), ("c", 20, None)):
        store.grab_costs.record(GrabCost(info_hash, _NOON - ago * _DAY, "c411", RatioCost(1_000, factor)))
    since = _NOON - 25 * _DAY
    _since(config, since)

    service = RatioMeasureService(lambda: build_acquire_store(config), clock=lambda: float(_NOON))
    costs = service.read_costs(_VIEWER)

    week, month, everything = costs.periods
    assert costs.since == since
    assert (week.days, week.starts_at) == (7, _NOON - 12 * 3_600 - 6 * _DAY)
    assert week.trackers == {"c411": CountedDownload(1, 1_000, 1_000, 0)}
    assert (month.days, month.starts_at) == (30, since), "cut by the recording's start, and said so"
    assert month.trackers == everything.trackers == {"c411": CountedDownload(3, 3_000, 1_500, 1)}
    assert (everything.days, everything.starts_at) == (None, since)


def test_the_yields_are_served_with_too_short_a_history_said(
    config: AcquireConfig, store: ConcreteAcquireStore
) -> None:
    """A torrent read once has a total and no recent figure."""
    store.torrent_uploads.sample([UploadReading("a", "Invented", "c411", 1_000, _NOON - 90 * _DAY, 500)], _NOON)

    service = RatioMeasureService(lambda: build_acquire_store(config))
    [one] = service.read_yields(_VIEWER)

    assert (one.upload.uploaded_bytes, one.recent) == (500, None)
