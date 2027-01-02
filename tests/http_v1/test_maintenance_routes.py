"""Maintenance's reads: disks, index health, locks, schedulers and the journal of deletions (K8 P20)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.client_comparison import ComparisonHeld, mark_path
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.rights import Right
from personalscraper.app.services import AppServices
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.indexer.destructive_journal import OP_MOVE, record_destruction

_READS = (
    "/maintenance/disks",
    "/maintenance/index-health",
    "/maintenance/locks",
    "/maintenance/schedulers",
    "/maintenance/destructive-log",
)
#: The reads that cannot answer without ``library.db``; the disks and the locks do.
_INDEX_READS = ("/maintenance/index-health", "/maintenance/schedulers", "/maintenance/destructive-log")


@pytest.fixture
def index(test_config: Config) -> Path:
    """The environment's ``library.db``, migrated, and its data directory made.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The database's path.
    """
    assert test_config.indexer.db_path is not None
    path = Path(test_config.indexer.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(path)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def journal(test_config: Config) -> Path:
    """The environment's ``app.db``, migrated: where the destructive journal lives.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The database's path.
    """
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    return test_config.app_db_path


@pytest.fixture
def reader(v1_client: Callable[..., TestClient]) -> TestClient:
    """A signed-in account holding ``system.view`` alone.

    Args:
        v1_client: The client factory.

    Returns:
        The client.
    """
    return v1_client(rights=frozenset({Right.SYSTEM_VIEW}))


@pytest.mark.parametrize("path", _READS)
def test_each_read_asks_a_session_and_system_view(path: str, index: Path, v1_client: Callable[..., TestClient]) -> None:
    """401 without a session; 403 ``right.missing`` without ``system.view``."""
    anonymous = v1_client(role=None).get(path)
    stranger = v1_client(rights=frozenset({Right.LIBRARY_READ})).get(path)

    assert (anonymous.status_code, anonymous.json()["code"]) == (401, "auth.required")
    assert (stranger.status_code, stranger.json()["code"]) == (403, "right.missing")


@pytest.mark.parametrize("path", _INDEX_READS)
def test_an_unreadable_index_is_a_503(path: str, test_config: Config, reader: TestClient) -> None:
    """No ``library.db``: ``library.unavailable``, never an empty answer."""
    assert test_config.indexer.db_path is not None
    assert not Path(test_config.indexer.db_path).exists()

    response = reader.get(path)

    assert (response.status_code, response.json()["code"]) == (503, "library.unavailable")


def test_the_disks_are_figures_and_a_state(test_config: Config, index: Path, reader: TestClient) -> None:
    """Each configured disk then the staging, in bytes."""
    response = reader.get("/maintenance/disks")

    assert response.status_code == 200
    disks = response.json()
    assert [disk["id"] for disk in disks] == [disk.id for disk in test_config.disks] + ["staging"]
    for disk in disks:
        assert set(disk) == {"id", "state", "freeBytes", "totalBytes", "floorBytes"}
        assert disk["state"] in {"room", "nearly_full", "offline"}
    # Row 905: each row serves the floor the engine holds it to, the staging's and the library disks' own key.
    gib = 1024**3
    assert [disk["floorBytes"] for disk in disks] == [
        int(test_config.thresholds.min_free_space_disk_gb * gib) for _ in test_config.disks
    ] + [int(test_config.thresholds.min_free_space_staging_gb * gib)]


def test_the_index_health_is_figures(index: Path, reader: TestClient) -> None:
    """An empty index: every figure at zero, and no last scan."""
    response = reader.get("/maintenance/index-health")

    assert response.status_code == 200
    figures = {figure["id"]: figure for figure in response.json()}
    assert list(figures) == ["items", "repair_queue", "outbox", "nfo", "soft_deleted", "unidentified", "without_french"]
    assert figures["items"] == {
        "id": "items",
        "count": 0,
        "state": None,
        "parts": {"files": 0, "movies": 0, "shows": 0},
        "at": None,
        "mode": None,
        "titles": [],
    }
    assert figures["nfo"]["state"] == "none"


def test_a_free_lock_and_a_walk_not_ended_yet(index: Path, reader: TestClient) -> None:
    """No lock file, no pause: the walk answers ``pending`` first."""
    response = reader.get("/maintenance/locks")

    assert response.status_code == 200
    body = response.json()
    assert body["pipelineLock"] == {
        "held": False,
        "ageS": None,
        "stale": False,
        "pid": None,
        "holder": None,
        "command": None,
        "runUid": None,
    }
    assert body["sentinels"] == {
        "pause": False,
        "pauseAgeS": None,
        "watcherPaused": False,
        "watcherPausedAgeS": None,
    }
    assert body["sweep"] == {"status": "pending", "ageS": None, "orphans": []}
    assert body["deletionsHeld"] is None


def test_the_locks_say_why_every_deletion_is_refused(
    index: Path, reader: TestClient, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store no sweep has settled says what is missing, and nothing once one has."""
    monkeypatch.setattr(type(test_config.torrent), "client_off", lambda _self: False)
    with closing(build_acquire_store(test_config.acquire)) as store:
        store.mark_compared()
        mark_path(store.db_path).unlink()

        def told() -> object:
            return reader.get("/maintenance/locks").json()["deletionsHeld"]

        assert told() == {"cause": "waiting", "disk": None, "owed": None, "present": None}
        store.hold_comparison(ComparisonHeld("disk_away", disk="disk_2"))
        assert told() == {"cause": "disk_away", "disk": "disk_2", "owed": None, "present": None}
        store.mark_compared()
        assert told() is None


def test_one_walk_memory_for_the_process(index: Path, v1_client: Callable[..., TestClient]) -> None:
    """The second read finds what the first one's walk found: the reads are built once per process."""
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))
    client.get("/maintenance/locks")
    services: AppServices = client.app.state.services  # type: ignore[attr-defined]
    services.system.reads.join_sweep()

    second = client.get("/maintenance/locks").json()

    assert second["sweep"]["status"] == "ready"


def test_the_locks_answer_without_an_index(reader: TestClient) -> None:
    """The lock is a file: it needs no ``library.db``."""
    assert reader.get("/maintenance/locks").status_code == 200


def test_the_schedulers_are_the_jobs_and_their_cadences(index: Path, reader: TestClient) -> None:
    """The fourteen jobs production runs, the sandbox's purge not among them; with no engine, each is offline."""
    response = reader.get("/maintenance/schedulers")

    assert response.status_code == 200
    facts = response.json()
    assert len(facts) == 14
    assert set(facts[0]) == {
        "id",
        "enabled",
        "cron",
        "lastAt",
        "lastOutcome",
        "lastRunUid",
        "nextAt",
        "state",
        "command",
        "offBy",
    }
    assert {fact["state"] for fact in facts} == {"offline"}


def test_rwk_switched_off_reads_as_a_job_switched_off(
    index: Path, v1_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RWK arrives off: with the scheduler on, its pass is not fired, whatever its cadence says."""
    config_dir = tmp_path / "rwk-config"
    config_dir.mkdir()
    (config_dir / "config.json5").write_text('{overlays: ["schedules.json5"]}', encoding="utf-8")
    (config_dir / "schedules.json5").write_text("{schedules: {enabled: true}}", encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))

    facts = {fact["id"]: fact for fact in client.get("/maintenance/schedulers").json()}

    assert (facts["rwk"]["enabled"], facts["rwk"]["offBy"]) == (False, "job")
    assert facts["grab"]["enabled"] is True


def test_a_cadence_saved_after_the_boot_is_the_one_answered(
    index: Path, v1_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cadences are the configuration directory's files, not what the process loaded when it started."""
    config_dir = tmp_path / "saved-config"
    config_dir.mkdir()
    (config_dir / "config.json5").write_text('{overlays: ["schedules.json5"]}', encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))

    (config_dir / "schedules.json5").write_text(
        '{schedules: {jobs: {"follow-detect": {cron: "7 7 * * *"}}}}', encoding="utf-8"
    )
    response = client.get("/maintenance/schedulers")

    assert response.status_code == 200
    crons = {fact["id"]: fact["cron"] for fact in response.json()}
    assert crons["follow-detect"] == "7 7 * * *"


def test_the_journal_is_paged_newest_first(index: Path, journal: Path, reader: TestClient) -> None:
    """``limit`` and ``offset`` cut the page; ``total`` counts the whole journal; no French detail is served."""
    for name in ("first", "second", "third"):
        record_destruction(journal, op="delete", path=f"/media/{name}", actor="web:account-1", detail="Suppression")
    with sqlite3.connect(journal) as conn:
        conn.execute("UPDATE destructive_op SET ts = id")
    conn.close()

    response = reader.get("/maintenance/destructive-log", params={"limit": 1, "offset": 1})

    assert response.status_code == 200
    assert response.json() == {
        "total": 3,
        "rows": [
            {
                "at": 2.0,
                "op": "delete",
                "path": "/media/second",
                "title": None,
                "kind": None,
                "actor": "web",
                "runUid": None,
                "rewritten": None,
                "removed": "work",
                "partial": False,
                "unconfirmed": False,
                "renamedTo": None,
                "kept": None,
                "act": None,
            }
        ],
    }
    assert len(reader.get("/maintenance/destructive-log").json()["rows"]) == 3


def test_a_move_is_read_back_with_the_path_it_left(index: Path, journal: Path, reader: TestClient) -> None:
    """A rename is journalled as ``move``: its row is served like the others, the stored detail left out."""
    record_destruction(journal, op=OP_MOVE, path="/media/before", actor="maintenance", detail="before -> after")

    response = reader.get("/maintenance/destructive-log")

    assert response.status_code == 200
    (row,) = response.json()["rows"]
    assert (row["op"], row["path"], row["actor"]) == ("move", "/media/before", "maintenance")
    assert "detail" not in row


def test_a_page_size_that_is_no_number_is_refused(index: Path, reader: TestClient) -> None:
    """400 ``request.invalid``."""
    response = reader.get("/maintenance/destructive-log", params={"limit": "many"})

    assert (response.status_code, response.json()["code"]) == (400, "request.invalid")
