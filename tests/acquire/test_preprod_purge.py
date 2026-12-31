"""Tests for the preprod purge (``acquire.preprod_purge``).

The preprod shares prod's torrent client in its own category. Each night it
deletes the torrents it owns whose seed obligation is written as met, and keeps
every other one, saying why. Fake client, real store over a temp
``acquire-staging.db``, a recording journal. ``tmp_path`` is never a mount
point, so the guard's ``is_mounted`` is patched; the Config is built before the
environment is switched to ``staging``.
"""

from __future__ import annotations

import logging
import sqlite3
import unicodedata
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import PreprodPurgeCompleted
from personalscraper.acquire.preprod_purge import (
    PurgeDecision,
    PurgeVerdict,
    purge_preprod_downloads,
)
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf import ids as CID
from personalscraper.conf import sandbox_guard
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    ProductionScope,
    TorrentClientEntry,
    TorrentConfig,
    TorrentScope,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.conf.sandbox_guard import SandboxGuardError
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_NOW = 1_800_000_000
_CATEGORY = "tm-preprod"
_TAGS = ["c411", "tm-preprod", SEED_PURE]
_MARKER = sandbox_guard.root_marker(Environment.STAGING)


class FakeClient:
    """A torrent client listing fixed completed torrents and recording deletions."""

    def __init__(
        self,
        items: list[TorrentItem],
        *,
        list_error: Exception | None = None,
        delete_errors: dict[str, Exception] | None = None,
    ) -> None:
        """Store the canned torrents and the errors to raise.

        Args:
            items: Completed torrents the client holds.
            list_error: When set, ``get_completed`` raises it.
            delete_errors: Per-hash errors ``delete`` raises.
        """
        self.items = items
        self.foreign: list[TorrentItem] = []
        self.whole_error: Exception | None = None
        self.list_error = list_error
        self.delete_errors = delete_errors or {}
        self.calls: list[str] = []
        self.deleted: list[tuple[str, bool]] = []

    def get_all_hashes(self) -> set[str]:
        """Return the hashes of the scope's own torrents, as a scoped client lists them."""
        return {item.hash for item in self.items}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the scope's own torrents among *hashes*."""
        return [item for item in self.items if item.hash in hashes]

    def get_all_hashes_whole(self) -> set[str]:
        """Return every hash of the shared client, the other instances' included (or raise)."""
        self.calls.append("list_whole")
        if self.whole_error is not None:
            raise self.whole_error
        return {item.hash for item in [*self.items, *self.foreign]}

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents among *hashes*, whoever's."""
        return [item for item in [*self.items, *self.foreign] if item.hash in hashes]

    def get_completed(self) -> list[TorrentItem]:
        """Record the call; raise the configured error or return the torrents."""
        self.calls.append("get_completed")
        if self.list_error is not None:
            raise self.list_error
        return list(self.items)

    def delete(self, hash: str, *, delete_files: bool = False) -> None:  # the client's own signature
        """Record the call; raise the configured error for that hash."""
        self.calls.append("delete")
        if hash in self.delete_errors:
            raise self.delete_errors[hash]
        self.deleted.append((hash, delete_files))


class Roots:
    """The temp preprod roots: one storage disk, the staging dir and the download root."""

    def __init__(self, tmp_path: Path) -> None:
        """Create the three marked roots under *tmp_path*.

        Args:
            tmp_path: Per-test directory.
        """
        self.disk = self._marked(tmp_path / "disk")
        self.staging = self._marked(tmp_path / "staging")
        self.download = self._marked(tmp_path / "download")
        self.data = tmp_path / "data"
        self.data.mkdir()

    @staticmethod
    def _marked(root: Path) -> Path:
        """Create *root* with the preprod marker and return it."""
        root.mkdir()
        (root / _MARKER).write_text("", encoding="utf-8")
        return root


@pytest.fixture
def roots(tmp_path: Path) -> Roots:
    """Return the temp preprod roots."""
    return Roots(tmp_path)


@pytest.fixture
def mounted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every path reads as mounted."""
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp ``acquire-staging.db``, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire-staging.db"))
    try:
        yield s
    finally:
        s.close()


def _config(roots: Roots, scope: TorrentScope | None | str = "default") -> Config:
    """Build the preprod Config over *roots* (built in prod, before the env switch).

    Args:
        roots: The temp roots.
        scope: The client scope; ``"default"`` builds the preprod scope over the download root.

    Returns:
        The Config, with a ``c411`` tracker holding an economy block and a ``draupnirr`` one without.
    """
    if scope == "default":
        scope = TorrentScope(category=_CATEGORY, download_root=roots.download)
    economy = TrackerEconomyConfig(target_ratio=1.0, min_seed_time=259_200)
    return Config(
        paths=PathConfig(torrent_complete_dir=roots.download, staging_dir=roots.staging, data_dir=roots.data),
        disks=[DiskConfig(id="disk_a", path=roots.disk, categories=list(CID.BUILTIN_CATEGORY_IDS))],
        staging_dirs=CANONICAL_STAGING_DIRS,
        torrent=TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry(scope=scope)}),  # type: ignore[arg-type]
        tracker=TrackerConfig(
            providers={
                "c411": TrackerProviderConfig(enabled=True, economy=economy),
                "draupnirr": TrackerProviderConfig(enabled=True),
            }
        ),
    )


@pytest.fixture
def staging(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Return the switch that puts the process in ``staging`` (called once the Config is built)."""
    return lambda: monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")


def _item(
    roots: Roots,
    info_hash: str,
    *,
    category: str = _CATEGORY,
    tags: list[str] | None = None,
    save_path: str | None = None,
    content_path: Path | None | str = "default",
) -> TorrentItem:
    """Build a completed torrent saved under the download root by default."""
    if content_path == "default":
        content_path = roots.download / f"Release.{info_hash}"
    return TorrentItem(
        hash=info_hash,
        name=f"Release.{info_hash}",
        size_bytes=1024,
        progress=1.0,
        state="uploading",
        content_path=content_path,  # type: ignore[arg-type]
        category=category,
        tags=list(_TAGS) if tags is None else tags,
        save_path=str(roots.download) if save_path is None else save_path,
    )


def _oblige(store: ConcreteAcquireStore, info_hash: str, *, met: bool) -> int:
    """Insert a C411 obligation, met or not, and return its id."""
    return store.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=_NOW - 400_000,
            satisfied_at=_NOW - 10 if met else None,
        )
    )


def _released_at(store: ConcreteAcquireStore, obligation_id: int) -> int | None:
    """Read one obligation's ``released_at`` back."""
    conn = sqlite3.connect(store._db_path)
    try:
        return conn.execute("SELECT released_at FROM seed_obligation WHERE id = ?", (obligation_id,)).fetchone()[0]  # type: ignore[no-any-return]
    finally:
        conn.close()


class Run:
    """One purge run's inputs and what it did."""

    def __init__(self) -> None:
        """Start with an empty journal and no event."""
        self.journal: list[Path] = []
        self.stages: list[tuple[str, str]] = []
        self.intent_error: Exception | None = None
        self.client: FakeClient | None = None
        self.events: list[Event] = []
        self.bus = EventBus()
        self.bus.subscribe(PreprodPurgeCompleted, self.events.append)

    def __call__(
        self,
        store: ConcreteAcquireStore,
        client: FakeClient,
        config: Config,
        *,
        dry_run: bool = False,
        max_purged: int = 20,
    ) -> list[PurgeDecision]:
        """Run one purge with the recording journal and bus."""
        self.client = client
        return purge_preprod_downloads(
            store,  # type: ignore[arg-type]
            client,  # type: ignore[arg-type]
            config,
            now=_NOW,
            dry_run=dry_run,
            max_purged=max_purged,
            event_bus=self.bus,
            journal=self._trace,
        )

    def _trace(self, path: Path, stage: str) -> None:
        """Record one stage: ``journal`` keeps the acts' own rows, ``stages`` every row, in the client's order."""
        if stage == "intent" and self.intent_error is not None:
            raise self.intent_error
        self.stages.append((path.name, stage))
        if self.client is not None:
            self.client.calls.append(f"journal:{stage}")
        if stage == "done":
            self.journal.append(path)


@pytest.fixture
def run() -> Run:
    """Return a fresh purge runner."""
    return Run()


def _verdicts(decisions: list[PurgeDecision]) -> dict[str, PurgeVerdict]:
    """Map each decision's hash to its verdict."""
    return {d.info_hash: d.verdict for d in decisions}


# -- purged ----------------------------------------------------------------------------------------


def test_met_obligation_is_purged_released_and_journaled(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A met obligation: the client deletes the torrent and its files, the row is released, one journal entry."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    item = _item(roots, "aaaa")
    client = FakeClient([item])
    staging()
    decisions = run(store, client, config)
    assert decisions == [PurgeDecision("aaaa", item.name, PurgeVerdict.PURGED, oid)]
    assert client.deleted == [("aaaa", True)]
    assert _released_at(store, oid) == _NOW
    assert run.journal == [item.content_path]


def test_a_ratio_torrent_is_never_purged(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """RWK keeps a torrent past what it owes: the purge does not even judge it."""
    oid = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", tags=[*_TAGS, "rwk-preprod"])])
    config = _config(roots)
    staging()
    assert run(store, client, config) == []
    assert client.deleted == []
    assert _released_at(store, oid) is None


def test_purge_release_says_gone_from_client(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """The purge removes the torrent itself: its release is the contract's « by any other way »."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    run(store, client, config)
    conn = sqlite3.connect(store._db_path)
    try:
        row = conn.execute("SELECT released_at, released_by FROM seed_obligation WHERE id = ?", (oid,)).fetchone()
    finally:
        conn.close()
    assert row == (_NOW, "goneFromClient")


def test_summary_event_counts_purged_and_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """One ``PreprodPurgeCompleted`` per run carries the purged and kept counts."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    _oblige(store, "bbbb", met=False)
    staging()
    run(store, FakeClient([_item(roots, "aaaa"), _item(roots, "bbbb"), _item(roots, "cccc")]), config)
    assert len(run.events) == 1
    event = run.events[0]
    assert isinstance(event, PreprodPurgeCompleted)
    assert (event.purged, event.kept, event.dry_run) == (1, 2, False)


# -- kept: the obligation --------------------------------------------------------------------------


def test_unmet_obligation_is_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """An obligation not yet met keeps its torrent; nothing is released or journaled."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=False)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    decisions = run(store, client, config)
    assert decisions[0].verdict is PurgeVerdict.KEPT_UNMET
    assert decisions[0].obligation_id == oid
    assert client.deleted == []
    assert _released_at(store, oid) is None
    assert run.journal == []


def test_torrent_without_obligation_is_kept_unknown(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """No obligation row keeps the torrent, even from a tracker with no economy block (O-3 B)."""
    config = _config(roots)
    draupnirr_tags = ["draupnirr", "tm-preprod", SEED_PURE]
    client = FakeClient([_item(roots, "aaaa"), _item(roots, "bbbb", tags=draupnirr_tags)])
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_UNKNOWN, "bbbb": PurgeVerdict.KEPT_UNKNOWN}
    assert all(d.obligation_id is None for d in decisions)
    assert client.deleted == []
    assert run.journal == []


def test_a_met_row_of_a_tracker_without_economy_is_kept_unknown(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Red (rows 832, 647): a MET row whose tracker declares no economy is kept, through the shared predicate.

    Replaces the two tests of ``_purgeable_without_obligation`` (removed: the purge reads « unknown » from
    ``obligation_state`` alone). At origin/develop this torrent was PURGED with its files: its row alone read
    FREE (an economy removed since the row was met, or a cross-seed's row met on its 0 / 0.0 floors).
    """
    config = _config(roots)
    oid = store.seed.add(
        SeedObligation(
            info_hash="aaaa",
            source_tracker="draupnirr",
            min_seed_time_s=0,
            min_ratio=0.0,
            added_at=_NOW - 400_000,
            satisfied_at=_NOW - 10,
        )
    )
    client = FakeClient([_item(roots, "aaaa", tags=["draupnirr", "tm-preprod", SEED_PURE])])
    staging()
    decisions = run(store, client, config)
    assert decisions == [PurgeDecision("aaaa", "Release.aaaa", PurgeVerdict.KEPT_UNKNOWN, oid)]
    assert client.deleted == []
    assert _released_at(store, oid) is None
    assert run.journal == []


def test_a_seed_time_only_row_met_by_nothing_yet_is_kept_unmet(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Red c: a seed-time-only row at 10 h of 48 h, whatever the ratio, is unmet: the purge keeps it."""
    config = _config(roots)
    oid = store.seed.add(
        SeedObligation(
            info_hash="aaaa",
            source_tracker="c411",
            min_seed_time_s=172_800,
            min_ratio=1.0,
            added_at=_NOW - 36_000,
            seed_rule="time_only",
        )
    )
    staging()
    decisions = run(store, FakeClient([_item(roots, "aaaa")]), config)
    assert decisions[0].verdict is PurgeVerdict.KEPT_UNMET
    assert _released_at(store, oid) is None


def test_unreadable_store_keeps_the_torrent(
    roots: Roots,
    mounted: None,
    staging: Callable[[], None],
    store: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A store that cannot answer keeps the torrent as unknown and says why."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)

    def _locked(info_hash: str) -> SeedObligation | None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.seed, "find_active_by_hash", _locked)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    with caplog.at_level(logging.WARNING):
        decisions = run(store, client, config)
    assert decisions[0].verdict is PurgeVerdict.KEPT_UNKNOWN
    assert client.deleted == []
    assert "acquire.preprod_purge.store_unreadable" in caplog.text


# -- kept: the scope -------------------------------------------------------------------------------


def test_another_category_is_never_seen(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A torrent of another category (prod's) is in no decision and is never deleted, even with a met row."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", category="movies")])
    staging()
    assert run(store, client, config) == []
    assert client.deleted == []


def test_missing_instance_tag_is_out_of_scope(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A torrent in the category but without every instance tag is kept as out of scope, seed-pure or not."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    _oblige(store, "bbbb", met=True)
    client = FakeClient([_item(roots, "aaaa", tags=["c411", SEED_PURE]), _item(roots, "bbbb", tags=[])])
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {
        "aaaa": PurgeVerdict.KEPT_OUT_OF_SCOPE,
        "bbbb": PurgeVerdict.KEPT_OUT_OF_SCOPE,
    }
    assert client.deleted == []


def test_instance_tag_alone_is_in_scope_for_grabs_and_cross_seeds(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """The instance tag is the match: a grab without seed-pure and a seed-only cross-seed are both purged."""
    scope = TorrentScope(category=_CATEGORY, download_root=roots.download, v0_seed_pure=False)
    config = _config(roots, scope=scope)
    _oblige(store, "aaaa", met=True)
    _oblige(store, "bbbb", met=True)
    grab = _item(roots, "aaaa", tags=["c411", *scope.grab_tags])
    cross_seed = _item(roots, "bbbb", tags=["c411", *scope.cross_seed_tags])
    assert SEED_PURE not in grab.tags
    assert SEED_ONLY in cross_seed.tags
    staging()
    decisions = run(store, FakeClient([grab, cross_seed]), config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.PURGED, "bbbb": PurgeVerdict.PURGED}


@pytest.mark.parametrize("where", ["elsewhere", "", "sibling"])
def test_save_path_outside_the_download_root_is_out_of_scope(
    roots: Roots,
    mounted: None,
    staging: Callable[[], None],
    store: ConcreteAcquireStore,
    run: Run,
    tmp_path: Path,
    where: str,
) -> None:
    """A save path outside the download root (or none, or a prefix-sharing sibling) is out of scope."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    save_path = {"elsewhere": str(tmp_path / "elsewhere"), "": "", "sibling": str(roots.download) + "-prod"}[where]
    client = FakeClient([_item(roots, "aaaa", save_path=save_path)])
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUT_OF_SCOPE
    assert client.deleted == []


def test_a_hash_the_client_lists_in_upper_case_finds_its_lower_case_obligation(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """The store keeps hashes lower-case: an upper-case client hash still finds its met obligation."""
    config = _config(roots)
    oid = _oblige(store, "abcdef", met=True)
    client = FakeClient([_item(roots, "ABCDEF")])
    staging()
    decisions = run(store, client, config)
    assert decisions[0].verdict is PurgeVerdict.PURGED
    assert decisions[0].obligation_id == oid
    assert client.deleted == [("ABCDEF", True)]


def test_an_empty_save_path_is_out_of_scope_even_when_the_working_directory_is_in_the_root(
    roots: Roots,
    mounted: None,
    staging: Callable[[], None],
    store: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty save path resolves to the working directory: it must be refused, not read as that directory."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", save_path="")])
    monkeypatch.chdir(roots.download)
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUT_OF_SCOPE
    assert client.deleted == []


# -- kept: the roots -------------------------------------------------------------------------------


def test_content_path_outside_the_roots_is_kept_and_the_guard_logged(
    roots: Roots,
    mounted: None,
    staging: Callable[[], None],
    store: ConcreteAcquireStore,
    run: Run,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A content path the guard refuses keeps the torrent; the refusal is logged."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", content_path=tmp_path / "medias" / "Film")])
    staging()
    with caplog.at_level(logging.WARNING):
        decisions = run(store, client, config)
    assert decisions[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []
    assert _released_at(store, oid) is None
    assert "acquire.preprod_purge.guard_refused" in caplog.text


def test_content_path_under_another_preprod_root_than_the_download_root_is_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """The save path is in the download root but the content path is in the staging root: kept, never deleted."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", content_path=roots.staging / "Release.aaaa")])
    staging()
    decisions = run(store, client, config)
    assert decisions[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []
    assert _released_at(store, oid) is None
    assert run.journal == []


def test_content_path_escaping_by_symlink_is_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run, tmp_path: Path
) -> None:
    """A content path inside the download root that is a symlink out of every root is kept."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    outside = tmp_path / "medias"
    outside.mkdir()
    link = roots.download / "Release.aaaa"
    link.symlink_to(outside)
    client = FakeClient([_item(roots, "aaaa", content_path=link)])
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []


def test_unmarked_root_keeps_the_torrent(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A download root that lost its marker (a dropped disk) keeps everything under it."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    (roots.download / _MARKER).unlink()
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []


def test_content_path_that_is_a_root_itself_is_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A torrent whose content path is the download root itself is kept: the purge never aims at a whole root."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", content_path=roots.download)])
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []


def test_content_path_that_is_an_accented_root_spelt_decomposed_is_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Row 879: a root configured composed, the client naming it decomposed, is still a root: kept.

    The storage disk lies under the download root here, so the content path passes the download-root test
    and only the "a root itself" comparison stands between the purge and the whole disk.
    """
    roots.disk = Roots._marked(roots.download / unicodedata.normalize("NFC", "Biblioth\u00e8que"))
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    decomposed = Path(unicodedata.normalize("NFD", str(roots.disk)))
    client = FakeClient([_item(roots, "aaaa", content_path=decomposed)])
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []


def test_missing_content_path_is_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A torrent the client gives no content path for is kept outside the roots."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa", content_path=None)])
    staging()
    assert run(store, client, config)[0].verdict is PurgeVerdict.KEPT_OUTSIDE_ROOT
    assert client.deleted == []


# -- dry run, cap, client errors -------------------------------------------------------------------


def test_dry_run_deletes_marks_and_journals_nothing(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """``dry_run`` reports what would go and writes nothing anywhere."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    decisions = run(store, client, config, dry_run=True)
    assert decisions[0].verdict is PurgeVerdict.PURGED
    assert client.deleted == []
    assert "delete" not in client.calls
    assert _released_at(store, oid) is None
    assert run.journal == []
    assert isinstance(run.events[0], PreprodPurgeCompleted)
    assert run.events[0].dry_run is True


def test_cap_purges_at_most_max(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """With N+1 met torrents and a cap of N, N are purged and the last one is kept at the cap."""
    config = _config(roots)
    hashes = ["aaaa", "bbbb", "cccc"]
    ids = {h: _oblige(store, h, met=True) for h in hashes}
    client = FakeClient([_item(roots, h) for h in hashes])
    staging()
    decisions = run(store, client, config, max_purged=2)
    assert _verdicts(decisions) == {
        "aaaa": PurgeVerdict.PURGED,
        "bbbb": PurgeVerdict.PURGED,
        "cccc": PurgeVerdict.KEPT_CAP,
    }
    assert [h for h, _ in client.deleted] == ["aaaa", "bbbb"]
    assert _released_at(store, ids["cccc"]) is None
    assert len(run.journal) == 2


def test_failed_delete_is_kept_and_the_run_continues(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A delete the client refuses keeps the torrent unmarked and unjournaled; the next one is still purged."""
    config = _config(roots)
    first, second = _oblige(store, "aaaa", met=True), _oblige(store, "bbbb", met=True)
    client = FakeClient([_item(roots, "aaaa"), _item(roots, "bbbb")], delete_errors={"aaaa": RuntimeError("503")})
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_CLIENT_ERROR, "bbbb": PurgeVerdict.PURGED}
    assert _released_at(store, first) is None
    assert _released_at(store, second) == _NOW
    assert run.journal == [roots.download / "Release.bbbb"]
    # The intent written before the refused delete is closed « unknown »: what the call destroyed is not known.
    assert run.stages[:2] == [("Release.aaaa", "intent"), ("Release.aaaa", "unknown")]


def test_the_intent_is_journaled_before_the_client_deletes(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """[reading of torrent-mate#1527] the journal row precedes the delete: no file goes untraced."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    run(store, client, config)
    assert client.calls[-3:] == ["journal:intent", "delete", "journal:done"]


def test_a_journal_that_cannot_write_the_intent_keeps_the_torrent(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """No intent row, no delete: the torrent stays, its obligation unreleased, and the verdict says why."""
    config = _config(roots)
    obligation = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa")])
    run.intent_error = OSError("disk full")
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_JOURNAL_UNAVAILABLE}
    assert client.deleted == [] and run.journal == []
    assert _released_at(store, obligation) is None


def test_torrents_merely_decided_on_cost_one_listing_of_the_whole_client(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """[reading of torrent-mate#1527] three torrents decided on and none deleted: one listing serves the run."""
    config = _config(roots)
    for info_hash in ("aaaa", "bbbb", "cccc"):
        _oblige(store, info_hash, met=True)
    client = FakeClient([_item(roots, h) for h in ("aaaa", "bbbb", "cccc")])
    staging()
    decisions = run(store, client, config, dry_run=True)
    assert [d.verdict for d in decisions] == [PurgeVerdict.PURGED] * 3
    assert client.calls.count("list_whole") == 1


def test_each_delete_with_files_reads_the_whole_client_afresh(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """An entry another instance adds on the same files DURING the run is seen by the delete that follows it.

    The run's first listing knows nothing of it: a delete judged on that listing alone would take the
    files from under production's entry.
    """
    config = _config(roots)
    for info_hash in ("aaaa", "bbbb"):
        _oblige(store, info_hash, met=True)
    first, second = _item(roots, "aaaa"), _item(roots, "bbbb")
    client = FakeClient([first, second])
    added_meanwhile = _item(roots, "prod", category="", tags=[], content_path=second.content_path)
    delete = client.delete

    def delete_then_production_adds(hash: str, *, delete_files: bool = False) -> None:
        """Delete, then let production add its entry on the second torrent's files."""
        delete(hash, delete_files=delete_files)
        client.foreign = [added_meanwhile]

    client.delete = delete_then_production_adds  # type: ignore[method-assign]
    staging()

    decisions = run(store, client, config)

    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.PURGED, "bbbb": PurgeVerdict.KEPT_HELD_ELSEWHERE}
    assert client.deleted == [("aaaa", True)]
    # One listing per delete attempted, never one per torrent decided on and one more.
    assert client.calls.count("list_whole") == 2


def test_listing_failure_raises_before_any_delete(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """A client that cannot list raises; nothing is deleted, marked or announced."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa")], list_error=RuntimeError("unreachable"))
    staging()
    with pytest.raises(RuntimeError, match="unreachable"):
        run(store, client, config)
    assert client.deleted == []
    assert _released_at(store, oid) is None
    assert run.events == []


# -- refused before any client call ----------------------------------------------------------------


def test_refused_in_prod_before_any_client_call(
    roots: Roots,
    mounted: None,
    store: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In prod the purge refuses before it touches the client."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    client = FakeClient([_item(roots, "aaaa")])
    with pytest.raises(SandboxGuardError, match="prod"):
        run(store, client, config)
    assert client.calls == []
    assert run.events == []


def test_dev_purges_its_own_met_torrent(
    roots: Roots,
    mounted: None,
    store: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dev is a sandbox like the preprod: under its own marked roots, a met obligation is purged.

    The roots carry dev's marker alone: judged against the preprod's marker, the content would be refused.
    """
    config = _config(roots)
    for root in (roots.disk, roots.staging, roots.download):
        (root / _MARKER).unlink()
        (root / sandbox_guard.root_marker(Environment.DEV)).write_text("", encoding="utf-8")
    oid = _oblige(store, "aaaa", met=True)
    item = _item(roots, "aaaa")
    client = FakeClient([item])
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    decisions = run(store, client, config)
    assert decisions == [PurgeDecision("aaaa", item.name, PurgeVerdict.PURGED, oid)]
    assert client.deleted == [("aaaa", True)]


@pytest.mark.parametrize("scope", ["none", "blank_category", "no_tags", "blank_tag"])
def test_empty_scope_is_refused_before_any_client_call(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run, scope: str
) -> None:
    """No scope, a blank category or an empty tag set or tag refuses the purge before any listing."""
    built = {
        "none": None,
        "blank_category": TorrentScope.model_construct(category=" ", download_root=roots.download),
        "no_tags": TorrentScope.model_construct(category=_CATEGORY, download_root=roots.download, instance_tags=()),
        "blank_tag": TorrentScope.model_construct(
            category=_CATEGORY, download_root=roots.download, instance_tags=("",)
        ),
    }[scope]
    config = _config(roots, scope=built)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    with pytest.raises(SandboxGuardError, match="scope"):
        run(store, client, config)
    assert client.calls == []


# -- kept: a running cross-seed shares the files (K6 P5) -------------------------------------------


def test_the_origin_and_the_entry_of_an_active_pair_are_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Both have a met obligation; deleting either with its files would take the other's."""
    config = _config(roots)
    origin = _oblige(store, "aaaa", met=True)
    entry = _oblige(store, "bbbb", met=True)
    store.cross_seed_pairs.write_outcome("aaaa", "c411", state="active", at=_NOW - 20, entry_hash="bbbb")
    client = FakeClient([_item(roots, "aaaa"), _item(roots, "bbbb")])
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_CROSS_SEED, "bbbb": PurgeVerdict.KEPT_CROSS_SEED}
    assert client.deleted == []
    assert (_released_at(store, origin), _released_at(store, entry)) == (None, None)
    assert run.journal == []


@pytest.mark.parametrize("read", ["of_source", "by_entry"])
def test_unreadable_pairs_keep_the_torrent(
    roots: Roots,
    mounted: None,
    staging: Callable[[], None],
    store: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    read: str,
) -> None:
    """A pair table that cannot answer keeps a met torrent: it may share its files with a running cross-seed."""

    def _locked(info_hash: str) -> list[object]:
        raise sqlite3.OperationalError("database is locked")

    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    monkeypatch.setattr(store.cross_seed_pairs, read, _locked)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_UNKNOWN}
    assert client.deleted == []
    assert _released_at(store, oid) is None


def test_a_stopped_pair_keeps_nothing(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Once the pair is stopped, its origin is purged as any met torrent."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    store.cross_seed_pairs.write_outcome("aaaa", "c411", state="active", at=_NOW - 20, entry_hash="bbbb")
    assert store.cross_seed_pairs.stop("aaaa", "c411", "removed", _NOW - 5)
    client = FakeClient([_item(roots, "aaaa")])
    staging()
    assert _verdicts(run(store, client, config)) == {"aaaa": PurgeVerdict.PURGED}


def test_production_scope_is_refused_with_no_client_call(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Production's shape is the whole client: the purge never runs over it."""
    production = ProductionScope(sandbox_categories=("tm-preprod",))
    entry = TorrentClientEntry(production_scope=production)
    config = _config(roots).model_copy(
        update={"torrent": TorrentConfig(active="qbittorrent", clients={"qbittorrent": entry})}
    )
    client = FakeClient([_item(roots, "aaaa", tags=["tm-prod"])])
    _oblige(store, "aaaa", met=True)
    staging()

    with pytest.raises(SandboxGuardError, match="production"):
        run(store, client, config)
    assert client.deleted == []


# -- kept: a publication that has not ended (K7 P8) ------------------------------------------------


def test_the_files_of_an_unanswered_publication_are_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """It may be online: its origin, paused, and its entry both keep their files, met obligation or not."""
    config = _config(roots)
    origin = _oblige(store, "aaaa", met=True)
    entry = _oblige(store, "bbbb", met=True)
    publications = store.publications
    assert publications.prepare("aaaa", "c411", title="Release", sheet_digest="d", asked_by="a", at=_NOW - 60)
    assert publications.built("aaaa", "c411", "bbbb")
    assert publications.claim_sending("aaaa", "c411", at=_NOW - 50)
    assert publications.unanswered("aaaa", "c411")
    client = FakeClient([_item(roots, "aaaa"), _item(roots, "bbbb")])
    staging()
    decisions = run(store, client, config)
    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_CROSS_SEED, "bbbb": PurgeVerdict.KEPT_CROSS_SEED}
    assert client.deleted == []
    assert (_released_at(store, origin), _released_at(store, entry)) == (None, None)


# -- the released branch (correction round 1, auditor [d95a32] point 5) ---------------------------


@pytest.mark.parametrize(
    ("added_on", "verdict"),
    [(_NOW - 100, PurgeVerdict.KEPT_UNKNOWN), (_NOW - 300_000, PurgeVerdict.PURGED)],
    ids=["released_before_the_torrent_came_back", "released_in_this_life"],
)
def test_a_released_obligation_purges_only_the_life_it_was_released_in(
    roots: Roots,
    mounted: None,
    staging: Callable[[], None],
    store: ConcreteAcquireStore,
    run: Run,
    added_on: int,
    verdict: PurgeVerdict,
) -> None:
    """A row released before the torrent was (re-)added says nothing of this torrent: kept as unknown."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    store.seed.release(oid, _NOW - 200, "removedHere")
    item = _item(roots, "aaaa")
    item.added_on = datetime.fromtimestamp(added_on)
    client = FakeClient([item])
    staging()

    decisions = run(store, client, config)

    assert decisions[0].verdict is verdict
    assert client.deleted == ([("aaaa", True)] if verdict is PurgeVerdict.PURGED else [])


# -- kept: an entry of another instance holds the files (the whole client is read) ----------------


def test_files_an_entry_of_another_instance_holds_are_kept(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Production seeds the same files from its own entry: the preprod's met torrent stays, with them."""
    config = _config(roots)
    oid = _oblige(store, "aaaa", met=True)
    mine = _item(roots, "aaaa")
    client = FakeClient([mine])
    client.foreign = [_item(roots, "prod", category="", tags=[], content_path=mine.content_path)]
    staging()

    decisions = run(store, client, config)

    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_HELD_ELSEWHERE}
    assert client.deleted == [] and run.journal == []
    assert _released_at(store, oid) is None


def test_a_whole_listing_that_fails_keeps_the_files(
    roots: Roots, mounted: None, staging: Callable[[], None], store: ConcreteAcquireStore, run: Run
) -> None:
    """Whether another entry holds the files cannot be read: nothing is deleted on a doubt."""
    config = _config(roots)
    _oblige(store, "aaaa", met=True)
    client = FakeClient([_item(roots, "aaaa")])
    client.whole_error = ConnectionError("the client stopped answering")
    staging()

    decisions = run(store, client, config)

    assert _verdicts(decisions) == {"aaaa": PurgeVerdict.KEPT_CLIENT_ERROR}
    assert client.deleted == []
