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
        self._items = items

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held torrents among *hashes*.

        Args:
            hashes: Info hashes asked for.

        Returns:
            The held torrents whose hash is asked for.
        """
        return [i for i in self._items if i.hash in hashes]


def _item(info_hash: str, *, seeded_s: int, ratio: float) -> TorrentItem:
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
