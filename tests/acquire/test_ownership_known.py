"""An index answers « owned / not owned » only after a completed full scan (row 703, correction round 1).

Every test goes through the production checker (``build_ownership_checker``) and a real detect pass,
over a ``library.db`` the test builds with the indexer's own migrations and its own ``scan_run`` write
path. A missing file, a fresh schema, a scan still running, a failed scan and a quick scan all leave the
index « unknown »: the engine opens nothing for that medium and says why.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import FollowedSeries, SeriesCatalog
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.composition import build_ownership_checker
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import OwnershipChecker, OwnershipUnknown
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import log_repo
from personalscraper.indexer.schema import ScanRunRow

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"
_NOW = int(time.time())
_FILM = MediaRef(tmdb_id=1184918)
_OWNED_FILM = MediaRef(tmdb_id=555)

#: What a full scan that ran to its end writes in ``stats_json`` (``_finalize_ok_scan_run``).
_CLEAN_STATS = json.dumps({"files_visited": 12, "dirs_visited": 3, "disks_skipped": 0})
#: What a full scan that found one disk unmounted writes: the count of disks skipped, not their labels.
_SKIPPED_STATS = json.dumps({"files_visited": 12, "dirs_visited": 3, "disks_skipped": 1})
#: What a scan that exhausted its time budget writes: also ``ok``, but partial, with no ``disks_skipped``.
_BUDGET_STATS = json.dumps({"files_visited": 12, "dirs_visited": 3})


def _scan(mode: str, status: str, stats: str | None = None, *, disk_filter: str | None = None) -> ScanRunRow:
    """One ``scan_run`` row as the scanner writes it: inserted ``running``, then closed with its status."""
    finished = None if status == "running" else _NOW
    return ScanRunRow(
        id=0,
        generation=1,
        mode=mode,  # type: ignore[arg-type]
        disk_filter=disk_filter,
        started_at=_NOW - 100,
        finished_at=finished,
        last_path=None,
        status=status,  # type: ignore[arg-type]
        stats_json=stats if status != "running" else None,
    )


def make_index(path: Path, *scans: ScanRunRow, owned_film_tmdb: int | None = None) -> Path:
    """Build a ``library.db`` at *path* holding the given scans and, optionally, one filed film.

    Args:
        path: Where to create it.
        scans: The ``scan_run`` rows to write, in order, through the indexer's own repo.
        owned_film_tmdb: TMDB id of one film with a live file, or ``None`` for an index holding nothing.

    Returns:
        *path*.
    """
    conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, MIGRATIONS_DIR)
    for scan in scans:
        run_id = log_repo.insert_scan_run(conn, scan)
        if scan.status != "running":
            log_repo.update_scan_run_status(
                conn, run_id, scan.status, finished_at=scan.finished_at, stats_json=scan.stats_json
            )
    if owned_film_tmdb is not None:
        conn.execute("INSERT INTO disk(uuid,label,mount_path,is_mounted) VALUES ('u1','D1','/Volumes/D1',1)")
        conn.execute("INSERT INTO path(disk_id,rel_path) VALUES (1,'001-MOVIES/Owned')")
        ids = json.dumps({"tmdb": {"series_id": str(owned_film_tmdb), "episode_id": None}})
        conn.execute(
            "INSERT INTO media_item(kind,title,title_sort,year,category_id,external_ids_json,"
            "date_created,date_modified) VALUES ('movie','Owned Movie','Owned Movie',2020,'movies',?,?,?)",
            (ids, _NOW, _NOW),
        )
        conn.execute("INSERT INTO media_release(item_id) VALUES (1)")
        conn.execute(
            "INSERT INTO media_file(release_id,path_id,filename,size_bytes,mtime_ns,oshash,scan_generation,"
            "last_verified_at) VALUES (1,1,'owned.mkv',1000000,?,?,1,?)",
            (_NOW * 10**9, "abcd1234abcd1234", _NOW),
        )
    conn.close()
    return path


def engine_checker(library: Path) -> OwnershipChecker:
    """The engine's checker, built the way the composition root builds it, over *library*."""
    return build_ownership_checker(SimpleNamespace(indexer=SimpleNamespace(db_path=library)))  # type: ignore[arg-type]


@pytest.fixture
def store(tmp_path: Path):  # noqa: ANN201
    """A real acquire store on a temp ``acquire.db``, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _detect_film(store: ConcreteAcquireStore, ownership: OwnershipChecker, ref: MediaRef = _FILM):  # noqa: ANN202
    """Follow one film and run one real detect pass over it."""
    store.follow.add(FollowedSeries(media_ref=ref, title="Film", added_at=1, kind="movie"))
    service = DetectService(
        store=store,
        ownership=ownership,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
    )
    catalogs: list[SeriesCatalog] = []
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=catalogs):
        return service.run(series=None, dry_run=False, today=date(2026, 6, 1), now=1_000)


def _assert_left_alone(store: ConcreteAcquireStore, result, reason: str) -> None:  # noqa: ANN001
    """Nothing was enqueued, the film was reported unknown with *reason*."""
    assert store.wanted.list_pending() == []
    assert result.summary.enqueued == 0
    assert result.summary.ownership_unknown == 1
    assert result.summary.ownership_unknown_reason == reason
    assert [a.outcome for a in result.actions] == [DetectOutcome.OWNERSHIP_UNKNOWN]


def test_no_library_db_enqueues_nothing_and_creates_no_file(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """(1) No index file, one follow: nothing enqueued, ``index_missing``, and sqlite never makes the file."""
    library = tmp_path / "library.db"

    result = _detect_film(store, engine_checker(library))

    _assert_left_alone(store, result, "index_missing")
    assert not library.exists()


def test_a_fresh_valid_schema_enqueues_nothing(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """(2) A valid, empty schema (a new install, or the replacement of a quarantined file) is unknown."""
    library = make_index(tmp_path / "library.db")

    result = _detect_film(store, engine_checker(library))

    _assert_left_alone(store, result, "never_scanned")


@pytest.mark.parametrize(
    ("scans", "reason"),
    [
        pytest.param([_scan("full", "running")], "scan_running", id="a-full-scan-is-running"),
        pytest.param([_scan("full", "failed")], "never_scanned", id="the-full-scan-failed"),
        pytest.param([_scan("full", "aborted")], "never_scanned", id="the-full-scan-was-aborted"),
        pytest.param(
            [_scan("quick", "ok", _CLEAN_STATS), _scan("repair", "ok", _CLEAN_STATS)],
            "never_scanned",
            id="only-quick-and-outbox-drain-rows",
        ),
        pytest.param([_scan("full", "ok", _BUDGET_STATS)], "never_scanned", id="the-full-scan-ran-out-of-budget"),
        pytest.param(
            [_scan("full", "ok", _CLEAN_STATS, disk_filter="D1")], "never_scanned", id="the-full-scan-covered-one-disk"
        ),
        pytest.param([_scan("full", "ok", _SKIPPED_STATS)], "disks_skipped", id="the-only-full-scan-skipped-a-disk"),
    ],
)
def test_a_half_filled_index_enqueues_nothing_until_a_full_scan_completes(
    tmp_path: Path, store: ConcreteAcquireStore, scans: list[ScanRunRow], reason: str
) -> None:
    """(3) Rows of the film's neighbours are there, a completed full scan of every disk is not."""
    library = make_index(tmp_path / "library.db", *scans, owned_film_tmdb=999)

    result = _detect_film(store, engine_checker(library))

    _assert_left_alone(store, result, reason)


def test_an_index_with_a_completed_full_scan_says_not_owned_for_an_absent_film(
    tmp_path: Path, store: ConcreteAcquireStore
) -> None:
    """(4) Known index, the film absent: « not owned », enqueued as it always was."""
    library = make_index(tmp_path / "library.db", _scan("full", "ok", _CLEAN_STATS))

    result = _detect_film(store, engine_checker(library))

    assert result.summary.ownership_unknown == 0
    assert result.summary.enqueued == 1
    assert len(store.wanted.list_pending()) == 1


def test_an_existing_index_of_todays_shape_reads_as_known(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """(5) Prod must not go blind at deploy: completed full scans as the scanner writes them, a film filed."""
    library = make_index(
        tmp_path / "library.db",
        _scan("full", "ok", _CLEAN_STATS),
        _scan("quick", "ok", _CLEAN_STATS),
        _scan("full", "ok", _CLEAN_STATS),
        owned_film_tmdb=_OWNED_FILM.tmdb_id,
    )
    checker = engine_checker(library)

    assert checker.owns(_OWNED_FILM, kind="movie") is True
    assert checker.owns(_FILM, kind="movie") is False
    result = _detect_film(store, checker, _OWNED_FILM)
    assert result.summary.ownership_unknown == 0
    assert result.summary.enqueued == 0


def test_a_rescan_in_progress_does_not_blind_an_index_that_has_a_completed_full_scan(tmp_path: Path) -> None:
    """A routine full scan rewriting a known index leaves it known: the old completed row stays truthful."""
    library = make_index(
        tmp_path / "library.db",
        _scan("full", "ok", _CLEAN_STATS),
        _scan("full", "running"),
        owned_film_tmdb=_OWNED_FILM.tmdb_id,
    )

    assert engine_checker(library).owns(_OWNED_FILM, kind="movie") is True


def test_a_scan_that_skipped_a_disk_says_how_many_in_its_detail(tmp_path: Path) -> None:
    """The scanner stores a count of skipped disks, so the detail says how many, never which."""
    checker = engine_checker(make_index(tmp_path / "library.db", _scan("full", "ok", _SKIPPED_STATS)))

    with pytest.raises(OwnershipUnknown) as raised:
        checker.owns(_FILM, kind="movie")

    assert (raised.value.reason, raised.value.detail) == ("disks_skipped", "1 disk(s) skipped by the best full scan")


def test_one_clean_full_scan_is_enough_even_after_a_later_scan_skipped_a_disk(tmp_path: Path) -> None:
    """« At least one » completed scan since the index was created: a disk unmounted later does not undo it."""
    library = make_index(
        tmp_path / "library.db",
        _scan("full", "ok", _CLEAN_STATS),
        _scan("full", "ok", _SKIPPED_STATS),
        owned_film_tmdb=_OWNED_FILM.tmdb_id,
    )

    assert engine_checker(library).owns(_OWNED_FILM, kind="movie") is True


def test_an_unconfigured_index_is_unknown_too() -> None:
    """No index path at all: the engine's checker answers unknown (``no_index_configured``), not « not owned »."""
    checker = build_ownership_checker(SimpleNamespace(indexer=SimpleNamespace(db_path=None)))  # type: ignore[arg-type]

    with pytest.raises(OwnershipUnknown) as raised:
        checker.owns(_FILM, kind="movie")

    assert raised.value.reason == "no_index_configured"


def test_the_unknown_answer_carries_its_reason_for_a_lookup_of_pairs(tmp_path: Path) -> None:
    """``owned_pairs`` gives the same third answer, with the same reason, as ``owns``."""
    checker = engine_checker(make_index(tmp_path / "library.db"))

    with pytest.raises(OwnershipUnknown) as raised:
        checker.owned_pairs(_FILM)

    assert raised.value.reason == "never_scanned"
