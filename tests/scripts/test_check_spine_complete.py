"""Tests du contrôle de complétude de la spine (« tout doit être daté, et différenciable »).

Ce garde-fou existe parce que le même bug a été remonté TROIS fois et déclaré corrigé
trois fois : chaque vérification portait sur les champs qui venaient d'être touchés,
jamais sur les quatre étapes ensemble. Il ne compte donc QUE ce qui est réparable — une
étape sans aucune source reste un constat, pas une anomalie — et c'est cette distinction
que les tests éprouvent, dans les deux sens.
"""

from __future__ import annotations

import importlib.util as _util
import json
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.sqlite import apply_migrations as apply_acquire_migrations

_REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = _util.spec_from_file_location("check_spine_complete", _REPO_ROOT / "scripts" / "check-spine-complete.py")
assert _spec is not None and _spec.loader is not None
_mod = _util.module_from_spec(_spec)
sys.modules["check_spine_complete"] = _mod
_spec.loader.exec_module(_mod)
collect_gaps = _mod.collect_gaps

NOW = int(time.time())
_REF = json.dumps({"tvdb_id": 555, "tmdb_id": None, "imdb_id": None})


def _dbs(tmp_path: Path) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    """Deux bases temporaires avec les VRAIES chaînes de migration (``acquire.db``, ``app.db`` des runs)."""
    acquire = sqlite3.connect(str(tmp_path / "acquire.db"))
    apply_acquire_migrations(acquire, _REPO_ROOT / "personalscraper" / "acquire" / "migrations")
    ensure_app_schema(tmp_path / "app.db")
    runs = sqlite3.connect(str(tmp_path / "app.db"))
    acquire.execute(
        "INSERT INTO followed_series (id, media_ref_json, title, active, kind, added_at) "
        "VALUES (1, ?, 'Silo', 1, 'show', ?)",
        (_REF, NOW),
    )
    acquire.commit()
    return acquire, runs


def _wanted(conn: sqlite3.Connection, wid: int, *, hash_: str, season: int | None, last_search: int | None) -> None:
    """Une ligne wanted grabée."""
    conn.execute(
        "INSERT INTO wanted (id, followed_id, media_ref_json, kind, season, episode, status, enqueued_at, "
        "grabbed_hash, last_search_at) VALUES (?,1,?,?,?,5,'done',?,?,?)",
        (wid, _REF, "episode" if season is not None else "movie", season, NOW, hash_, last_search),
    )
    conn.commit()


def _spine(conn: sqlite3.Connection, hash_: str, **cols: object) -> None:
    """Une ligne de spine, avec seulement les colonnes fournies."""
    keys = ["info_hash", *cols]
    values = [hash_, *cols.values()]
    placeholders = ",".join("?" * len(keys))
    conn.execute(f"INSERT INTO staging_provenance ({','.join(keys)}) VALUES ({placeholders})", values)  # noqa: S608
    conn.commit()


def _fields(gaps: list[object]) -> list[str]:
    """Les champs signalés."""
    return sorted(g.field for g in gaps)  # type: ignore[attr-defined]


def test_a_missing_grab_instant_with_a_search_behind_it_is_reported(tmp_path: Path) -> None:
    """« Récupéré · inconnue » alors que la recherche qui a grabbé est datée : réparable."""
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=1_785_800_000)
    _spine(acquire, "aabb11", season=3, episode=5, status="dispatched", dispatched_at=NOW)

    assert "grabbed_at" in _fields(collect_gaps(acquire, runs, {}))


def test_a_missing_grab_instant_with_no_source_at_all_is_not_an_anomaly(tmp_path: Path) -> None:
    """Sans aucune source, « inconnue » est un constat prouvé — le contrôle se tait.

    C'est ce qui empêche le garde-fou de réclamer l'impossible et donc d'être ignoré.
    """
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=None)
    _spine(acquire, "aabb11", season=3, episode=5, status="dispatched", dispatched_at=NOW)

    assert "grabbed_at" not in _fields(collect_gaps(acquire, runs, {}))


def test_a_journey_that_cannot_be_told_apart_is_reported(tmp_path: Path) -> None:
    """Une série sans saison/épisode alors que sa ligne wanted les porte : indiscernable."""
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=1_785_800_000)
    _spine(acquire, "aabb11", grabbed_at=1, status="dispatched", dispatched_at=NOW)

    assert "identity" in _fields(collect_gaps(acquire, runs, {}))


def test_a_movie_is_never_asked_for_an_episode(tmp_path: Path) -> None:
    """Le contre-cas : un film n'a pas d'épisode et n'en manque donc aucun."""
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="m0v1e0", season=None, last_search=1_785_800_000)
    _spine(acquire, "m0v1e0", grabbed_at=1, status="dispatched", dispatched_at=NOW)

    assert "identity" not in _fields(collect_gaps(acquire, runs, {}))


def test_a_missing_ingest_instant_present_in_the_tracker_is_reported(tmp_path: Path) -> None:
    """Le tracker date l'ingestion exactement : la laisser vide est réparable."""
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=1)
    _spine(acquire, "aabb11", grabbed_at=1, season=3, episode=5, status="dispatched", dispatched_at=NOW)
    tracker = {"AABB11": {"name": "Silo.S03E05-GRP", "date": "2026-08-05T03:42:47.238007"}}

    assert "ingested_at" in _fields(collect_gaps(acquire, runs, tracker))


def test_a_complete_and_distinguishable_journey_reports_nothing(tmp_path: Path) -> None:
    """L'état visé : rien à dire. Une règle qui ne se tait jamais ne prouve rien."""
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=1_785_800_000)
    _spine(
        acquire,
        "aabb11",
        grabbed_at=1_785_800_000,
        ingested_at=1_785_800_100,
        scraped_at=1_785_800_200,
        dispatched_at=1_785_800_300,
        season=3,
        episode=5,
        status="dispatched",
    )

    assert collect_gaps(acquire, runs, {}) == []


def test_instants_that_contradict_the_workflow_order_are_reported(tmp_path: Path) -> None:
    """§14.2 — un instant, mesuré ou ESTIMÉ, ne peut pas contredire la séquence.

    Depuis que les instants manquants sont interpolés, c'est le risque nouveau : une
    estimation mal bornée afficherait « ingéré » après « rangé ». Pire que le vide
    qu'elle remplace.
    """
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=1)
    _spine(
        acquire,
        "aabb11",
        grabbed_at=1_000,
        ingested_at=9_000,  # après le rangement
        scraped_at=1_200,
        dispatched_at=1_300,
        season=3,
        episode=5,
        status="dispatched",
    )

    assert "ordre" in _fields(collect_gaps(acquire, runs, {}))


def test_a_well_ordered_journey_passes_the_order_check(tmp_path: Path) -> None:
    """Le contre-cas : la séquence respectée ne dit rien."""
    acquire, runs = _dbs(tmp_path)
    _wanted(acquire, 1, hash_="aabb11", season=3, last_search=1)
    _spine(
        acquire,
        "aabb11",
        grabbed_at=1_000,
        ingested_at=1_100,
        scraped_at=1_200,
        dispatched_at=1_300,
        season=3,
        episode=5,
        status="dispatched",
    )

    assert "ordre" not in _fields(collect_gaps(acquire, runs, {}))


def _run_row(conn: sqlite3.Connection, steps: list[dict[str, object]]) -> None:
    """One row of the run history, with the given steps."""
    conn.execute(
        "INSERT INTO pipeline_run (run_uid, trigger, dry_run, started_at, ended_at, outcome, steps_json) "
        "VALUES ('r1', 'cli', 0, 1, 2, 'success', ?)",
        (json.dumps(steps),),
    )
    conn.commit()


def test_the_instants_of_a_run_are_read_from_its_history(tmp_path: Path) -> None:
    """The run journal is ``app.db``'s: an ingest step dates the release it copied."""
    acquire, runs = _dbs(tmp_path)
    _spine(acquire, "aabb11", season=3, episode=5, status="grabbed")
    _run_row(
        runs,
        [
            {"name": "ingest", "ended_at": 1_785_886_000.0, "reasons": ["Show.S03E05-GRP → copied"]},
            {"name": "scrape", "ended_at": 1_785_886_396.0, "reasons": []},
        ],
    )
    tracker = {"AABB11": {"name": "Show.S03E05-GRP"}}

    assert {"ingested_at", "scraped_at"} <= set(_fields(collect_gaps(acquire, runs, tracker)))


def test_the_instants_of_a_run_are_read_from_its_reason_codes(tmp_path: Path) -> None:
    """A run written since the reasons became codes names its release in a code's ``name``, no sentence."""
    acquire, runs = _dbs(tmp_path)
    _spine(acquire, "aabb11", season=3, episode=5, status="grabbed")
    _run_row(
        runs,
        [
            {
                "name": "ingest",
                "ended_at": 1_785_886_000.0,
                "reason_codes": [{"code": "step.ingest.copied", "params": {"name": "Show.S03E05-GRP"}}],
            },
            {"name": "scrape", "ended_at": 1_785_886_396.0, "reason_codes": []},
        ],
    )
    tracker = {"AABB11": {"name": "Show.S03E05-GRP"}}

    assert {"ingested_at", "scraped_at"} <= set(_fields(collect_gaps(acquire, runs, tracker)))


def test_an_unreadable_run_history_is_an_error_not_an_empty_one(tmp_path: Path) -> None:
    """With no run table the check fails: it never answers « no gap » in silence."""
    acquire, _runs = _dbs(tmp_path)
    bare = sqlite3.connect(str(tmp_path / "bare.db"))

    with pytest.raises(sqlite3.OperationalError):
        collect_gaps(acquire, bare, {})


def test_main_reads_the_run_history_from_app_db_and_needs_no_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The entry point opens ``app.db`` for the runs; ``library.db`` is neither read nor required."""
    acquire, runs = _dbs(tmp_path)
    _spine(acquire, "aabb11", season=3, episode=5, status="grabbed")
    _run_row(runs, [{"name": "ingest", "ended_at": 1_785_886_000.0, "reasons": ["Show.S03E05-GRP → copied"]}])
    acquire.close()
    runs.close()
    (tmp_path / "ingested_torrents.json").write_text(json.dumps({"AABB11": {"name": "Show.S03E05-GRP"}}))
    config = SimpleNamespace(
        acquire=SimpleNamespace(db_path=tmp_path / "acquire.db"),
        indexer=SimpleNamespace(db_path=tmp_path / "library.db"),  # never created
        paths=SimpleNamespace(data_dir=tmp_path),
        app_db_path=tmp_path / "app.db",
    )
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda: config)
    monkeypatch.setattr(sys, "argv", ["check-spine-complete"])

    assert _mod.main() >= 1
    assert "pipeline_run (ingest stage)" in capsys.readouterr().out
