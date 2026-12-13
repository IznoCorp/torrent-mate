"""The seed-obligation sweep stamps the ledger that nothing in prod stamped.

Regression (audit A defect 7): ``mark_satisfied`` had no caller, so every
``seed_obligation`` row stayed open for ever — met ones and ones whose torrent
had left qBittorrent alike. The sweep stamps ``satisfied_at`` on a met obligation
and releases one whose torrent stayed absent for the confirmation delay; a dry
run writes nothing.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.obligations import sweep_obligations
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig

_T0 = 1_800_000_000
_FLOOR_S = 259_200  # C411: 72 h


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A :class:`ConcreteAcquireStore`.
    """
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


class _Client:
    """A torrent client holding a fixed set of torrents."""

    def __init__(self, items: list[TorrentItem]) -> None:
        """Hold *items*.

        Args:
            items: The torrents the client holds.
        """
        self.items = items

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held torrents among *hashes*.

        Args:
            hashes: Info hashes asked for.

        Returns:
            The held torrents whose hash is asked for.
        """
        return [i for i in self.items if i.hash in hashes]


def _item(info_hash: str, *, seeded_s: int | None, ratio: float) -> TorrentItem:
    """Build a seeding torrent.

    Args:
        info_hash: Its info hash.
        seeded_s: Seconds it has seeded.
        ratio: Its ratio.

    Returns:
        The :class:`TorrentItem`.
    """
    return TorrentItem(
        hash=info_hash,
        name=info_hash,
        size_bytes=1,
        progress=1.0,
        state="stalledUP",
        ratio=ratio,
        seeding_time_s=seeded_s,
    )


def _row(path: Path, info_hash: str) -> tuple[int | None, int | None, int | None]:
    """Read one obligation's ``satisfied_at``, ``absent_since`` and ``released_at``.

    Args:
        path: The acquire.db path.
        info_hash: The obligation's info hash.

    Returns:
        The three columns.
    """
    with sqlite3.connect(path) as conn:
        return conn.execute(
            "SELECT satisfied_at, absent_since, released_at FROM seed_obligation WHERE info_hash = ?", (info_hash,)
        ).fetchone()


def test_sweep_stamps_met_and_releases_gone(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Met by seed time or ratio → satisfied; unmet → open; absent twice over the delay → released."""
    db = tmp_path / "acquire.db"
    for h in ("seedtime", "ratio", "unmet", "gone"):
        store.seed.add(
            SeedObligation(info_hash=h, source_tracker="c411", min_seed_time_s=_FLOOR_S, min_ratio=1.0, added_at=_T0)
        )
    client = _Client(
        [
            _item("seedtime", seeded_s=_FLOOR_S, ratio=0.2),
            _item("ratio", seeded_s=3600, ratio=1.1),
            _item("unmet", seeded_s=3600, ratio=1.05),
        ]
    )

    dry = sweep_obligations(store, client, now=_T0 + 10, dry_run=True)
    assert (dry.open, dry.satisfied, dry.marked_absent, dry.released) == (4, 2, 1, 0)
    assert all(_row(db, h) == (None, None, None) for h in ("seedtime", "ratio", "unmet", "gone"))

    first = sweep_obligations(store, client, now=_T0 + 10)
    assert (first.satisfied, first.marked_absent, first.released) == (2, 1, 0)
    assert _row(db, "seedtime") == (_T0 + 10, None, None)
    assert _row(db, "ratio") == (_T0 + 10, None, None)
    assert _row(db, "unmet") == (None, None, None)
    assert _row(db, "gone") == (None, _T0 + 10, None)

    second = sweep_obligations(store, client, now=_T0 + 10 + 1800)
    assert (second.open, second.satisfied, second.released) == (4, 0, 1)
    assert _row(db, "gone") == (None, _T0 + 10, _T0 + 10 + 1800)
    assert _row(db, "seedtime") == (_T0 + 10, None, None)


class _RaisingClient:
    """A torrent client whose every call fails."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Fail.

        Args:
            hashes: Ignored.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("qBittorrent unreachable")


def _add(store: ConcreteAcquireStore, info_hash: str, **fields: int | None) -> int:
    """Add a C411 obligation and return its row id.

    Args:
        store: The acquire store.
        info_hash: Its info hash.
        **fields: ``satisfied_at`` / ``released_at`` / … overrides.

    Returns:
        The row id.
    """
    return store.seed.add(
        SeedObligation(
            info_hash=info_hash, source_tracker="c411", min_seed_time_s=_FLOOR_S, min_ratio=1.0, added_at=_T0, **fields
        )
    )


def test_client_error_writes_nothing(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A client failure ends the pass with no write: an unreachable qBit never reads as « all gone »."""
    _add(store, "gone")
    report = sweep_obligations(store, _RaisingClient(), now=_T0)
    assert report.client_error is True
    assert (report.open, report.satisfied, report.marked_absent, report.released) == (1, 0, 0, 0)
    assert _row(tmp_path / "acquire.db", "gone") == (None, None, None)


def test_release_waits_the_whole_confirmation_delay(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Absent at T, still absent at T+1799 → open; at T+1800 → released."""
    db = tmp_path / "acquire.db"
    _add(store, "gone")
    client = _Client([])
    sweep_obligations(store, client, now=_T0)
    assert sweep_obligations(store, client, now=_T0 + 1799).released == 0
    assert _row(db, "gone") == (None, _T0, None)
    assert sweep_obligations(store, client, now=_T0 + 1800).released == 1
    assert _row(db, "gone") == (None, _T0, _T0 + 1800)


def test_torrent_seen_again_restarts_the_absence_clock(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Absent, seen again (absent_since cleared), absent again: the delay counts from the second absence."""
    db = tmp_path / "acquire.db"
    _add(store, "flaky")
    client = _Client([])
    sweep_obligations(store, client, now=_T0)
    client.items = [_item("flaky", seeded_s=60, ratio=0.0)]
    sweep_obligations(store, client, now=_T0 + 600)
    assert _row(db, "flaky") == (None, None, None)
    client.items = []
    sweep_obligations(store, client, now=_T0 + 1200)
    assert sweep_obligations(store, client, now=_T0 + 1800).released == 0
    assert _row(db, "flaky") == (None, _T0 + 1200, None)


def test_dry_run_writes_nothing_on_later_passes(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A dry run counts a due release and a reappearance but writes neither."""
    db = tmp_path / "acquire.db"
    _add(store, "due")
    _add(store, "back")
    sweep_obligations(store, _Client([]), now=_T0)
    client = _Client([_item("back", seeded_s=60, ratio=0.0)])
    report = sweep_obligations(store, client, now=_T0 + 1800, dry_run=True)
    assert report.released == 1
    assert _row(db, "due") == (None, _T0, None)
    assert _row(db, "back") == (None, _T0, None)


def test_satisfied_then_gone_is_released_and_never_restamped(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A met obligation is stamped once; a later pass, dry or not, never counts it again; gone → released."""
    db = tmp_path / "acquire.db"
    _add(store, "met")
    client = _Client([_item("met", seeded_s=_FLOOR_S, ratio=2.0)])
    sweep_obligations(store, client, now=_T0)
    assert sweep_obligations(store, client, now=_T0 + 60, dry_run=True).satisfied == 0
    assert sweep_obligations(store, client, now=_T0 + 60).satisfied == 0
    assert _row(db, "met") == (_T0, None, None)
    client.items = []
    sweep_obligations(store, client, now=_T0 + 3600)
    assert sweep_obligations(store, client, now=_T0 + 7200).released == 1
    assert _row(db, "met") == (_T0, _T0 + 3600, _T0 + 7200)


def test_a_released_row_is_never_read_again(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """After its release, a row leaves the sweep: not counted open, released_at unchanged."""
    db = tmp_path / "acquire.db"
    _add(store, "gone")
    client = _Client([])
    sweep_obligations(store, client, now=_T0)
    sweep_obligations(store, client, now=_T0 + 1800)
    later = sweep_obligations(store, client, now=_T0 + 7200)
    assert (later.open, later.released) == (0, 0)
    assert _row(db, "gone") == (None, _T0, _T0 + 1800)


def test_unknown_seeding_time_never_meets_the_time_arm(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A client that does not report seeding time leaves the obligation open when the ratio is short."""
    _add(store, "silent")
    report = sweep_obligations(store, _Client([_item("silent", seeded_s=None, ratio=0.5)]), now=_T0)
    assert report.satisfied == 0
    assert _row(tmp_path / "acquire.db", "silent") == (None, None, None)


def test_stored_hash_case_does_not_make_a_torrent_absent(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """An upper-case stored hash is asked for in lower case, as the client reports it."""
    _add(store, "ABCDEF")
    report = sweep_obligations(store, _Client([_item("abcdef", seeded_s=_FLOOR_S, ratio=0.0)]), now=_T0)
    assert (report.satisfied, report.marked_absent) == (1, 0)
    assert _row(tmp_path / "acquire.db", "ABCDEF") == (_T0, None, None)


def test_store_writes_never_touch_a_closed_row(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """mark_satisfied / mark_absent / mark_released on a satisfied or released row return 0 and change nothing."""
    db = tmp_path / "acquire.db"
    satisfied = _add(store, "satisfied", satisfied_at=_T0)
    released = _add(store, "released", released_at=_T0)
    assert store.seed.mark_satisfied(satisfied, _T0 + 1) == 0
    assert store.seed.mark_satisfied(released, _T0 + 1) == 0
    assert store.seed.mark_absent(released, _T0 + 1) == 0
    assert store.seed.mark_released(released, _T0 + 1) == 0
    assert _row(db, "satisfied") == (_T0, None, None)
    assert _row(db, "released") == (None, None, _T0)
