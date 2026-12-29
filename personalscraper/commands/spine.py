"""Spine-driven targeted maintenance actions (feature ``spine-actions``, F4).

Two operator actions keyed on the provenance spine (``staging_provenance``):

- ``acquisition-rescrape`` — re-scrape a precise grab / resume a stuck-at-scrape item.
  Reuses the FORCED scrape (``scrape_{movie,tvshow}_forced``) seeded from the row's
  ``media_ref`` (the grab seed), keeping ``current_path`` live across the canonical rename
  (the F2 scrape-resolve template). Holds only the per-staging-item scrape lock, so distinct
  items re-scrape in parallel while staying mutually exclusive with a full pipeline run.
- ``acquisition-requeue`` — requeue by journey state: trace ``info_hash`` → its ``wanted``
  row and send it back to ``pending`` (the next grab re-acquires). Lock-free.

Both are advisory / fail-soft PER ITEM: a per-item failure is counted and skipped, never
aborting the batch, and a manual/direct item (no spine row) is a no-op (ACC-06).
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from personalscraper import cli_helpers
from personalscraper.acquire._provenance_store import STUCK_IDLE_SECONDS
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.supervisor import hold
from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors, per_step_boundary
from personalscraper.cli_state import state
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.core.destruction_port import require_destruction
from personalscraper.i18n import t
from personalscraper.lock import (
    acquire_scrape_resolve_lock,
    release_scrape_resolve_lock,
    scrape_locks_dir_for,
)
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns

if TYPE_CHECKING:
    from personalscraper.acquire._provenance_store import ProvenanceRow
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

log = get_logger(__name__)


def _is_film(row: ProvenanceRow, folder: Path) -> bool:
    """Whether a folder holds a film.

    Args:
        row: Its provenance.
        folder: The folder.

    Returns:
        What its torrent was grabbed as; what its sheet says once a person said which medium it is.
    """
    return row.kind == "movie" if row.scraped_ref is None else not (folder / "tvshow.nfo").is_file()


def _forced_id_for(row: ProvenanceRow, *, film: bool) -> tuple[str, int] | None:
    """Resolve ``(provider, provider_id)`` for the forced re-scrape: the medium the folder holds, a correction included.

    Movies force TMDB; episodes/TV force TVDB, falling back to TMDB. ``None`` when the row
    carries no usable identity (a manual/direct item — direct it to the decision path).
    """
    ref = row.folder_ref
    if ref is None:
        return None
    if film:
        return ("tmdb", ref.tmdb_id) if ref.tmdb_id is not None else None
    if ref.tvdb_id is not None:
        return ("tvdb", ref.tvdb_id)
    if ref.tmdb_id is not None:
        return ("tmdb", ref.tmdb_id)
    return None


def _rescrape_row(row: ProvenanceRow, config: Config, settings: Settings, run_uid: str) -> str:
    """Re-scrape ONE tracked staging item. Returns ``rescraped`` / ``skipped`` / ``failed``.

    Skipped: no live folder, no grab seed (manual item), or the per-item scrape lock is busy
    (a full run / same-item resolve is active). Failed: the forced scrape errored or left no
    NFO. On success the spine is kept live (``move_path`` across the rename + ``set_scrape_run``).
    """
    if row.current_path is None:
        return "skipped"
    path = Path(row.current_path)
    if not path.exists():
        return "skipped"
    film = _is_film(row, path)
    forced = _forced_id_for(row, film=film)
    if forced is None:
        return "skipped"
    provider, provider_id = forced

    with hold.reading(config) as read_writer:
        item_lock = acquire_scrape_resolve_lock(
            path, lambda: hold.excludes(read_writer()), scrape_locks_dir_for(config.paths.data_dir)
        )
    if item_lock is None:
        return "skipped"  # a full run / same-item resolve holds the lock
    try:
        from personalscraper.nfo_utils import glob_nfo_candidates  # noqa: PLC0415
        from personalscraper.scraper.orchestrator import Scraper  # noqa: PLC0415
        from personalscraper.scraper.run import _open_provenance_store  # noqa: PLC0415

        prov = _open_provenance_store(config)
        try:
            # A per-item scrape can RAISE (CircuitOpenError, an OSError on the canonical
            # rename / artwork write), not just return action='error' — mirror the automatic
            # loops (orchestrator process_movies/process_tvshows) which catch it so ONE bad
            # item never aborts a --stuck batch (DESIGN §6 "never aborts the batch").
            try:
                with per_step_boundary(config, settings) as app_context:
                    scraper = Scraper(
                        settings=settings,
                        patterns=NamingPatterns(),
                        dry_run=False,
                        config=config,
                        event_bus=app_context.event_bus,
                        registry=app_context.provider_registry,
                        journal=require_destruction(app_context.destruction),
                        run_uid=run_uid,
                    )
                    if film:
                        result = scraper.scrape_movie_forced(path, provider_id)
                    else:
                        result = scraper.scrape_tvshow_forced(path, provider, provider_id)

                if result.error or result.action == "error":
                    return "failed"
                final = result.media_path
                if not glob_nfo_candidates(final):
                    return "failed"
                # Keep the spine live — the forced scrape does NOT auto-track the rename (only
                # process_movies/process_tvshows do), so move current_path explicitly, then
                # record the scrape stage + run (advisory / fail-soft).
                if prov is not None:
                    if str(final) != str(path):
                        prov.provenance.move_path(str(path), str(final))
                    prov.provenance.set_scrape_run(str(final), run_uid=run_uid, scraped_at=int(time.time()))
            except Exception as exc:  # noqa: BLE001 — a per-item scrape failure never aborts the batch
                log.warning("acquisition_rescrape_item_failed", path=str(path), error=str(exc))
                return "failed"
        finally:
            if prov is not None:
                prov.close()
    finally:
        release_scrape_resolve_lock(item_lock)
    return "rescraped"


def _resolve_targets(
    store: ConcreteAcquireStore, info_hash: str | None, path: str | None, stuck: bool, older_than: int
) -> list[ProvenanceRow]:
    """Resolve the set of provenance rows to act on from the CLI selectors (fail-soft reads)."""
    provenance = store.provenance
    if stuck:
        threshold = int(time.time()) - older_than
        return provenance.list_stuck(older_than=threshold, exists_fn=os.path.exists)
    if info_hash:
        row = provenance.by_hash(info_hash)
        return [row] if row is not None else []
    if path:
        row = provenance.by_path(path)
        return [row] if row is not None else []
    return []


@app.command(name="acquisition-rescrape", help=t("cli_acquisition.spine.rescrape.help"))
@handle_cli_errors
def acquisition_rescrape(
    ctx: typer.Context,
    info_hash: str | None = typer.Option(None, "--hash", help=t("cli_acquisition.spine.rescrape.hash_help")),
    path: str | None = typer.Option(None, "--path", help=t("cli_acquisition.spine.rescrape.path_help")),
    stuck: bool = typer.Option(False, "--stuck", help=t("cli_acquisition.spine.rescrape.stuck_help")),
    older_than: int = typer.Option(
        STUCK_IDLE_SECONDS, "--older-than", help=t("cli_acquisition.spine.rescrape.older_than_help")
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help=t("cli_acquisition.spine.rescrape.dry_run_help")),
) -> None:
    """Re-scrape a precise grab / resume stuck items, seeded from the provenance registry."""
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    console = state["console"]

    store = build_acquire_store(config.acquire)
    try:
        targets = _resolve_targets(store, info_hash, path, stuck, older_than)
    finally:
        store.close()

    if not targets:
        console.print("[yellow]" + t("cli_acquisition.spine.rescrape.no_target") + "[/yellow]")
        return
    if dry_run:
        would = t("cli_acquisition.spine.rescrape.dry_run_would", items=len(targets))
        console.print("[bold]\\[" + t("cli_acquisition.spine.dry_run_tag") + "] " + str(would) + "[/bold]")
        for target in targets:
            console.print("  - " + str(target.current_path))
        return

    counts = {"rescraped": 0, "skipped": 0, "failed": 0}
    with cli_run_row(config, "acquisition-rescrape") as run_rec:
        try:
            for row in targets:
                outcome = _rescrape_row(row, config, settings, run_rec.run_uid)
                counts[outcome] += 1
        finally:
            # Record even a partial batch (an unexpected raise still persists what landed).
            run_rec.record_counts(counts)
    console.print("[green]" + t("cli_acquisition.spine.rescrape.done_label") + "[/green] " + str(counts))


@app.command(name="acquisition-requeue", help=t("cli_acquisition.spine.requeue.help"))
@handle_cli_errors
def acquisition_requeue(
    ctx: typer.Context,
    info_hash: str = typer.Option(..., "--hash", help=t("cli_acquisition.spine.requeue.hash_help")),
    dry_run: bool = typer.Option(False, "--dry-run", help=t("cli_acquisition.spine.requeue.dry_run_help")),
) -> None:
    """Requeue by journey state: send the item's ``wanted`` row back to ``pending``."""
    config = ctx.obj.config
    console = state["console"]

    store = build_acquire_store(config.acquire)
    try:
        row = store.provenance.by_hash(info_hash)
        if row is None:
            console.print(
                "[yellow]" + t("cli_acquisition.spine.requeue_no_provenance", info_hash=info_hash) + "[/yellow]"
            )
            return
        # Trace info_hash → the OPEN grabbed wanted row(s) carrying that hash.
        targets = [w for w in store.wanted.list_grabbed() if (w.grabbed_hash or "").lower() == info_hash.lower()]
        if not targets:
            console.print("[yellow]" + t("cli_acquisition.spine.requeue.no_wanted", info_hash=info_hash) + "[/yellow]")
            return
        if dry_run:
            dry_run_would = t("cli_acquisition.spine.requeue.dry_run_would", rows=len(targets))
            console.print("[bold]\\[" + t("cli_acquisition.spine.dry_run_tag") + "] " + str(dry_run_would) + "[/bold]")
            return
        # requeue_for_reswitch (→ pending) ALSO remembers this hash as tried, so the next
        # search+grab picks a DIFFERENT release rather than re-grabbing the same stuck one
        # (requeue_missing would clear the hash and let it be re-picked — wrong for a
        # deliberate "this release is bad, get another" requeue).
        now = int(time.time())
        with cli_run_row(config, "acquisition-requeue") as run_rec:
            requeued = sum(
                1 for w in targets if w.id is not None and store.wanted.requeue_for_reswitch(w.id, info_hash, now)
            )
            run_rec.record_counts({"requeued": requeued})
        console.print("[green]" + t("cli_acquisition.spine.requeue.done", rows=requeued) + "[/green]")
    finally:
        store.close()
