"""A followed episode deferred on ``insufficient_space`` tells the operator, once.

Prod incident 2026-12-18 → 12-20: the staging SSD held 31 GiB free against a 20 GiB
minimum, so every completed followed episode (Loups garous, Nocturne, Dexter) waited
5.5 to 10.7 hours in the watcher's deferral list. The only trace was one
``watcher_deferred_changed`` log line: no alert reached the operator.
"""

from __future__ import annotations

from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

import personalscraper.commands.watch as watch_module
from personalscraper.acquire._provenance_store import ProvenanceRow
from personalscraper.commands.watch import _alert_followed_space_deferrals
from personalscraper.core.identity import MediaRef

_GIB = 1024**3
_DiskUsage = namedtuple("_DiskUsage", "total used free")

FOLLOWED_HASH = "9a7768ead1e5" + "0" * 28
GAME_HASH = "b2cb42338157" + "0" * 28
RATIO_HASH = "d39db4e9654e" + "0" * 28


def _row(info_hash: str) -> ProvenanceRow:
    """The provenance row of a follow-driven episode grab (S03E04 of a followed show)."""
    return ProvenanceRow(
        info_hash=info_hash,
        followed_id=74,
        media_ref=MediaRef(tvdb_id=454234),
        kind="episode",
        ingest_path=None,
        current_path=None,
        scraped_ref=None,
        dispatch_path=None,
        grabbed_at=1_766_000_000,
        ingested_at=None,
        scraped_at=None,
        dispatched_at=None,
        status="grabbed",
        season=3,
        episode=4,
        release_name="Loups.garous.S03E04.MULTi.1080p.WEB.H265-GRP",
    )


class _Provenance:
    """``staging_provenance`` stub: only the followed hash has a row (a game has none)."""

    def by_hash(self, info_hash: str) -> ProvenanceRow | None:
        """Return the followed episode's row, or ``None`` for any other torrent."""
        return _row(info_hash) if info_hash == FOLLOWED_HASH else None


class _Notifier:
    """Records every message the watcher sends."""

    def __init__(self, *, accepts: bool = True) -> None:
        self.sent: list[str] = []
        self._accepts = accepts

    def send(self, message: str, parse_mode: str = "HTML") -> bool:
        """Record the message and report whether the channel accepted it."""
        self.sent.append(message)
        return self._accepts


class _Client:
    """Torrent client stub: the followed episode weighs 15 GiB."""

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Return the torrent with its size, as the client reports it."""
        return [SimpleNamespace(hash=h, size_bytes=15 * _GIB) for h in hashes]


@pytest.fixture
def staging_31_gib_free(monkeypatch: pytest.MonkeyPatch) -> None:
    """The staging disk holds 31 GiB free (prod, 2026-12-18)."""
    monkeypatch.setattr(watch_module.shutil, "disk_usage", lambda _path: _DiskUsage(931 * _GIB, 900 * _GIB, 31 * _GIB))


def _alert(deferred: dict[str, str], notifier: _Notifier | None, alerted: set[str]) -> None:
    """Run one cycle's alert pass with the prod figures (31 GiB free, 20 GiB minimum)."""
    _alert_followed_space_deferrals(
        deferred,
        store=SimpleNamespace(provenance=_Provenance()),  # type: ignore[arg-type]
        notifier=notifier,  # type: ignore[arg-type]
        torrent_client=_Client(),  # type: ignore[arg-type]
        ingest_dir=Path("/staging/001-INGEST"),
        config=SimpleNamespace(thresholds=SimpleNamespace(min_free_space_staging_gb=20)),  # type: ignore[arg-type]
        alerted=alerted,
    )


@pytest.mark.usefixtures("staging_31_gib_free")
class TestFollowedSpaceAlert:
    """The operator is told once per followed torrent deferred for space."""

    def test_followed_episode_deferred_on_space_is_announced(self) -> None:
        """The message names the release and the real predicate: size + minimum against the free space.

        Prod's 31 GiB free is ABOVE the 20 GiB minimum; the 15 GiB torrent is what makes the
        deferral right (15 + 20 = 35 needed, 4 short), and the message must say so.
        """
        notifier = _Notifier()
        _alert({FOLLOWED_HASH: "insufficient_space"}, notifier, set())

        assert len(notifier.sent) == 1
        message = notifier.sent[0]
        assert "Loups.garous.S03E04" in message
        assert "S03E04" in message
        assert "15.0 GiB" in message
        assert "20 GiB" in message
        assert "35.0 GiB is needed" in message
        assert "31.0 GiB free" in message
        assert "short by 4.0 GiB" in message

    def test_one_alert_per_torrent_across_cycles(self) -> None:
        """The watcher polls every cycle: the same torrent is announced once."""
        notifier = _Notifier()
        alerted: set[str] = set()
        for _cycle in range(3):
            _alert({FOLLOWED_HASH: "insufficient_space"}, notifier, alerted)

        assert len(notifier.sent) == 1

    def test_a_torrent_outside_the_follows_stays_silent(self) -> None:
        """A game with no provenance row (the 17 GB torrents on prod) is not the operator's follow."""
        notifier = _Notifier()
        _alert({GAME_HASH: "insufficient_space"}, notifier, set())

        assert notifier.sent == []

    def test_another_deferral_reason_stays_silent(self) -> None:
        """A followed torrent waiting on its ratio is not a space problem."""
        notifier = _Notifier()
        _alert({FOLLOWED_HASH: "ratio_below_threshold"}, notifier, set())

        assert notifier.sent == []

    def test_a_refused_send_is_not_retried_every_cycle(self) -> None:
        """One attempt per torrent: a channel outage never blocks the poll loop cycle after cycle."""
        notifier = _Notifier(accepts=False)
        alerted: set[str] = set()
        _alert({FOLLOWED_HASH: "insufficient_space"}, notifier, alerted)
        _alert({FOLLOWED_HASH: "insufficient_space"}, notifier, alerted)

        assert len(notifier.sent) == 1

    def test_no_notifier_configured_is_not_an_error(self) -> None:
        """Without Telegram credentials the pass degrades to its log line."""
        _alert({FOLLOWED_HASH: "insufficient_space"}, None, set())
