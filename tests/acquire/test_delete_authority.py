"""Adversarial unknown-refusal + descendant-boundary mutation tests for DeleteAuthority.

Verifies the DESIGN §7.2 contract:
- No store (none configured) / no obligation → ALLOW; a lookup that fails RAISES
  ``ObligationsUnreadable`` (row 662, auditor ruling Q1: unknown is refused, never allowed).
- Mutation-proof: same setup with patched-away guard → VETO (proves guard works).
- Seed-time: unmet → VETO with reason naming tracker + info_hash; met → ALLOW.
- Released obligation → ALLOW (excluded at SQL level by find_active_under).
- Descendant-boundary: LIKE matching with ESCAPE safety (D/child matches, D-other / Dx don't).
- Mixed obligations: first unmet VETO wins.
- Strict permit (operator ruling R1): the same decision, but an unreadable store
  (absent / corrupt / locked) RAISES, no file is created, and the read-only
  connection is closed after each decision; the veto carries ``owed_until``.

Uses :meth:`_SeedSubStore.find_active_under` (returns list) — NOT the exact-match
singleton ``find_by_dispatched_path`` that an earlier plan draft referenced.
The query only filters on ``released_at IS NULL`` (not ``satisfied_at``);
satisfaction is decided in ``_decide``: a row the sweep marked met (``satisfied_at``) is met,
an unjudged one falls back to the clock-based seed-time check (K5 O-13).
"""

from __future__ import annotations

import errno
import os
import sqlite3
import time
import unicodedata
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import patch

import pytest

from personalscraper.acquire import delete_authority
from personalscraper.acquire.delete_authority import StrictDeletePermit, build_delete_authority, obligation_state
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.errors import AcquireLockError
from personalscraper.acquire.events import SeedObligationBreached
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.core import path_forms
from personalscraper.core.delete_permit import ALLOW, AllowAllPermit, ObligationState, ObligationsUnreadable
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._doubles.idle_wal import leave_wal_database, refuse_idle_wal_read_only

#: c411 declares its economy: the permit and the shared predicate read a row through it (row 832). Its
#: floors today are no stricter than any row's here (no seed time, ratio 1.0), so each row's written floor
#: binds (row 960); the tests of a stricter rule today pose their own economy.
_ECONOMIES = {"c411": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=0, min_ratio=1.0)}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield an inert store on a temp acquire.db and close it afterwards.

    The store opens lazily on first sub-store access.  Using try/finally
    to ensure close() is called even if a test fails (matching the pattern
    in tests/acquire/test_store.py).

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        A :class:`ConcreteAcquireStore` (opens on first sub-store access).
    """
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    try:
        yield s
    finally:
        s.close()


def _obligation(
    dispatched_path: str | None,
    min_seed_time_s: int = 999999,
    *,
    info_hash: str = "abc123def456",
    source_tracker: str = "c411",
    added_at: int | None = None,
    **kwargs: object,
) -> SeedObligation:
    """Build a seed obligation with defaults suitable for VETO-inducing tests.

    Args:
        dispatched_path: Absolute path string (or None for pre-dispatch).
        min_seed_time_s: Minimum seed time (default huge → unmet unless overridden).
        info_hash: Torrent info-hash hex string.
        source_tracker: Tracker name.
        added_at: Unix epoch seconds (defaults to ``int(time.time())``).
        **kwargs: Additional :class:`SeedObligation` fields.

    Returns:
        A frozen :class:`SeedObligation`.
    """
    return SeedObligation(
        info_hash=info_hash,
        source_tracker=source_tracker,
        min_seed_time_s=min_seed_time_s,
        min_ratio=1.0,
        added_at=added_at if added_at is not None else int(time.time()),
        dispatched_path=dispatched_path,
        **kwargs,  # type: ignore[arg-type]
    )


# ═══════════════════════════════════════════════════════════════════════════
# FAIL-OPEN family
# ═══════════════════════════════════════════════════════════════════════════


def test_store_absent_refuses(tmp_path: Path) -> None:
    """No store → the consult raises: nothing can be told of the path's seeding.

    Reversed by row 698 (auditor [9c0c6c] ruling on #1409 finding 2): this pinned « no store ⇒
    ALLOW ». An absent store is an unknown, and every deleter refuses on it.
    """
    auth = build_delete_authority(store=None, event_bus=EventBus())
    with pytest.raises(ObligationsUnreadable):
        auth.may_delete(tmp_path / "movie.mkv")


class _LockedAtFirstOpen(ConcreteAcquireStore):
    """An acquire store whose first open fails on its lock and whose later opens succeed, counted."""

    def __init__(self, db_path: Path) -> None:
        """Build the store over *db_path* with no open counted.

        Args:
            db_path: Path of ``acquire.db``.
        """
        super().__init__(db_path)
        self.opens = 0

    def _ensure_open(self) -> sqlite3.Connection:
        """Fail the first open as a lock held past its wait would; open the store afterwards.

        Returns:
            The open connection, from the second open on.

        Raises:
            AcquireLockError: On the first open.
        """
        self.opens += 1
        if self.opens == 1:
            raise AcquireLockError(4242)
        return super()._ensure_open()


def test_a_store_that_could_not_be_opened_refuses_every_later_consult_of_the_run(tmp_path: Path) -> None:
    """A store whose first open failed: every later consult of the same authority refuses, with no second open.

    The failure leaves no quarantine file (a lock held past its wait), so a second open would succeed
    on an empty store and read no obligation from it. The authority keeps the first failure for the
    rest of its run (row 698, the review's probe).
    """
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    acquire = _LockedAtFirstOpen(tmp_path / "acquire.db")
    try:
        auth = build_delete_authority(store=acquire, economy=_ECONOMIES, event_bus=EventBus())
        with pytest.raises(ObligationsUnreadable):
            auth.may_delete(tmp_path / "a")
        with pytest.raises(ObligationsUnreadable):
            auth.may_delete(tmp_path / "b")
    finally:
        acquire.close()

    assert acquire.opens == 1


def test_a_fresh_authority_refuses_beside_a_quarantined_store(tmp_path: Path) -> None:
    """A quarantine file beside acquire.db: a later run's authority refuses, and creates no store (row 696).

    The row 698 guard holds only within the run that met the corrupt file; a later run would open
    an empty database and answer ALLOW on a medium whose torrent still owes its seeding.
    """
    db = tmp_path / "acquire.db"
    (tmp_path / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
    acquire = ConcreteAcquireStore(db)
    try:
        auth = build_delete_authority(store=acquire, economy=_ECONOMIES, event_bus=EventBus())
        with pytest.raises(ObligationsUnreadable):
            auth.may_delete(tmp_path / "movie.mkv")
    finally:
        acquire.close()

    assert not db.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_fresh_authority_refuses_when_the_store_folder_cannot_be_listed(tmp_path: Path) -> None:
    """The folder of acquire.db cannot be listed: the authority refuses, and creates no store (row 696, a1 #1).

    The review's probe: the listing failed, an empty store was opened beside the quarantine file,
    and the authority answered ALLOW.
    """
    folder = tmp_path / "data"
    folder.mkdir()
    db = folder / "acquire.db"
    (folder / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
    acquire = ConcreteAcquireStore(db)
    folder.chmod(0o300)
    try:
        auth = build_delete_authority(store=acquire, economy=_ECONOMIES, event_bus=EventBus())
        with pytest.raises(ObligationsUnreadable):
            auth.may_delete(tmp_path / "movie.mkv")
    finally:
        folder.chmod(0o700)
        acquire.close()

    assert not db.exists()


def test_no_obligation_returns_allow(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """No matching obligation → ALLOW."""
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(tmp_path / "movie.mkv")
    assert decision is ALLOW


def test_an_active_obligation_is_owed(store: ConcreteAcquireStore) -> None:
    """§7 HnR — an active, unmet obligation for the hash → OWED."""
    store.seed.add(_obligation(dispatched_path=None, info_hash="hashOwe"))
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    assert auth.obligation_state(_completed("hashOwe", None)) is ObligationState.OWED


def test_no_obligation_is_not_owed(store: ConcreteAcquireStore) -> None:
    """No obligation for the hash → not OWED (ingest then relies on its seeding probe)."""
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    assert auth.obligation_state(_completed("unknownhash", None)) is not ObligationState.OWED


def test_no_store_is_not_owed() -> None:
    """No store → not OWED (fail-safe: no positive obligation asserted)."""
    auth = build_delete_authority(store=None, event_bus=EventBus())
    assert auth.obligation_state(_completed("anything", None)) is not ObligationState.OWED


def test_an_owing_torrent_stays_owed_with_an_unreadable_pair_table(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The obligation answers first: an owing torrent stays owing, another is « unknown », never an error."""

    def _locked(source_hash: str) -> list[object]:
        raise sqlite3.OperationalError("database is locked")

    store.seed.add(_obligation(dispatched_path=None, info_hash="hashOwe"))
    monkeypatch.setattr(store.cross_seed_pairs, "of_source", _locked)
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    assert auth.obligation_state(_completed("hashOwe", None)) is ObligationState.OWED
    assert auth.obligation_state(_completed("hashFree", None)) is not ObligationState.OWED


@pytest.mark.parametrize("state", ["stopped", "error", "noMatch"])
def test_a_pair_that_does_not_run_is_not_owed(store: ConcreteAcquireStore, state: str) -> None:
    """Only an active pair seeds the origin's files."""
    pairs = store.cross_seed_pairs
    if state == "stopped":
        pairs.write_outcome("hashorigin", "v3x", state="active", at=1_800_000_000, entry_hash="hashentry")
        assert pairs.stop("hashorigin", "v3x", "removed", 1_800_000_100)
    else:
        pairs.write_outcome("hashorigin", "v3x", state=state, at=1_800_000_000)  # type: ignore[arg-type]
    pair = pairs.get("hashorigin", "v3x")
    assert pair is not None and pair.state == state
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    assert auth.obligation_state(_completed("hashorigin", None)) is not ObligationState.OWED


def test_lookup_exception_refuses_with_mutation_proof(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Store lookup raises → ObligationsUnreadable, AND mutation-proof.

    Reversed by row 662 (auditor ruling Q1): this pinned « lookup error ⇒ ALLOW », so the SAME
    obligation that vetoes with a working store let the folder go when the store could not be read.
    Unknown is refused: the consult raises and every deleter refuses on it. A warning is logged.
    """
    path = tmp_path / "movie.mkv"
    path.write_text("fake content")

    ob = _obligation(dispatched_path=str(path), min_seed_time_s=999999)
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    with (
        patch.object(store.seed, "find_active_under", side_effect=RuntimeError("DB locked")),
        pytest.raises(ObligationsUnreadable, match="DB locked"),
    ):
        auth.may_delete(path)
    assert "acquire.delete_authority.lookup_failed" in caplog.text
    assert "DB locked" in caplog.text

    # Same obligation without the raise → VETO (proves the guard is non-vacuous).
    decision = auth.may_delete(path)
    assert decision is not ALLOW


def test_path_exists_oserror_refuses_with_mutation_proof(
    store: ConcreteAcquireStore,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F1: a dispatched_path whose stat raises OSError → ObligationsUnreadable, never ALLOW.

    Reversed by row 662 (auditor ruling Q1): this pinned ALLOW. The guard still spans the WHOLE
    obligation loop, not just find_active_under: ``Path.exists()`` re-raises an OSError whose errno
    is not benign (ENAMETOOLONG / EACCES), and an obligation that cannot be checked is unknown, so
    the consult raises the typed unknown rather than a bare OSError. Mutation-proof: the SAME active
    unmet obligation VETOes once .exists() stops raising.
    """
    path = tmp_path / "movie.mkv"
    path.write_text("fake content")

    ob = _obligation(dispatched_path=str(path), min_seed_time_s=999999)
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    real_stat = path_forms._stat

    def _boom(asked: str) -> None:
        # Only the obligation's dispatched_path detonates, in the guard's own stat (row 879: the guard
        # asks the disk through path_forms.exists_in_any_form); everything else is the real stat.
        if asked == str(path):
            raise OSError(36, "File name too long")  # errno 36 == ENAMETOOLONG
        real_stat(asked)

    monkeypatch.setattr(path_forms, "_stat", _boom)

    # OSError in the loop → the typed unknown, raised.
    with pytest.raises(ObligationsUnreadable):
        auth.may_delete(path)
    assert "acquire.delete_authority.lookup_failed" in caplog.text

    # Mutation proof: drop the raise → the same obligation now VETOes.
    monkeypatch.undo()
    decision = auth.may_delete(path)
    assert decision is not ALLOW


def test_stale_obligation_mutation_proof(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Path-exists guard: missing file → ALLOW; creating it → VETO.

    A stale obligation (dispatched_path set but file absent on disk) is
    inert — the path-exists guard in may_delete skips it.  Creating the
    file flips the decision to VETO, proving the guard does real work.
    """
    path = tmp_path / "gone.mkv"
    # Do NOT create the file — obligation is stale.

    ob = _obligation(dispatched_path=str(path), min_seed_time_s=999999)
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    # Stale (no file) → ALLOW.
    decision = auth.may_delete(path)
    assert decision is ALLOW

    # Create the file → same obligation now VETOes (mutation proof).
    path.write_text("fake content")
    decision = auth.may_delete(path)
    assert decision is not ALLOW


# ═══════════════════════════════════════════════════════════════════════════
# SEEDTIME family
# ═══════════════════════════════════════════════════════════════════════════


def test_seedtime_not_met_veto(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Active obligation with seedtime NOT met → VETO; reason names tracker + info_hash."""
    path = tmp_path / "movie.mkv"
    path.write_text("fake content")

    ob = _obligation(
        dispatched_path=str(path),
        min_seed_time_s=999999,
        info_hash="abc123def4567890",
        source_tracker="c411",
    )
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(path)

    assert decision is not ALLOW
    reason_str = str(decision)
    assert "c411" in reason_str
    assert "abc123de" in reason_str  # info_hash[:8]...


def test_seedtime_met_allow(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Obligation with seedtime already elapsed → ALLOW."""
    path = tmp_path / "movie.mkv"
    path.write_text("fake content")

    # added_at far in the past so elapsed >> min_seed_time_s.
    ob = _obligation(
        dispatched_path=str(path),
        min_seed_time_s=3600,  # 1 hour
        added_at=int(time.time()) - 100_000,  # ~28 hours ago
    )
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(path)
    assert decision is ALLOW


def test_released_obligation_excluded_at_sql_level(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Released obligation (released_at set) → ALLOW.

    find_active_under filters on ``released_at IS NULL``, so a released
    obligation is excluded at the SQL level even when it is unmet AND the
    dispatched_path exists on disk.  We verify this by asserting that
    find_active_under returns zero results AND that may_delete is ALLOW.
    """
    path = tmp_path / "movie.mkv"
    path.write_text("fake content")

    ob = _obligation(
        dispatched_path=str(path),
        min_seed_time_s=999999,  # Would VETO if found
        released_at=int(time.time()),  # But it's released
    )
    store.seed.add(ob)

    # find_active_under excludes it at SQL level.
    active = store.seed.find_active_under(path)
    assert len(active) == 0, "Released obligation should be excluded by released_at IS NULL"

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(path)
    assert decision is ALLOW


# ═══════════════════════════════════════════════════════════════════════════
# DESCENDANT-BOUNDARY family (DESIGN §7.2 correctness core)
# ═══════════════════════════════════════════════════════════════════════════


def test_descendant_match_vetoes_directory_deletion(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Obligation on D/movie.mkv (unmet, exists) → may_delete(D) VETOes.

    The LIKE pattern ``D/%`` in find_active_under catches the child, so
    deleting the parent directory D is blocked.
    """
    parent_dir = tmp_path / "D"
    parent_dir.mkdir()
    child_path = parent_dir / "movie.mkv"
    child_path.write_text("fake content")

    ob = _obligation(dispatched_path=str(child_path), min_seed_time_s=999999)
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(parent_dir)
    assert decision is not ALLOW


def test_sibling_prefix_boundary_safe_allow(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Obligation on D/, may_delete on 'D-other' → ALLOW (boundary-safe LIKE).

    The LIKE pattern uses ESCAPE so that ``D/%`` matches descendants of D
    but NOT paths starting with ``D-`` or ``Dx`` (sibling-prefix).
    """
    d_dir = tmp_path / "D"
    d_dir.mkdir()
    child_path = d_dir / "file.mkv"
    child_path.write_text("fake content")

    ob = _obligation(dispatched_path=str(child_path), min_seed_time_s=999999)
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    # may_delete a sibling-path that shares a prefix → ALLOW.
    sibling = tmp_path / "D-other"
    sibling.mkdir()
    decision = auth.may_delete(sibling)
    assert decision is ALLOW

    # Also test a same-parent prefix collision: "Dx".
    dx = tmp_path / "Dx"
    dx.mkdir()
    decision = auth.may_delete(dx)
    assert decision is ALLOW


def test_exact_path_match_veto(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Obligation on D/movie.mkv → may_delete(D/movie.mkv) VETOes (exact match)."""
    parent_dir = tmp_path / "D"
    parent_dir.mkdir()
    child_path = parent_dir / "movie.mkv"
    child_path.write_text("fake content")

    ob = _obligation(dispatched_path=str(child_path), min_seed_time_s=999999)
    store.seed.add(ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(child_path)
    assert decision is not ALLOW


def test_mixed_obligations_one_unmet_vetoes_directory(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Two obligations under D, one MET one UNMET (both files exist) → may_delete(D) VETOes.

    The iteration in may_delete skips the MET obligation (seedtime elapsed),
    then hits the UNMET one and returns VETO — proving the first unmet wins.
    """
    parent_dir = tmp_path / "D"
    parent_dir.mkdir()

    met_path = parent_dir / "met.mkv"
    met_path.write_text("fake content")
    unmet_path = parent_dir / "unmet.mkv"
    unmet_path.write_text("fake content")

    # MET: seedtime already elapsed.
    met_ob = _obligation(
        dispatched_path=str(met_path),
        min_seed_time_s=3600,
        added_at=int(time.time()) - 100_000,
        info_hash="aaaa1111aaaa",
    )
    store.seed.add(met_ob)

    # UNMET: seedtime NOT elapsed.
    unmet_ob = _obligation(
        dispatched_path=str(unmet_path),
        min_seed_time_s=999999,
        info_hash="bbbb2222bbbb",
        added_at=int(time.time()),
    )
    store.seed.add(unmet_ob)

    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    decision = auth.may_delete(parent_dir)
    assert decision is not ALLOW

    # The VETO reason should reference the UNMET obligation, not the MET one.
    reason_str = str(decision)
    assert "bbbb2222" in reason_str
    assert "aaaa1111" not in reason_str


# ═══════════════════════════════════════════════════════════════════════════
# STRICT PERMIT family (operator ruling R1) and owed_until (R2)
# ═══════════════════════════════════════════════════════════════════════════


class _SpyConnection(sqlite3.Connection):
    """A real connection that records whether it was closed.

    ``sqlite3.Connection.close`` cannot be patched on an instance (a C type), so
    the spy is a subclass handed to the real ``sqlite3.connect`` as its factory.
    """

    opened: list[_SpyConnection] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Open the connection and register it.

        Args:
            *args: Positional arguments of :class:`sqlite3.Connection`.
            **kwargs: Keyword arguments of :class:`sqlite3.Connection`.
        """
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.closed = False
        _SpyConnection.opened.append(self)

    def close(self) -> None:
        """Close the connection and record it."""
        self.closed = True
        super().close()


def _spy_connect(monkeypatch: pytest.MonkeyPatch) -> list[_SpyConnection]:
    """Route ``sqlite3.connect`` through :class:`_SpyConnection` from now on.

    ``sqlite3`` is one module object, so this reaches every caller: install it
    only once the store is written, so the list holds the permit's connections.

    Args:
        monkeypatch: Pytest monkeypatch fixture.

    Returns:
        The list every connection opened from now on is appended to.
    """
    real_connect = sqlite3.connect
    opened: list[_SpyConnection] = []
    monkeypatch.setattr(_SpyConnection, "opened", opened)

    def _connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        return real_connect(*args, factory=_SpyConnection, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _connect)
    return opened


def _owed_store(store: ConcreteAcquireStore, path: Path) -> int:
    """Record two unmet obligations under *path* and return the later of their due moments.

    Args:
        store: The acquire store to write.
        path: An existing directory the obligations sit under.

    Returns:
        ``max(added_at + min_seed_time_s)`` over the two obligations.
    """
    now = int(time.time())
    early = path / "early.mkv"
    late = path / "late.mkv"
    early.write_text("fake content")
    late.write_text("fake content")
    store.seed.add(_obligation(str(early), min_seed_time_s=1_000, added_at=now, info_hash="eeee1111eeee"))
    store.seed.add(_obligation(str(late), min_seed_time_s=50_000, added_at=now - 10, info_hash="ffff2222ffff"))
    return now - 10 + 50_000


def test_owed_until_is_the_latest_due_moment(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The fail-open authority's veto carries owed_until = max(added_at + min_seed_time_s)."""
    folder = tmp_path / "Show"
    folder.mkdir()
    expected = _owed_store(store, folder)

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert decision is not ALLOW
    assert decision.owed_until == expected  # type: ignore[union-attr]


def test_strict_permit_vetoes_with_owed_until(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The strict permit makes the same decision and carries the same owed_until."""
    folder = tmp_path / "Show"
    folder.mkdir()
    expected = _owed_store(store, folder)

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder)

    assert decision is not ALLOW
    assert decision.owed_until == expected  # type: ignore[union-attr]


def test_strict_permit_allows_without_obligation(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A readable store with nothing owed under the path → ALLOW."""
    store.seed.add(_obligation(str(tmp_path / "elsewhere.mkv")))

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")

    assert decision is ALLOW


def test_strict_permit_reads_an_idle_wal_store(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store whose last writer closed (no ``-shm``) is read: the owed obligation still vetoes."""
    folder = tmp_path / "Show"
    folder.mkdir()
    _owed_store(store, folder)
    store.close()
    leave_wal_database(tmp_path / "acquire.db")
    refuse_idle_wal_read_only(monkeypatch)

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder)

    assert decision is not ALLOW


def test_strict_permit_refuses_absent_store_and_creates_nothing(tmp_path: Path) -> None:
    """acquire.db absent → ObligationsUnreadable, and nothing appears: no file, no journal, no directory."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    with pytest.raises(ObligationsUnreadable):
        StrictDeletePermit(data_dir / "acquire.db", economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")
    with pytest.raises(ObligationsUnreadable):
        StrictDeletePermit(tmp_path / "missing" / "acquire.db", economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")

    assert list(data_dir.iterdir()) == []
    assert not (tmp_path / "missing").exists()


def test_strict_permit_refuses_corrupt_store_and_leaves_it(tmp_path: Path) -> None:
    """acquire.db of garbage bytes → ObligationsUnreadable; the file is left as it was, nothing beside it."""
    db_path = tmp_path / "acquire.db"
    garbage = b"this is not a database at all" * 64
    db_path.write_bytes(garbage)

    with pytest.raises(ObligationsUnreadable):
        StrictDeletePermit(db_path, economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")

    assert db_path.read_bytes() == garbage
    assert sorted(p.name for p in tmp_path.iterdir()) == ["acquire.db"]


def test_strict_permit_refuses_beside_a_quarantined_store(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """An empty store beside a quarantine file → ObligationsUnreadable: it holds none of the obligations (row 696).

    Design: docs/reference/storage.md#acquire-store-quarantine
    Contract: The library deletion's permit refuses while a quarantine file sits beside acquire.db.
    """
    _ = store.seed
    store.close()
    (tmp_path / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")

    with pytest.raises(ObligationsUnreadable):
        StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_strict_permit_refuses_when_the_store_folder_cannot_be_listed(tmp_path: Path) -> None:
    """The folder of acquire.db cannot be listed → ObligationsUnreadable, the store left closed (row 696, a1 #1).

    Design: docs/reference/storage.md#acquire-store-quarantine
    Contract: The library deletion's permit refuses while the folder of acquire.db cannot be listed.
    """
    folder = tmp_path / "data"
    folder.mkdir()
    empty = ConcreteAcquireStore(folder / "acquire.db")
    _ = empty.seed
    empty.close()
    (folder / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
    folder.chmod(0o300)
    try:
        with pytest.raises(ObligationsUnreadable, match="cannot be listed"):
            StrictDeletePermit(folder / "acquire.db", economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")
    finally:
        folder.chmod(0o700)


def test_strict_permit_refuses_locked_store(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """acquire.db held under an exclusive lock past the read timeout → ObligationsUnreadable."""
    store.seed.add(_obligation(str(tmp_path / "movie.mkv")))
    store.close()
    monkeypatch.setattr(delete_authority, "_READ_TIMEOUT_S", 0.1)
    holder = sqlite3.connect(tmp_path / "acquire.db")
    try:
        holder.execute("PRAGMA locking_mode = EXCLUSIVE")
        holder.execute("CREATE TABLE lock_probe (x INTEGER)")
        holder.commit()

        with pytest.raises(ObligationsUnreadable):
            StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(tmp_path / "movie.mkv")
    finally:
        holder.close()


def test_strict_permit_closes_its_connection_after_each_decision(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every decision opens one read-only connection and closes it — allowed, vetoed or refused (N3)."""
    folder = tmp_path / "Show"
    folder.mkdir()
    _owed_store(store, folder)
    spy_connect = _spy_connect(monkeypatch)
    permit = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES)

    assert permit.may_delete(tmp_path / "other.mkv") is ALLOW
    assert permit.may_delete(folder) is not ALLOW
    with patch.object(delete_authority, "_decide", side_effect=RuntimeError("lookup failed")):
        with pytest.raises(ObligationsUnreadable):
            permit.may_delete(folder)

    assert len(spy_connect) == 3
    assert all(conn.closed for conn in spy_connect)


# ═══════════════════════════════════════════════════════════════════════════
# K5 O-13: the authority reads the sweep's judgement (``satisfied_at``)
# ═══════════════════════════════════════════════════════════════════════════


def _judged_by_the_sweep(store: ConcreteAcquireStore, path: Path, *, info_hash: str = "5a715f1ed001") -> None:
    """Write an obligation far from its wall-clock floor, then mark it met the way the sweep does.

    Args:
        store: The store to write into.
        path: The dispatched path the obligation guards.
        info_hash: Torrent info-hash of the obligation.
    """
    store.seed.add(_obligation(str(path), min_seed_time_s=999_999, info_hash=info_hash))
    (row,) = store.seed.find_active_under(path)
    assert row.id is not None
    assert store.seed.mark_satisfied(row.id, int(time.time()), "ratio") == 1


def test_sweep_met_by_ratio_allows_before_the_wall_clock_floor(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """An obligation the sweep marked met by ratio ALLOWs although its seed-time floor is far off."""
    path = tmp_path / "movie.mkv"
    path.write_text("fake content")
    _judged_by_the_sweep(store, path)

    assert build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(path) is ALLOW


def test_unjudged_obligation_still_vetoes_until_its_floor(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """An obligation the sweep has not judged keeps the wall-clock arm: veto before the floor, ALLOW after."""
    early = tmp_path / "early.mkv"
    late = tmp_path / "late.mkv"
    early.write_text("fake content")
    late.write_text("fake content")
    store.seed.add(_obligation(str(early), min_seed_time_s=999_999, info_hash="0a0a0a0a0a0a"))
    store.seed.add(
        _obligation(str(late), min_seed_time_s=3_600, added_at=int(time.time()) - 100_000, info_hash="0b0b0b0b0b0b")
    )
    authority = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    assert authority.may_delete(early) is not ALLOW
    assert authority.may_delete(late) is ALLOW


def test_one_judged_one_unjudged_still_vetoes(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A folder holding a met obligation and an unjudged unmet one is still vetoed, naming the unmet one."""
    folder = tmp_path / "Show"
    folder.mkdir()
    met = folder / "met.mkv"
    owed = folder / "owed.mkv"
    met.write_text("fake content")
    owed.write_text("fake content")
    _judged_by_the_sweep(store, met, info_hash="aaaa0000aaaa")
    store.seed.add(_obligation(str(owed), min_seed_time_s=999_999, info_hash="bbbb1111bbbb"))

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert decision is not ALLOW
    assert "bbbb1111" in str(decision)
    assert "aaaa0000" not in str(decision)


def test_strict_permit_follows_the_sweep_judgement(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The strict permit makes the same decision: a sweep-met obligation ALLOWs, an unjudged one vetoes."""
    met = tmp_path / "met.mkv"
    owed = tmp_path / "owed.mkv"
    met.write_text("fake content")
    owed.write_text("fake content")
    _judged_by_the_sweep(store, met)
    store.seed.add(_obligation(str(owed), min_seed_time_s=999_999, info_hash="cccc2222cccc"))
    permit = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES)

    assert permit.may_delete(met) is ALLOW
    assert permit.may_delete(owed) is not ALLOW


# ═══════════════════════════════════════════════════════════════════════════
# K5 — the breach is emitted, one event per obligation marked
# ═══════════════════════════════════════════════════════════════════════════


class _Listing:
    """A torrent client whose by-hash listing answers each torrent it holds with its content path."""

    def __init__(self, contents: dict[str, Path] | None = None, *, seeding_from: Path | None = None) -> None:
        """Hold the torrents listed.

        Args:
            contents: Info hash → where its files lie.
            seeding_from: When given, every torrent asked is listed with its files there.
        """
        self.contents = contents or {}
        self.seeding_from = seeding_from

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held torrents among *hashes*.

        Args:
            hashes: The info hashes asked.

        Returns:
            The torrents held among them, each with its content path.
        """
        asked = {h.lower() for h in hashes}
        contents = dict.fromkeys(hashes, self.seeding_from) if self.seeding_from is not None else self.contents
        return [
            TorrentItem(hash=h, name=c.name, size_bytes=1, progress=1.0, state="uploading", content_path=c)
            for h, c in contents.items()
            if h.lower() in asked
        ]


def _bus_and_events() -> tuple[EventBus, list[SeedObligationBreached]]:
    """Build a bus that collects every ``SeedObligationBreached`` emitted on it.

    Returns:
        The bus and the list the events land in.
    """
    bus = EventBus()
    seen: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, seen.append)
    return bus, seen


def test_mark_breach_emits_one_event_per_obligation_marked(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A supersede over unmet obligations: exactly one ``SeedObligationBreached`` per row marked."""
    folder = tmp_path / "Show"
    store.seed.add(_obligation(str(folder / "S01E01.mkv"), info_hash="hashA", source_tracker="c411"))
    store.seed.add(_obligation(str(folder / "S01E02.mkv"), info_hash="hashB", source_tracker="draupnirr"))
    # Not marked: already breached, already released, and outside the folder.
    store.seed.add(_obligation(str(folder / "S01E03.mkv"), info_hash="hashC", breached_at=5))
    store.seed.add(_obligation(str(folder / "S01E04.mkv"), info_hash="hashD", released_at=5))
    store.seed.add(_obligation(str(tmp_path / "Other" / "x.mkv"), info_hash="hashE"))
    bus, seen = _bus_and_events()

    seeding = _Listing(seeding_from=folder)  # every torrent seeds from the folder the filing replaces
    build_delete_authority(store=store, torrent_client=seeding, economy=_ECONOMIES, event_bus=bus).mark_breach(folder)

    assert sorted((e.info_hash, e.source_tracker, e.dispatched_path) for e in seen) == [
        ("hashA", "c411", str(folder / "S01E01.mkv")),
        ("hashB", "draupnirr", str(folder / "S01E02.mkv")),
    ]


def test_mark_breach_announces_nothing_the_second_time(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A breach already recorded is not announced again."""
    folder = tmp_path / "Show"
    store.seed.add(_obligation(str(folder / "S01E01.mkv"), info_hash="hashA"))
    bus, seen = _bus_and_events()
    auth = build_delete_authority(
        store=store, torrent_client=_Listing(seeding_from=folder), economy=_ECONOMIES, event_bus=bus
    )

    auth.mark_breach(folder)
    auth.mark_breach(folder)

    assert [e.info_hash for e in seen] == ["hashA"]


def test_mark_breach_store_error_emits_none(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A fail-soft store error marks nothing, so it announces nothing — and never raises."""
    folder = tmp_path / "Show"
    store.seed.add(_obligation(str(folder / "S01E01.mkv"), info_hash="hashA"))
    bus, seen = _bus_and_events()

    auth = build_delete_authority(
        store=store, torrent_client=_Listing(seeding_from=folder), economy=_ECONOMIES, event_bus=bus
    )
    with patch.object(store.seed, "mark_breached_rows_under", side_effect=RuntimeError("db locked")):
        auth.mark_breach(folder)

    assert seen == []


def test_mark_breach_with_no_subscriber_still_records_the_breach(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """No subscriber on the bus: the breach is stamped and nothing raises."""
    folder = tmp_path / "Show"
    store.seed.add(_obligation(str(folder / "S01E01.mkv"), info_hash="hashA"))

    auth = build_delete_authority(
        store=store, torrent_client=_Listing(seeding_from=folder), economy=_ECONOMIES, event_bus=EventBus()
    )
    auth.mark_breach(folder)

    found = store.seed.find_by_dispatched_path(folder / "S01E01.mkv")
    assert found is not None
    assert found.breached_at is not None


def _owed_and_met_under(store: ConcreteAcquireStore, folder: Path) -> None:
    """Record, on files that exist under *folder*, one owed row (``owedHash``) and one met row (``metHash``).

    The met row is met by the wall clock on its seed floor (written an hour ago, owing a minute), the owed one
    owes far more than it has seeded: a supersede of *folder* is vetoed by the owed row alone.

    Args:
        store: The store to write to.
        folder: The library folder; created with both files.
    """
    (folder / "Season 01").mkdir(parents=True)
    (folder / "Season 02").mkdir()
    store.seed.add(_obligation(str(folder / "Season 01"), 60, info_hash="metHash", added_at=int(time.time()) - 3600))
    store.seed.add(_obligation(str(folder / "Season 02"), info_hash="owedHash"))


def _stamped(store: ConcreteAcquireStore) -> dict[str, bool]:
    """Read which unreleased rows carry a breach.

    Args:
        store: The store to read.

    Returns:
        Info hash → whether ``breached_at`` is set.
    """
    return {
        record.obligation.info_hash: record.obligation.breached_at is not None for record in store.seed.list_records()
    }


def test_mark_breach_after_a_veto_stamps_only_the_owed_row(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Row 1013: one folder, one row met and one owed, a veto: the owed row alone is stamped and announced."""
    folder = tmp_path / "Show"
    _owed_and_met_under(store, folder)
    bus, seen = _bus_and_events()
    seeding_here = _Listing({"metHash": folder / "Season 01", "owedHash": folder / "Season 02"})
    auth = build_delete_authority(store=store, torrent_client=seeding_here, economy=_ECONOMIES, event_bus=bus)
    assert auth.may_delete(folder) is not ALLOW

    auth.mark_breach(folder)

    assert [event.info_hash for event in seen] == ["owedHash"]
    assert _stamped(store) == {"metHash": False, "owedHash": True}


def test_mark_breach_stamps_a_row_whose_rules_are_unwritten_even_stamped_met(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Unknown is never free (O-3 B): a row of a tracker with no economy is owed, its ``satisfied_at`` aside."""
    folder = tmp_path / "Show"
    (folder / "Season 01").mkdir(parents=True)
    (folder / "Season 02").mkdir()
    store.seed.add(
        _obligation(str(folder / "Season 01"), 0, info_hash="unwrittenHash", source_tracker="tr4ker", satisfied_at=5)
    )
    store.seed.add(_obligation(str(folder / "Season 02"), 0, info_hash="metHash", satisfied_at=5))
    bus, seen = _bus_and_events()
    seeding_here = _Listing({"unwrittenHash": folder / "Season 01", "metHash": folder / "Season 02"})

    build_delete_authority(store=store, torrent_client=seeding_here, economy=_ECONOMIES, event_bus=bus).mark_breach(
        folder
    )

    assert [event.info_hash for event in seen] == ["unwrittenHash"]
    assert _stamped(store) == {"unwrittenHash": True, "metHash": False}


def test_mark_breach_judge_raising_stamps_nothing_and_announces_nothing(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The judge raises on the second row inside the stamp: the first row is not left stamped, nothing is announced."""
    folder = tmp_path / "Show"
    _owed_and_met_under(store, folder)
    store.seed.add(_obligation(str(folder / "Season 03"), info_hash="owedToo"))
    real_judge = delete_authority.judge
    calls: list[str] = []

    def _judge_then_raise(obligation: SeedObligation, *args: Any, **kwargs: Any) -> Any:
        calls.append(obligation.info_hash)
        if len(calls) > 1:
            raise RuntimeError("judge boom")
        return real_judge(obligation, *args, **kwargs)

    bus, seen = _bus_and_events()
    auth = build_delete_authority(
        store=store, torrent_client=_Listing(seeding_from=folder), economy=_ECONOMIES, event_bus=bus
    )
    with patch.object(delete_authority, "judge", side_effect=_judge_then_raise):
        auth.mark_breach(folder)

    assert len(calls) == 2
    assert seen == []
    assert _stamped(store) == {"metHash": False, "owedHash": False, "owedToo": False}


def test_mark_breach_store_refusing_the_stamp_leaves_nothing_stamped_nor_announced(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The store raises on the stamping UPDATE itself, after the judgement: nothing stamped, nothing announced."""
    folder = tmp_path / "Show"
    _owed_and_met_under(store, folder)
    store.seed.add(_obligation(str(folder / "Season 03"), info_hash="owedToo"))
    store.seed._conn.execute(
        "CREATE TRIGGER refuse_breach BEFORE UPDATE OF breached_at ON seed_obligation "
        "WHEN NEW.info_hash = 'owedToo' BEGIN SELECT RAISE(ABORT, 'disk I/O error'); END"
    )
    bus, seen = _bus_and_events()

    auth = build_delete_authority(
        store=store, torrent_client=_Listing(seeding_from=folder), economy=_ECONOMIES, event_bus=bus
    )
    auth.mark_breach(folder)

    assert seen == []
    assert _stamped(store) == {"metHash": False, "owedHash": False, "owedToo": False}


# ═══════════════════════════════════════════════════════════════════════════
# The one obligation reading (correction round 1: auditor [d95a32] points 4, 5, 8)
# ═══════════════════════════════════════════════════════════════════════════


def _completed(info_hash: str, added_on: datetime | None) -> TorrentItem:
    """A completed torrent as the client reports it, added at *added_on*."""
    return TorrentItem(
        hash=info_hash, name="Movie (2024)", size_bytes=1, progress=1.0, state="pausedUP", added_on=added_on
    )


def _c411_resolver() -> EntryTracker:
    """The tracker resolver of a configuration where c411 declares its economy."""
    economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=259_200)
    providers = {"c411": TrackerProviderConfig(enabled=True, economy=economy)}
    return EntryTracker(SimpleNamespace(tracker=TrackerConfig(providers=providers)))  # type: ignore[arg-type]


@pytest.mark.parametrize("met_first", [True, False])
def test_any_unmet_active_row_owes(store: ConcreteAcquireStore, met_first: bool) -> None:
    """Auditor 8: two active rows for one hash, one met and one unmet, in either insertion order: OWED."""
    met = _obligation(dispatched_path=None, info_hash="hashTwo", satisfied_at=1_800_000_000)
    unmet = _obligation(dispatched_path=None, info_hash="hashTwo")
    for row in (met, unmet) if met_first else (unmet, met):
        store.seed.add(row)
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    assert auth.obligation_state(_completed("hashTwo", datetime.fromtimestamp(1_700_000_000))) is ObligationState.OWED


@pytest.mark.parametrize(
    ("added_on", "state"),
    [
        (1_800_000_200, ObligationState.UNKNOWN),
        (1_800_000_000, ObligationState.FREE),
        (None, ObligationState.UNKNOWN),
    ],
    ids=["released_in_an_earlier_life", "released_in_this_life", "no_add_time"],
)
def test_a_released_row_frees_only_the_life_it_was_released_in(
    store: ConcreteAcquireStore, added_on: int | None, state: ObligationState
) -> None:
    """Auditor 5: a row released before the torrent was (re-)added says nothing of this torrent's seed.

    With no add time (a client that gives none) the life cannot be told, so the reading is UNKNOWN.
    """
    row_id = store.seed.add(_obligation(dispatched_path=None, info_hash="hashBack", added_at=1_799_000_000))
    store.seed.release(row_id, 1_800_000_100, "removedHere")
    # Wired as the composition wires it: with no tracker resolver nothing reads FREE (rows 832, 647).
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus(), entry_tracker=_c411_resolver())
    torrent = _completed("hashBack", datetime.fromtimestamp(added_on) if added_on is not None else None)

    assert auth.obligation_state(torrent) is state


def test_the_allow_all_permit_knows_no_obligation() -> None:
    """Auditor 4: the no-op permit knows nothing of any seed: UNKNOWN, never « nothing owed »."""
    assert AllowAllPermit().obligation_state(_completed("any", None)) is ObligationState.UNKNOWN


def test_an_unmet_obligation_reads_the_cross_seed_that_shares_its_files(store: ConcreteAcquireStore) -> None:
    """Audit 12 C: owed AND shared are independent facts: an unmet row beside a running pair says both."""
    store.seed.add(_obligation(dispatched_path=None, info_hash="hashOwe"))
    store.cross_seed_pairs.write_outcome("hashOwe", "v3x", state="active", at=1_800_000_000, entry_hash="entry001")

    reading = obligation_state(store, "hashOwe", added_on=None, rule_unknown=False, economies=_ECONOMIES)

    assert reading.state is ObligationState.OWED
    assert reading.shared is True


def test_an_unmet_obligation_whose_sharing_cannot_be_read_says_so(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit 12 C: still OWED, and flagged unreadable so that a reader deleting on OWED alone can keep."""

    def _locked(source_hash: str) -> list[object]:
        raise sqlite3.OperationalError("database is locked")

    store.seed.add(_obligation(dispatched_path=None, info_hash="hashOwe"))
    monkeypatch.setattr(store.cross_seed_pairs, "of_source", _locked)

    reading = obligation_state(store, "hashOwe", added_on=None, rule_unknown=False, economies=_ECONOMIES)

    assert reading.state is ObligationState.OWED
    assert reading.unreadable is True


# ═══════════════════════════════════════════════════════════════════════════
# SPELLINGS family (row 879): the Unicode form and the letter case of a path never let a folder go
# ═══════════════════════════════════════════════════════════════════════════

#: An invented accented title, composed (NFC), as the dispatch writes it on the row.
_TITLE_NFC = unicodedata.normalize("NFC", "\u00c9t\u00e9 Br\u00fbl\u00e9 (2031)")
#: The same title decomposed (NFD), as an HFS+ disk lists it and the index hands it to the deletion.
_TITLE_NFD = unicodedata.normalize("NFD", _TITLE_NFC)


def _accented_folder(tmp_path: Path) -> Path:
    """Create the film's folder (composed name) holding one file, and return it.

    Args:
        tmp_path: Pytest temp directory.

    Returns:
        The folder, spelt composed.
    """
    folder = tmp_path / "films" / _TITLE_NFC
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_text("fake content")
    return folder


def _spelt(path: Path, form: Literal["NFC", "NFD"]) -> Path:
    """Return *path* with its whole text in Unicode *form*.

    Args:
        path: A path.
        form: ``"NFC"`` or ``"NFD"``.

    Returns:
        The same path, every character in that form.
    """
    return Path(unicodedata.normalize(form, str(path)))


@pytest.mark.parametrize(("stored", "asked"), [("NFC", "NFD"), ("NFD", "NFC")])
def test_an_obligation_vetoes_its_folder_asked_in_the_other_unicode_form(
    store: ConcreteAcquireStore, tmp_path: Path, stored: Literal["NFC", "NFD"], asked: Literal["NFC", "NFD"]
) -> None:
    """The row spelt one way, the deletion asking the other: the pipeline's permit and the web's both veto."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(_spelt(folder, stored))))

    assert (
        build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(_spelt(folder, asked))
        is not ALLOW
    )
    assert (
        StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(_spelt(folder, asked)) is not ALLOW
    )


@pytest.mark.parametrize("asked", ["NFC", "NFD"])
def test_a_row_mixing_both_forms_vetoes_its_folder_asked_in_either(
    store: ConcreteAcquireStore, tmp_path: Path, asked: Literal["NFC", "NFD"]
) -> None:
    """A root typed composed and a title listed decomposed on the row: asked wholly in either form, it vetoes."""
    root = tmp_path / unicodedata.normalize("NFC", "m\u00e9dias")
    folder = root / _TITLE_NFC
    folder.mkdir(parents=True)
    store.seed.add(_obligation(f"{root}/{_TITLE_NFD}"))

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(_spelt(folder, asked))

    assert decision is not ALLOW


def test_a_file_under_an_accented_folder_vetoes_the_folder_asked_decomposed(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The descendant match holds across forms: the row names a file below the folder, composed."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(folder / "movie.mkv")))

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(
        _spelt(folder, "NFD")
    )

    assert decision is not ALLOW


def test_letter_case_does_not_let_an_owed_folder_go(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The library's disks are case-insensitive: a folder asked in other letter case is the row's folder."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(folder)))

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(
        folder.parent / _TITLE_NFD.upper()
    )

    assert decision is not ALLOW


def test_another_folder_sharing_the_accented_prefix_is_still_allowed(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The row is under "<title>-bis": the folder "<title>", asked decomposed, owes nothing."""
    folder = _accented_folder(tmp_path)
    other = folder.parent / f"{_TITLE_NFC}-bis"
    other.mkdir()
    (other / "movie.mkv").write_text("fake content")
    store.seed.add(_obligation(str(other / "movie.mkv")))

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(_spelt(folder, "NFD"))

    assert decision is ALLOW


def test_an_unaccented_folder_reads_as_before(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Control: an ASCII folder still vetoes on its own row and its sibling still goes."""
    folder = tmp_path / "films" / "Plain Film (2031)"
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_text("fake content")
    sibling = tmp_path / "films" / "Plain Film (2031) 2"
    sibling.mkdir()
    store.seed.add(_obligation(str(folder / "movie.mkv")))
    permit = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES)

    assert permit.may_delete(folder) is not ALLOW
    assert permit.may_delete(sibling) is ALLOW


def test_a_breach_on_an_accented_folder_asked_decomposed_is_recorded(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """mark_breach finds the composed rows under the folder asked decomposed; the prefix sibling stays."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(folder / "movie.mkv"), info_hash="hashIn"))
    store.seed.add(_obligation(f"{folder}-bis/movie.mkv", info_hash="hashSibling"))
    bus, seen = _bus_and_events()

    seeding_here = _Listing({"hashIn": folder / "movie.mkv", "hashSibling": Path(f"{folder}-bis/movie.mkv")})
    auth = build_delete_authority(store=store, torrent_client=seeding_here, economy=_ECONOMIES, event_bus=bus)
    auth.mark_breach(_spelt(folder, "NFD"))

    assert [event.info_hash for event in seen] == ["hashIn"]
    sibling = store.seed.find_by_dispatched_path(Path(f"{folder}-bis/movie.mkv"))
    assert sibling is not None
    assert sibling.breached_at is None


def test_the_exact_lookup_finds_a_row_asked_in_the_other_form(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """find_by_dispatched_path answers the same question the same way."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(folder / "movie.mkv"), info_hash="hashIn"))

    found = store.seed.find_by_dispatched_path(_spelt(folder / "movie.mkv", "NFD"))

    assert found is not None
    assert found.info_hash == "hashIn"


def test_a_row_marked_by_another_writer_between_the_choice_and_the_marking_is_not_returned(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The breach returns what THIS call marked: a candidate breached meanwhile is neither re-marked nor returned."""
    from personalscraper.acquire import store as store_module

    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(folder / "a.mkv"), info_hash="hashMine"))
    store.seed.add(_obligation(str(folder / "b.mkv"), info_hash="hashTheirs"))
    real = store_module.is_same_or_under

    def _meanwhile(candidate: str, root: Path) -> bool:
        # Another writer marks one candidate after the choice, before the marking statement.
        store._conn.execute("UPDATE seed_obligation SET breached_at = 7 WHERE info_hash = 'hashTheirs'")
        return real(candidate, root)

    monkeypatch.setattr(store_module, "is_same_or_under", _meanwhile)

    marked = store.seed.mark_breached_rows_under(_spelt(folder, "NFD"), 99)

    assert [(row.info_hash, row.breached_at) for row in marked] == [("hashMine", 99)]


def test_the_exact_arm_folds_an_ascii_case_difference(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """SQL's ``=`` never folded case (only its LIKE did, for ASCII): the folder itself, asked in capitals, vetoes."""
    folder = tmp_path / "films" / "Plain Film (2031)"
    folder.mkdir(parents=True)
    store.seed.add(_obligation(str(folder)))

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(
        folder.parent / "PLAIN FILM (2031)"
    )

    assert decision is not ALLOW


@pytest.mark.parametrize("under", [False, True])
def test_a_non_ascii_case_difference_is_folded_on_both_arms(
    store: ConcreteAcquireStore, tmp_path: Path, under: bool
) -> None:
    """LIKE never folded a non-ASCII letter: the row's small e acute and the question's capital meet."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(folder / "movie.mkv") if under else str(folder)))
    capital = unicodedata.normalize("NFC", _TITLE_NFC.replace("\u00e9", "\u00c9"))
    assert capital != _TITLE_NFC

    decision = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder.parent / capital)

    assert decision is not ALLOW


def _byte_exact_disk(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Make every path under *root* exist only in the exact bytes its listing holds, as on a Linux disk.

    The local disks fold the Unicode forms, so a stat of the other spelling succeeds here and the red of
    a byte-exact disk shows only on CI's Linux runner. Below *root*, ``Path.exists`` (the guard before
    the fix) and the helper's stat (the guard after it) both answer "absent" unless every component is
    one of its parent's listed names, byte for byte. The helper's listing is the disk's own, already
    in the bytes it holds.

    Args:
        monkeypatch: The test's monkeypatch.
        root: The folder below which names are byte-exact.
    """
    real_exists = Path.exists
    real_stat = path_forms._stat

    def _held_exactly(path: str) -> bool:
        relative = os.path.relpath(path, root)
        if relative.startswith(".."):
            return True
        parent = str(root)
        for part in Path(relative).parts:
            if part == ".":
                continue
            if part not in os.listdir(parent):
                return False
            parent = os.path.join(parent, part)
        return True

    def _exists(self: Path, *args: Any, **kwargs: Any) -> bool:
        return _held_exactly(str(self)) and real_exists(self, *args, **kwargs)

    def _stat(path: str) -> None:
        if not _held_exactly(path):
            raise FileNotFoundError(errno.ENOENT, "byte-exact disk", path)
        real_stat(path)

    monkeypatch.setattr(Path, "exists", _exists)
    monkeypatch.setattr(path_forms, "_stat", _stat)


@pytest.mark.parametrize(("on_disk", "on_row"), [("NFC", "NFD"), ("NFD", "NFC")])
def test_on_a_byte_exact_disk_the_folder_spelt_the_other_way_is_not_stale(
    store: ConcreteAcquireStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    on_disk: Literal["NFC", "NFD"],
    on_row: Literal["NFC", "NFD"],
) -> None:
    """The path-exists guard asks the disk in any spelling: the row's other form is not a stale obligation."""
    folder = tmp_path / "films" / unicodedata.normalize(on_disk, _TITLE_NFC)
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_text("fake content")
    store.seed.add(_obligation(str(_spelt(folder, on_row))))
    _byte_exact_disk(monkeypatch, tmp_path / "films")

    assert build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder) is not ALLOW
    assert StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder) is not ALLOW


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_an_obligation_whose_folder_is_gone_stays_inert_in_either_spelling(
    store: ConcreteAcquireStore, tmp_path: Path, form: Literal["NFC", "NFD"]
) -> None:
    """A row naming a folder absent under every spelling is still stale: the folder asked may go."""
    folder = tmp_path / "films" / _TITLE_NFC
    (tmp_path / "films").mkdir()
    store.seed.add(_obligation(str(_spelt(folder / "movie.mkv", form))))

    assert build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder) is ALLOW
    assert StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder) is ALLOW


def test_a_listing_error_in_the_path_exists_guard_refuses_never_allows(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A parent that cannot be listed is unknown, not absent: the permit raises, the deleter refuses."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(str(_spelt(folder, "NFD"))))
    _byte_exact_disk(monkeypatch, tmp_path / "films")

    def _refused(path: str) -> list[str]:
        raise PermissionError(errno.EACCES, "listing refused", path)

    monkeypatch.setattr(path_forms, "_listdir", _refused)

    with pytest.raises(ObligationsUnreadable):
        build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)
    with pytest.raises(ObligationsUnreadable):
        StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder)


# ═══════════════════════════════════════════════════════════════════════════
# A filed torrent no row records (row 873): unknown, never free
# ═══════════════════════════════════════════════════════════════════════════


def _filed_unrecorded(store: ConcreteAcquireStore, folder: Path, info_hash: str = "feed0001") -> None:
    """Record in the provenance a torrent filed into *folder*, with no obligation row.

    Args:
        store: The acquire store.
        folder: Where the dispatch filed it.
        info_hash: The torrent's info hash.
    """
    store.provenance.upsert_grab(info_hash, followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=1)
    store.provenance.set_dispatch(info_hash, dispatch_path=str(folder), dispatched_at=2)


@pytest.mark.parametrize(("stored", "asked"), [("NFC", "NFD"), ("NFD", "NFC")])
def test_a_filed_torrent_with_no_row_vetoes_its_folder_asked_in_either_form(
    store: ConcreteAcquireStore, tmp_path: Path, stored: Literal["NFC", "NFD"], asked: Literal["NFC", "NFD"]
) -> None:
    """No row, a provenance filing: both permits veto, undated, as unrecorded (ALLOW before row 873)."""
    folder = _accented_folder(tmp_path)
    _filed_unrecorded(store, _spelt(folder, stored))

    pipeline = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(
        _spelt(folder, asked)
    )
    web = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(_spelt(folder, asked))

    for decision in (pipeline, web):
        assert decision is not ALLOW
        assert (decision.state_unrecorded, decision.owed_until) == (True, None)  # type: ignore[union-attr]


def test_a_filed_torrent_with_no_row_leaves_a_sibling_folder_free(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Control: the filing vetoes its own folder only, not one sharing its name's prefix."""
    folder = _accented_folder(tmp_path)
    _filed_unrecorded(store, folder)
    sibling = folder.parent / f"{folder.name} Extended"
    sibling.mkdir()

    assert build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(sibling) is ALLOW


@pytest.mark.parametrize("other", ["met", "inert"])
def test_an_unrecorded_pack_beside_a_met_or_inert_row_still_vetoes_the_folder(
    store: ConcreteAcquireStore, tmp_path: Path, other: str
) -> None:
    """A show folder: one pack's row met (or its path gone), another pack filed with no row: VETO, unrecorded.

    The auditor's hole: the provenance arm was asked only when no active row lay under the folder.
    """
    folder = tmp_path / "Invented Show (2030)"
    (folder / "Season 01").mkdir(parents=True)
    row_path = folder / "Season 01" if other == "met" else folder / "Season 09"
    store.seed.add(
        _obligation(str(row_path), info_hash="feed0002", satisfied_at=1_700_000_000 if other == "met" else None)
    )
    _filed_unrecorded(store, folder / "Season 02", info_hash="feed0003")

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert decision is not ALLOW
    assert decision.state_unrecorded is True  # type: ignore[union-attr]


def test_an_unmet_debt_speaks_before_an_unrecorded_pack(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A known debt and an unrecorded filing under one folder: the debt's veto, with its date."""
    folder = tmp_path / "Invented Show (2030)"
    folder.mkdir()
    added_at = int(time.time())
    store.seed.add(_obligation(str(folder), info_hash="feed0004", min_seed_time_s=3_600, added_at=added_at))
    _filed_unrecorded(store, folder, info_hash="feed0005")

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert (decision.state_unrecorded, decision.owed_until) == (False, added_at + 3_600)  # type: ignore[union-attr]


def test_an_unmet_debt_speaks_before_an_absent_row_naming_no_tracker(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The back-fill's absent row (no tracker) beside a dated debt: the debt's veto, with its date."""
    folder = tmp_path / "Invented Show (2030)"
    folder.mkdir()
    added_at = int(time.time())
    store.seed.add(_obligation(str(folder), info_hash="feed0006", source_tracker="", seed_rule="unknown"))
    store.seed.add(_obligation(str(folder), info_hash="feed0007", min_seed_time_s=3_600, added_at=added_at))

    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)

    assert (decision.state_unrecorded, decision.owed_until) == (False, added_at + 3_600)  # type: ignore[union-attr]


def test_a_provenance_read_error_refuses_never_allows(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The unrecorded read raises: every deleter refuses (the cleaner's permit and the web's)."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    store.seed.add(_obligation(None, info_hash="feed0008"))  # opens the store, so the web permit can read it

    with patch.object(type(store.seed), "unrecorded_under", side_effect=sqlite3.OperationalError("database is locked")):
        with pytest.raises(ObligationsUnreadable):
            auth.may_delete(folder)
        with pytest.raises(ObligationsUnreadable):
            StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder)


# ═══════════════════════════════════════════════════════════════════════════
# Row 934 (DA-4): an unmet row with no path never hides its filed torrent
# ═══════════════════════════════════════════════════════════════════════════


def _both_permits(store: ConcreteAcquireStore, tmp_path: Path, folder: Path) -> list[Any]:
    """Ask the pipeline's permit and the web's for *folder*.

    Args:
        store: The acquire store (already opened by the caller's writes).
        tmp_path: The directory holding ``acquire.db``.
        folder: The folder about to be deleted.

    Returns:
        The two decisions, pipeline first.
    """
    pipeline = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)
    web = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder)
    return [pipeline, web]


@pytest.mark.parametrize(("row_hash", "filed_hash"), [("feed0934", "feed0934"), ("FEED0934", "feed0934")])
def test_an_unmet_row_with_no_path_vetoes_the_folder_its_torrent_is_filed_in(
    store: ConcreteAcquireStore, tmp_path: Path, row_hash: str, filed_hash: str
) -> None:
    """The red of row 934: a path-less unmet row hid its torrent from both checks (ALLOW before).

    The row is a row, so its torrent was not « unrecorded », and it names no path, so nothing lay under
    the folder. It names its tracker, floors and date: its veto is the dated debt (the auditor's ruling).
    Its hash in another letter case (row 922) is matched all the same.
    """
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    added_at = int(time.time())
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash=row_hash, added_at=added_at))
    _filed_unrecorded(store, folder, info_hash=filed_hash)

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is not ALLOW
        assert (decision.state_unrecorded, decision.owed_until) == (False, added_at + 3_600)
        assert decision.rules_unwritten_tracker is None


@pytest.mark.parametrize("satisfied", [None, 1_700_000_000], ids=["unjudged", "met"])
def test_a_path_less_row_whose_rules_are_not_written_vetoes_met_or_not(
    store: ConcreteAcquireStore, tmp_path: Path, satisfied: int | None
) -> None:
    """The auditor's parity: a tracker with no economy is unknown, never free; its veto names the tracker."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    store.seed.add(
        _obligation(None, min_seed_time_s=0, info_hash="feed0935", source_tracker="nowhere", satisfied_at=satisfied)
    )
    _filed_unrecorded(store, folder, info_hash="feed0935")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is not ALLOW
        assert (decision.rules_unwritten_tracker, decision.state_unrecorded, decision.owed_until) == (
            "nowhere",
            False,
            None,
        )


def test_a_path_less_row_naming_no_tracker_vetoes_as_unrecorded(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The loop's own split: a path-less row of no tracker (the back-fill's shape) says the state is unrecorded."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    store.seed.add(_obligation(None, min_seed_time_s=0, info_hash="feed0947", source_tracker="", seed_rule="unknown"))
    _filed_unrecorded(store, folder, info_hash="feed0947")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is not ALLOW
        assert (decision.state_unrecorded, decision.owed_until) == (True, None)


@pytest.mark.parametrize(("stored", "asked"), [("NFC", "NFD"), ("NFD", "NFC")])
def test_a_path_less_unmet_row_vetoes_its_filed_folder_asked_in_either_form(
    store: ConcreteAcquireStore, tmp_path: Path, stored: Literal["NFC", "NFD"], asked: Literal["NFC", "NFD"]
) -> None:
    """The path-less arm matches the filing as every other arm does (row 879): either Unicode form."""
    folder = _accented_folder(tmp_path)
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="feed0945"))
    _filed_unrecorded(store, _spelt(folder, stored), info_hash="feed0945")

    for decision in _both_permits(store, tmp_path, _spelt(folder, asked)):
        assert decision is not ALLOW
        assert decision.state_unrecorded is False


@pytest.mark.parametrize("filed", ["Season 01", "."], ids=["below", "itself"])
def test_a_path_less_unmet_row_filed_below_or_at_the_folder_vetoes_it(
    store: ConcreteAcquireStore, tmp_path: Path, filed: str
) -> None:
    """Whole components: a filing at the folder or under it vetoes it; the sibling test is the other side."""
    folder = tmp_path / "Invented Show (2030)"
    (folder / "Season 01").mkdir(parents=True)
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="feed0946"))
    _filed_unrecorded(store, folder / filed, info_hash="feed0946")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is not ALLOW


@pytest.mark.parametrize("case", ["met", "released", "floor_elapsed"])
def test_a_met_released_or_elapsed_path_less_row_keeps_its_folder_free(
    store: ConcreteAcquireStore, tmp_path: Path, case: str
) -> None:
    """Today's answer kept: only an unmet path-less row speaks; a met, released or elapsed one does not."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    fields: dict[str, Any] = {
        "met": {"satisfied_at": 1_700_000_000},
        "released": {"released_at": 1_700_000_000},
        "floor_elapsed": {"min_seed_time_s": 60, "added_at": int(time.time()) - 3_600},
    }[case]
    store.seed.add(_obligation(None, **{"info_hash": "feed0936", **fields}))
    _filed_unrecorded(store, folder, info_hash="feed0936")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is ALLOW


def test_a_released_row_beside_a_met_one_of_the_same_torrent_is_not_judged(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A torrent's earlier life released unmet, its row now met, both path-less: the released row owes nothing."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    store.seed.add(_obligation(None, info_hash="feed0944", released_at=1_700_000_000))
    store.seed.add(_obligation(None, info_hash="feed0944", satisfied_at=1_700_000_000))
    _filed_unrecorded(store, folder, info_hash="feed0944")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is ALLOW


def test_an_unmet_row_filed_elsewhere_keeps_the_provenance_folder_free(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Today's answer kept: the row names its own path, elsewhere; the folder the provenance names goes."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    store.seed.add(_obligation(str(elsewhere), min_seed_time_s=3_600, info_hash="feed0937"))
    _filed_unrecorded(store, folder, info_hash="feed0937")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is ALLOW


def test_a_path_less_unmet_row_filed_in_a_sibling_leaves_the_folder_free(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The match is by whole components: a filing in « … Extended » says nothing of the folder."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    sibling = tmp_path / "Invented Film (2031) Extended"
    sibling.mkdir()
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="feed0938"))
    _filed_unrecorded(store, sibling, info_hash="feed0938")

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is ALLOW


def test_a_path_less_unmet_row_with_no_provenance_stays_outside_the_arm(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The auditor's (1): a torrent still downloading has a row and no filing: nothing of it is under the folder."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="feed0939"))

    for decision in _both_permits(store, tmp_path, folder):
        assert decision is ALLOW


def test_a_path_less_debt_joins_the_debts_under_the_folder(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A debt under the folder and a later path-less one filed there: one dated veto, owed until the later."""
    folder = tmp_path / "Invented Show (2030)"
    folder.mkdir()
    added_at = int(time.time())
    store.seed.add(_obligation(str(folder), info_hash="feed0940", min_seed_time_s=3_600, added_at=added_at))
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="feed0941", added_at=added_at + 600))
    _filed_unrecorded(store, folder, info_hash="feed0941")

    for decision in _both_permits(store, tmp_path, folder):
        assert (decision.state_unrecorded, decision.owed_until) == (False, added_at + 600 + 3_600)


def test_a_path_less_debt_speaks_before_an_unrecorded_filing(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """torrent-mate#1463's order kept: a path-less debt's dated veto before a filing no row records."""
    folder = tmp_path / "Invented Show (2030)"
    folder.mkdir()
    added_at = int(time.time())
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="feed0948", added_at=added_at))
    _filed_unrecorded(store, folder / "Season 01", info_hash="feed0948")
    _filed_unrecorded(store, folder / "Season 02", info_hash="feed0949")

    for decision in _both_permits(store, tmp_path, folder):
        assert (decision.state_unrecorded, decision.owed_until) == (False, added_at + 3_600)


@pytest.mark.parametrize("stage", ["bare", "completed"])
def test_a_cross_seed_entrys_row_and_its_filed_origin_keep_todays_answer(
    store: ConcreteAcquireStore, tmp_path: Path, stage: str
) -> None:
    """The auditor's (2): an injected entry sharing the origin's files, the origin filed at F, its own row met.

    The entry's hash is in no provenance, so this arm never reads its row. Bare (the back-fill wrote it
    between verify and owe, path-less): nothing vetoes F, as before. Completed by ``owe``
    (torrent-mate#1463) with the shared files' path, F here: the debt arm vetoes F, as before.
    """
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    store.seed.add(_obligation(str(folder), info_hash="0a0a0942", satisfied_at=1_700_000_000))
    _filed_unrecorded(store, folder, info_hash="0a0a0942")
    store.seed.add(_obligation(None, min_seed_time_s=3_600, info_hash="e1e10942"))
    if stage == "completed":
        completed = _obligation(str(folder), min_seed_time_s=3_600, info_hash="e1e10942", cross_seed_of="0a0a0942")
        assert store.seed.add_or_complete_cross_seed(completed) == "completed"

    for decision in _both_permits(store, tmp_path, folder):
        if stage == "bare":
            assert decision is ALLOW
        else:
            assert decision is not ALLOW
            assert decision.state_unrecorded is False


def test_a_path_less_read_error_refuses_never_allows(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The path-less read raises: every deleter refuses (the cleaner's permit and the web's)."""
    folder = tmp_path / "Invented Film (2031)"
    folder.mkdir()
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    store.seed.add(_obligation(None, info_hash="feed0943"))

    with patch.object(
        type(store.seed), "pathless_filed_under", side_effect=sqlite3.OperationalError("database is locked")
    ):
        with pytest.raises(ObligationsUnreadable):
            auth.may_delete(folder)
        with pytest.raises(ObligationsUnreadable):
            StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(folder)
