"""Tests for the spine-driven targeted actions CLI (feature ``spine-actions``, F4).

- ``acquisition-requeue`` traces info_hash → its grabbed wanted row and sends it to pending.
- ``acquisition-rescrape`` re-scrapes a tracked staging item via the forced id from the
  spine's media_ref seed, keeps current_path live across the rename, and records the scrape
  stage. A manual item (no media_ref) and a dry-run are no-ops.
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.cli import app
from personalscraper.commands.spine import _is_film
from personalscraper.core.identity import MediaRef
from tests._follows import seeded
from tests.conftest import make_cli_runner

runner = make_cli_runner()

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"
_PATCH_MOVIE_FORCED = "personalscraper.scraper.orchestrator.Scraper.scrape_movie_forced"


def _cfg_with_acquire(test_config: Any, acquire_db: Path) -> Any:
    """Return *test_config* with its acquire sub-config pointed at *acquire_db*."""
    return test_config.model_copy(update={"acquire": test_config.acquire.model_copy(update={"db_path": acquire_db})})


def _mock_boundary(mock_client: Any) -> Any:
    """A per_step_boundary replacement yielding a mock app_context."""

    @contextmanager
    def _cm(config: Any, settings: Any) -> Any:
        ctx = MagicMock()
        ctx.provider_registry = MagicMock()
        ctx.provider_registry.get.return_value = mock_client
        yield ctx

    return _cm


def _forced_movie_ok(staging_path: Path, provider_id: int) -> Any:
    """Stub forced-movie scrape: land an NFO + return scraped (media_path unchanged)."""
    from personalscraper.scraper._shared import ScrapeResult

    (staging_path / "movie.nfo").write_text("<movie/>")
    result = ScrapeResult(media_path=staging_path, media_type="movie")
    result.action = "scraped"
    return result


# ── acquisition-requeue ─────────────────────────────────────────────────────────


def test_requeue_sends_grabbed_wanted_row_to_pending(test_config: Any, tmp_path: Path) -> None:
    """acquisition-requeue --hash traces the grab → its wanted row → pending (F4 ACC-F4-03)."""
    acquire_db = tmp_path / "acquire.db"
    cfg = _cfg_with_acquire(test_config, acquire_db)

    store = seeded(build_acquire_store(cfg.acquire))
    try:
        wid = store.wanted.add(
            WantedItem(media_ref=MediaRef(tmdb_id=27205), kind="movie", status="pending", enqueued_at=1, followed_id=1)
        )
        store.wanted.mark_grabbed(wid, "grabHASH")
        store.provenance.upsert_grab(
            "grabHASH", followed_id=None, media_ref=MediaRef(tmdb_id=27205), kind="movie", grabbed_at=1
        )
    finally:
        store.close()

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
    ):
        result = runner.invoke(app, ["acquisition-requeue", "--hash", "grabHASH"])

    assert result.exit_code == 0, result.output
    store = build_acquire_store(cfg.acquire)
    try:
        row = store.wanted.get(wid)
        assert row is not None
        assert row.status == "pending"  # requeued
        assert row.grabbed_hash is None  # hash cleared
        # The stuck release's hash is remembered so the next grab picks a DIFFERENT one.
        tried = [h.lower() for h in store.wanted.list_tried_hashes(wid)]
        assert "grabhash" in tried
    finally:
        store.close()


def test_rescrape_survives_a_raising_scrape(test_config: Any, tmp_path: Path) -> None:
    """A forced scrape that RAISES is counted failed, not propagated (batch stays alive)."""
    staging = tmp_path / "staging" / "001-MOVIES" / "Boom"
    staging.mkdir(parents=True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    acquire_db = tmp_path / "acquire.db"
    cfg = _cfg_with_acquire(test_config, acquire_db)

    store = build_acquire_store(cfg.acquire)
    try:
        store.provenance.upsert_grab("h", followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=1)
        store.provenance.set_ingest("h", ingest_path=str(staging), ingested_at=2)
    finally:
        store.close()

    def _boom(_staging: Path, _pid: int) -> Any:
        raise RuntimeError("circuit open")

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch("personalscraper.commands.spine.acquire_scrape_resolve_lock", return_value=Path("/fake/scrape.lock")),
        patch("personalscraper.commands.spine.release_scrape_resolve_lock"),
        patch("personalscraper.commands.spine.per_step_boundary", _mock_boundary(MagicMock())),
        patch(_PATCH_MOVIE_FORCED, side_effect=_boom),
    ):
        result = runner.invoke(app, ["acquisition-rescrape", "--hash", "h"])

    assert result.exit_code == 0, result.output  # a raising item does NOT crash the command
    store = build_acquire_store(cfg.acquire)
    try:
        assert store.provenance.by_hash("h").status == "ingested"  # type: ignore[union-attr]
    finally:
        store.close()


def _admit_a_pipeline_run(config: Any) -> None:
    """Store a pipeline-lane request admitted just now, its worker alive, in the environment's ``app.db``.

    The request alone is the writer.

    Args:
        config: The configuration (its data directory names the store).
    """
    from personalscraper.app.accounts.ids import AccountId  # noqa: PLC0415
    from personalscraper.app.store.store import AppStore  # noqa: PLC0415
    from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger  # noqa: PLC0415
    from personalscraper.conf.environment import StoreName, store_path  # noqa: PLC0415

    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    store = AppStore(store_path(config.paths.data_dir, StoreName.APP))
    try:
        run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time())
        store.runs.insert(run)
        run.admit(os.getpid(), time.time())
        assert store.runs.save(run)
    finally:
        store.close()


def test_rescrape_skips_an_item_while_a_run_is_admitted(test_config: Any, tmp_path: Path) -> None:
    """The writer is read from ``app.db``: a pipeline run admitted, the item is skipped."""
    staging = tmp_path / "staging" / "001-MOVIES" / "Busy"
    staging.mkdir(parents=True)
    cfg = _cfg_with_acquire(test_config, tmp_path / "acquire.db")
    store = build_acquire_store(cfg.acquire)
    try:
        store.provenance.upsert_grab("h", followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=1)
        store.provenance.set_ingest("h", ingest_path=str(staging), ingested_at=2)
    finally:
        store.close()
    _admit_a_pipeline_run(cfg)

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch("personalscraper.commands.spine.per_step_boundary", _mock_boundary(MagicMock())),
        patch(_PATCH_MOVIE_FORCED) as forced,
    ):
        result = runner.invoke(app, ["acquisition-rescrape", "--hash", "h"])

    assert result.exit_code == 0, result.output
    forced.assert_not_called()


def test_requeue_dry_run_does_not_touch_wanted(test_config: Any, tmp_path: Path) -> None:
    """--dry-run previews without transitioning the wanted row."""
    acquire_db = tmp_path / "acquire.db"
    cfg = _cfg_with_acquire(test_config, acquire_db)
    store = seeded(build_acquire_store(cfg.acquire))
    try:
        wid = store.wanted.add(
            WantedItem(media_ref=MediaRef(tmdb_id=1), kind="movie", status="pending", enqueued_at=1, followed_id=1)
        )
        store.wanted.mark_grabbed(wid, "h")
        store.provenance.upsert_grab("h", followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=1)
    finally:
        store.close()

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
    ):
        result = runner.invoke(app, ["acquisition-requeue", "--hash", "h", "--dry-run"])

    assert result.exit_code == 0, result.output
    store = build_acquire_store(cfg.acquire)
    try:
        assert store.wanted.get(wid).status == "grabbed"  # type: ignore[union-attr]
    finally:
        store.close()


# ── acquisition-rescrape ────────────────────────────────────────────────────────


def test_rescrape_by_hash_records_scrape_stage(test_config: Any, tmp_path: Path) -> None:
    """acquisition-rescrape --hash re-scrapes via the media_ref seed + records the stage (ACC-F4-02)."""
    staging = tmp_path / "staging" / "001-MOVIES" / "Inception"
    staging.mkdir(parents=True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    acquire_db = tmp_path / "acquire.db"
    cfg = _cfg_with_acquire(test_config, acquire_db)

    store = build_acquire_store(cfg.acquire)
    try:
        store.provenance.upsert_grab(
            "h", followed_id=None, media_ref=MediaRef(tmdb_id=27205), kind="movie", grabbed_at=1
        )
        store.provenance.set_ingest("h", ingest_path=str(staging), ingested_at=2)
    finally:
        store.close()

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch("personalscraper.commands.spine.acquire_scrape_resolve_lock", return_value=Path("/fake/scrape.lock")),
        patch("personalscraper.commands.spine.release_scrape_resolve_lock"),
        patch("personalscraper.commands.spine.per_step_boundary", _mock_boundary(MagicMock())),
        patch(_PATCH_MOVIE_FORCED, side_effect=_forced_movie_ok),
    ):
        result = runner.invoke(app, ["acquisition-rescrape", "--hash", "h"])

    assert result.exit_code == 0, result.output
    store = build_acquire_store(cfg.acquire)
    try:
        row = store.provenance.by_path(str(staging))
        assert row is not None
        assert row.status == "scraped"  # scrape stage recorded
        assert row.scraped_at is not None
    finally:
        store.close()


def test_rescrape_skips_manual_item_without_media_ref(test_config: Any, tmp_path: Path) -> None:
    """A tracked row with NO media_ref (manual seed) is skipped — never scraped."""
    staging = tmp_path / "staging" / "001-MOVIES" / "Manual"
    staging.mkdir(parents=True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    acquire_db = tmp_path / "acquire.db"
    cfg = _cfg_with_acquire(test_config, acquire_db)

    store = build_acquire_store(cfg.acquire)
    try:
        store.provenance.upsert_grab("h", followed_id=None, media_ref=None, kind="movie", grabbed_at=1)
        store.provenance.set_ingest("h", ingest_path=str(staging), ingested_at=2)
    finally:
        store.close()

    forced = MagicMock()
    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch("personalscraper.commands.spine.acquire_scrape_resolve_lock", return_value=Path("/fake/scrape.lock")),
        patch("personalscraper.commands.spine.per_step_boundary", _mock_boundary(MagicMock())),
        patch(_PATCH_MOVIE_FORCED, forced),
    ):
        result = runner.invoke(app, ["acquisition-rescrape", "--hash", "h"])

    assert result.exit_code == 0, result.output
    forced.assert_not_called()  # no media_ref → skipped before any scrape
    store = build_acquire_store(cfg.acquire)
    try:
        assert store.provenance.by_hash("h").status == "ingested"  # type: ignore[union-attr]
    finally:
        store.close()


@pytest.mark.parametrize("corrected", [False, True])
def test_rescrape_takes_the_medium_the_folder_holds(test_config: Any, tmp_path: Path, corrected: bool) -> None:
    """What a person said the folder is goes before what its torrent was grabbed for, or the correction is undone."""
    staging = tmp_path / "staging" / "001-MOVIES" / "Drift"
    staging.mkdir(parents=True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    cfg = _cfg_with_acquire(test_config, tmp_path / "acquire.db")
    store = build_acquire_store(cfg.acquire)
    store.provenance.upsert_grab("h", followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=1)
    store.provenance.set_ingest("h", ingest_path=str(staging), ingested_at=2)
    if corrected:
        store.provenance.set_scraped_ref(str(staging), MediaRef(tmdb_id=2))
    store.close()

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
        patch("personalscraper.commands.spine.acquire_scrape_resolve_lock", return_value=Path("/fake/scrape.lock")),
        patch("personalscraper.commands.spine.release_scrape_resolve_lock"),
        patch("personalscraper.commands.spine.per_step_boundary", _mock_boundary(MagicMock())),
        patch(_PATCH_MOVIE_FORCED, side_effect=_forced_movie_ok) as forced,
    ):
        result = runner.invoke(app, ["acquisition-rescrape", "--hash", "h"])

    assert result.exit_code == 0, result.output
    assert [call.args[1] for call in forced.call_args_list] == [2 if corrected else 1]


@pytest.mark.parametrize(("corrected", "sheet", "film"), [(False, "tvshow.nfo", True), (True, "tvshow.nfo", False)])
def test_a_corrected_folder_is_of_the_kind_its_sheet_says(
    tmp_path: Path, corrected: bool, sheet: str, film: bool
) -> None:
    """Grabbed as a film and said to be a show, it is scraped again as a show."""
    (tmp_path / sheet).write_text("<tvshow/>")
    row = MagicMock(kind="movie", scraped_ref=MediaRef(tmdb_id=2) if corrected else None)

    assert _is_film(row, tmp_path) is film
