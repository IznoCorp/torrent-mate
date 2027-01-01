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
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.composition import build_ownership_checker
from personalscraper.commands.acquisition_surroundings import reason_words
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import OwnershipChecker, OwnershipUnknown
from personalscraper.indexer.breaker import DiskCircuitBreaker
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.merkle import DiskUnmountedError
from personalscraper.indexer.repos import disk_repo, log_repo
from personalscraper.indexer.scanner import ScanMode
from personalscraper.indexer.scanner import scan as real_scan
from personalscraper.indexer.schema import DiskRow, ScanRunRow
from tests.indexer.scanner.test_disks_unfinished import _config, _disk

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"
_NOW = int(time.time())
_FILM = MediaRef(tmdb_id=1184918)
_OWNED_FILM = MediaRef(tmdb_id=555)

#: What a full scan wrote in ``stats_json`` before ``disks_unfinished`` existed, as every deployed index holds it.
_CLEAN_STATS = json.dumps({"files_visited": 12, "dirs_visited": 3, "disks_skipped": 0})
#: What a scan that exhausted its time budget writes: also ``ok``, but partial, with neither key of the clean path.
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
    return build_ownership_checker(
        SimpleNamespace(indexer=SimpleNamespace(db_path=library), paths=SimpleNamespace(data_dir=library.parent))
    )  # type: ignore[arg-type]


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


def _real_full_scan(library: Path, cfg: Config, *, unmounted: tuple[str, ...] = ()) -> None:
    """Run the real ``scan()`` in full mode over the listed tmp disks, the *unmounted* ones failing their guard.

    The index file is created on the first call and its ``disk`` rows kept for the next, as a library's are.
    """
    conn = sqlite3.connect(str(library), isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, MIGRATIONS_DIR)
    try:
        for listed in cfg.disks:
            if disk_repo.get_by_label(conn, listed.id) is None:
                _disk(conn, cfg, listed.id)
        # Every row of the table is walked, as the command does: a disk the config dropped keeps its row.
        labels = [r[0] for r in conn.execute("SELECT label FROM disk ORDER BY id")]
        disks = [d for d in (disk_repo.get_by_label(conn, label) for label in labels) if d is not None]
        guard = lambda disk: _unmounted_guard(unmounted, disk)  # noqa: E731
        with patch("personalscraper.indexer.scanner.guard_disk_mounted", side_effect=guard):
            result = real_scan(
                disks,
                mode=ScanMode.full,
                generation=1,
                conn=conn,
                config=cfg,
                event_bus=EventBus(),
                disk_breaker=DiskCircuitBreaker(event_bus=EventBus()),
                max_workers=1,
            )
        assert result.status == "ok"
    finally:
        conn.close()


def _unmounted_guard(unmounted: tuple[str, ...], disk: DiskRow) -> None:
    """Raise the scanner's not-mounted error for the disks named in *unmounted*."""
    if disk.label in unmounted:
        raise DiskUnmountedError(disk.uuid)


def test_a_real_full_scan_that_missed_an_unmounted_disk_leaves_the_index_unknown(tmp_path: Path) -> None:
    """Finding 7: the scan is ``ok``, its Merkle counter is 0, and the index must still not read as known."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    library = tmp_path / "library.db"

    _real_full_scan(library, cfg, unmounted=("disk_b",))

    with pytest.raises(OwnershipUnknown) as raised:
        engine_checker(library).owns(_FILM, kind="movie")
    assert (raised.value.reason, raised.value.detail) == ("disks_unfinished", "disk_b")


def test_a_second_real_full_scan_with_every_disk_mounted_makes_it_known(tmp_path: Path) -> None:
    """The remedy: mount the disk, run a full scan again, and the engine answers."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    library = tmp_path / "library.db"
    _real_full_scan(library, cfg, unmounted=("disk_b",))
    _real_full_scan(library, cfg)

    assert engine_checker(library).owns(_FILM, kind="movie") is False


def test_a_later_real_scan_that_missed_a_disk_does_not_undo_a_complete_one(tmp_path: Path) -> None:
    """« At least one » completed scan since the index was created: a disk unmounted later does not undo it."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    library = tmp_path / "library.db"
    _real_full_scan(library, cfg)
    _real_full_scan(library, cfg, unmounted=("disk_a",))

    assert engine_checker(library).owns(_FILM, kind="movie") is False


def test_the_reason_names_the_disks_of_the_most_recent_completed_full_scan(tmp_path: Path) -> None:
    """Two scans that each missed a disk: the pass says the disk the latest one missed, not the older one."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    library = tmp_path / "library.db"
    _real_full_scan(library, cfg, unmounted=("disk_a",))
    time.sleep(1.1)  # finished_at has a one-second grain
    _real_full_scan(library, cfg, unmounted=("disk_b",))

    with pytest.raises(OwnershipUnknown) as raised:
        engine_checker(library).owns(_FILM, kind="movie")
    assert raised.value.detail == "disk_b"


def test_a_disk_removed_from_the_config_stops_blinding_the_engine(tmp_path: Path) -> None:
    """The operator's remedy for a disk gone for good: list only the disks that exist, scan, and the engine answers."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    library = tmp_path / "library.db"
    _real_full_scan(library, cfg, unmounted=("disk_b",))
    _real_full_scan(library, _config(tmp_path / "again", "disk_a"), unmounted=("disk_b",))  # disk_b: stale row

    assert engine_checker(library).owns(_FILM, kind="movie") is False


def test_the_pass_says_the_disk_and_the_remedy(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """The detect pass carries the label with its reason, and the words name it with how to mend it."""
    cfg = _config(tmp_path, "disk_a", "disk_b")
    library = tmp_path / "library.db"
    _real_full_scan(library, cfg, unmounted=("disk_b",))

    result = _detect_film(store, engine_checker(library))

    _assert_left_alone(store, result, "disks_unfinished: disk_b")
    words = reason_words(result.summary.ownership_unknown_reason)
    assert "disk_b" in words
    assert "full scan" in words
    assert "remove it from the config" in words


def test_a_partial_catalogue_is_withheld_and_an_unknown_ownership_opens_nothing(
    tmp_path: Path, store: ConcreteAcquireStore
) -> None:
    """Both rules of one detect pass: a show whose poll lost a season is withheld, the rest meets an unreadable index.

    Row 712 withholds the partial show (its own outcome and reason). Row 703 leaves every other medium
    untouched while the library cannot answer. Neither rule may eat the other: the partial show is still
    reported ``SKIPPED_PARTIAL`` and counted, the complete show and the film are ``OWNERSHIP_UNKNOWN``, and
    nothing is enqueued.
    """
    whole, partial = MediaRef(tvdb_id=100), MediaRef(tvdb_id=200)
    store.follow.add(FollowedSeries(media_ref=whole, title="Whole show", added_at=1))
    store.follow.add(FollowedSeries(media_ref=partial, title="Partial show", added_at=1))
    store.follow.add(FollowedSeries(media_ref=_FILM, title="Film", added_at=1, kind="movie"))
    aired = date(2026, 5, 1)
    catalogs = [
        SeriesCatalog(
            followed_id=None,
            media_ref=whole,
            series_status=None,
            episodes=[AiredEpisode(media_ref=whole, season=1, episode=1, air_date=aired)],
        ),
        SeriesCatalog(
            followed_id=None,
            media_ref=partial,
            series_status=None,
            episodes=[AiredEpisode(media_ref=partial, season=1, episode=1, air_date=aired)],
            unread_seasons=(2,),
        ),
    ]
    service = DetectService(
        store=store,
        ownership=engine_checker(make_index(tmp_path / "library.db")),  # a fresh schema: never scanned
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
    )

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=catalogs):
        result = service.run(series=None, dry_run=False, today=date(2026, 6, 1), now=1_000)

    assert store.wanted.list_pending() == []
    assert result.summary.enqueued == 0
    assert result.summary.skipped_partial == 1
    assert result.summary.ownership_unknown >= 2
    assert result.summary.ownership_unknown_reason == "never_scanned"
    by_title = {(a.title, a.outcome) for a in result.actions}
    assert ("Partial show", DetectOutcome.SKIPPED_PARTIAL) in by_title
    assert ("Whole show", DetectOutcome.OWNERSHIP_UNKNOWN) in by_title
    assert ("Film", DetectOutcome.OWNERSHIP_UNKNOWN) in by_title
    assert not any(a.title == "Partial show" and a.outcome is DetectOutcome.OWNERSHIP_UNKNOWN for a in result.actions)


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


def test_a_long_lived_checker_reads_the_file_a_quarantine_put_in_its_place(tmp_path: Path) -> None:
    """Row 728: after a quarantine the checker answered from the renamed file until the process restarted.

    The supervisor keeps one strict checker for its whole life. Its index is renamed away and a fresh one
    stands under the path: the connection it holds still reads the renamed file, and the completed scan it
    saw there says nothing of the new one. It must say « unknown » again, never « owned » nor « not owned ».
    """
    library = make_index(tmp_path / "library.db", _scan("full", "ok", _CLEAN_STATS), owned_film_tmdb=555)
    checker = engine_checker(library)
    assert checker.owns(_OWNED_FILM, kind="movie") is True

    library.rename(tmp_path / "library.db.corrupt-1")
    make_index(tmp_path / "library.db")

    with pytest.raises(OwnershipUnknown) as unknown:
        checker.owns(_OWNED_FILM, kind="movie")
    assert unknown.value.reason == "never_scanned"


def test_a_context_that_can_grab_and_was_given_no_checker_answers_unknown() -> None:
    """Row 728: the factory's fallback answered « not owned » to a context able to download on that answer."""
    from personalscraper.acquire._factory import _default_ownership  # noqa: PLC0415 — the fallback under test
    from personalscraper.core.ownership import NullOwnershipChecker  # noqa: PLC0415 — the lenient answer

    with pytest.raises(OwnershipUnknown):
        _default_ownership(can_grab=True).owns(_FILM, kind="movie")
    assert isinstance(_default_ownership(can_grab=False), NullOwnershipChecker)
