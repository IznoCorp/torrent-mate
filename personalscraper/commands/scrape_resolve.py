"""Scrape-resolve CLI — targeted metadata fetch by provider ID for the scrape-arbiter.

Resolves a pending ``scrape_decision`` row by fetching metadata directly from the
chosen provider (TMDB or TVDB) by its known ID, generating NFO + downloading artwork
into the staging folder, then marking the decision ``resolved``.  Acquires a
**per-staging-item** scrape lock (``<data_dir>/locks/scrape/<sha1(path)>.lock``) for
its lifetime so distinct items resolve in parallel, while staying mutually exclusive
with a writer of the staging (a pipeline-lane request, a hand command holding the lease) — both
human-runnable and safe as a subprocess.

Registered as ``personalscraper scrape-resolve`` on the shared Typer app.
"""

from __future__ import annotations

import sqlite3 as _sqlite3
import time
import unicodedata
from pathlib import Path

import typer

from personalscraper import cli_helpers
from personalscraper.app.supervisor import hold
from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors, per_step_boundary
from personalscraper.cli_state import state
from personalscraper.core.destruction_port import require_destruction
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.i18n import t
from personalscraper.lock import (
    acquire_scrape_resolve_lock,
    release_scrape_resolve_lock,
    scrape_locks_dir_for,
)
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns

log = get_logger(__name__)

_VALID_PROVIDERS = frozenset({"tmdb", "tvdb"})
_VALID_VIA = frozenset({"pick", "search_override"})

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _lookup_decision(db_path: Path, staging_path: Path) -> tuple[int, str, str] | None:
    """Look up a ``scrape_decision`` row by *staging_path* (NFC, F35).

    Tries the AS-GIVEN path first (matching the writer's as-scanned storage),
    then the ``.resolve()``d form for a human who passed an equivalent path.

    Args:
        db_path: Path to the ``app`` store (``Config.app_db_path``), which holds ``scrape_decision``.
        staging_path: The staging directory argument.

    Returns:
        ``(id, media_kind, status)`` for the matched row, or ``None``.
    """
    candidates = [
        unicodedata.normalize("NFC", str(staging_path)),
        unicodedata.normalize("NFC", str(staging_path.resolve())),
    ]
    seen: set[str] = set()
    conn = _sqlite3.connect(str(db_path), isolation_level=None)
    try:
        apply_pragmas(conn)
        for key in candidates:
            if key in seen:
                continue
            seen.add(key)
            row = conn.execute(
                "SELECT id, media_kind, status FROM scrape_decision WHERE staging_path = ?",
                (key,),
            ).fetchone()
            if row is not None:
                return (int(row[0]), str(row[1]), str(row[2]))
    finally:
        conn.close()
    return None


# ---------------------------------------------------------------------------
# CLI command
# ---------------------------------------------------------------------------


@app.command(help=t("cli_acquisition.scrape_resolve.help"))
@handle_cli_errors
def scrape_resolve(
    ctx: typer.Context,
    staging_path: Path = typer.Argument(
        ...,
        exists=True,
        file_okay=False,
        dir_okay=True,
        readable=True,
        help=t("cli_acquisition.scrape_resolve.staging_help"),
    ),
    provider: str = typer.Option(
        ...,
        "--provider",
        help=t("cli_acquisition.scrape_resolve.provider_help"),
    ),
    provider_id: int = typer.Option(
        ...,
        "--id",
        help=t("cli_acquisition.scrape_resolve.id_help"),
    ),
    via: str = typer.Option(
        "pick",
        "--via",
        help=t("cli_acquisition.scrape_resolve.via_help"),
    ),
) -> None:
    """Resolve a pending scrape decision by fetching metadata by provider ID.

    Fetches movie or TV-show metadata directly from TMDB (movies) or
    TMDB/TVDB (TV shows) by a known provider ID, writes NFO + artwork into
    the staging folder, and marks the matching ``scrape_decision`` row as
    ``resolved``.

    Acquires the SCOPED per-staging-item scrape lock
    (:func:`~personalscraper.lock.acquire_scrape_resolve_lock`) for its lifetime —
    it takes no hold on the whole staging.  Distinct staging items resolve in PARALLEL
    (distinct per-item locks), the SAME item blocks (idempotent guard), and any writer
    (a pipeline-lane request, a hand command holding the lease) makes the resolve back off —
    the item lock is fail-closed against the writer.  Safe as both a direct
    human invocation and a subprocess.

    Exit codes:
        0 — success (NFO written, artwork downloaded, decision resolved).
        1 — scrape error (API failure, NFO write failure).
        2 — misconfiguration (missing DB, unknown provider, no matching
            pending decision row, invalid provider for media kind).
        3 — busy (same item already resolving, or a writer holds the
            supervisor's lease). Distinct from 1 so the web decisions runner
            can QUEUE (retry the spawn) on such races without ever retrying
            a real scrape failure (operator directive 2026-07-15: a resolve
            must never surface a 409 while a writer runs).
    """
    config = ctx.obj.config
    console = state["console"]
    settings = cli_helpers.get_settings()

    # ── 1. Validate provider + via ───────────────────────────────────────
    if provider not in _VALID_PROVIDERS:
        msg = t(
            "cli_acquisition.scrape_resolve.invalid_provider",
            provider=provider,
            valid=", ".join(sorted(_VALID_PROVIDERS)),
        )
        console.print("[red]" + msg + "[/red]")
        raise typer.Exit(2)
    if via not in _VALID_VIA:
        msg = t("cli_acquisition.scrape_resolve.invalid_via", via=via, valid=", ".join(sorted(_VALID_VIA)))
        console.print("[red]" + msg + "[/red]")
        raise typer.Exit(2)

    # ── 2. Validate DB path ──────────────────────────────────────────────
    db_path = config.app_db_path
    if not db_path.exists():
        msg = t("cli_acquisition.scrape_resolve.no_db", db_path=db_path)
        console.print("[red]" + msg + "[/red]")
        raise typer.Exit(2)

    # ── 3. Look up decision row by NFC-normalized staging path ───────────
    # The writer stores the AS-SCANNED path (never .resolve()d); the web runner
    # passes that stored path straight back.  Match it first, then fall back to
    # the resolved form for a human who typed an equivalent/relative path — the
    # two canonicalizations must not diverge silently (F35).
    row = _lookup_decision(db_path, staging_path)
    if row is None:
        msg = t("cli_acquisition.scrape_resolve.no_decision", staging_path=str(staging_path))
        console.print("[red]" + msg + "[/red]")
        raise typer.Exit(2)

    decision_id: int = row[0]
    media_kind: str = row[1]
    status: str = row[2]

    if status != "pending":
        msg = t("cli_acquisition.scrape_resolve.not_pending", decision_id=decision_id, status=status)
        console.print("[red]" + msg + "[/red]")
        raise typer.Exit(2)

    # ── 4. Validate provider ↔ media_kind ────────────────────────────────
    if media_kind == "movie" and provider != "tmdb":
        msg = t("cli_acquisition.scrape_resolve.movie_provider", provider=provider)
        console.print("[red]" + msg + "[/red]")
        raise typer.Exit(2)

    # ── 5. Acquire the per-staging-item scrape lock (exit 1 if held) ──────
    # Scoped, scrape-only locking (webui-ux phase 4): register a per-item lock
    # under <data_dir>/locks/scrape/ so two resolves on DISTINCT staging paths
    # run in PARALLEL, while a resolve stays mutually exclusive with any global
    # pipeline holder.  acquire_scrape_resolve_lock is claim-first-then-verify
    # (register the item lock, THEN ask for the writer) — fail-closed against a
    # concurrent full run / maintenance.  It returns None either when the SAME
    # item is already resolving or when a global holder is active.
    scrape_locks_dir = scrape_locks_dir_for(config.paths.data_dir)
    with hold.reading(config) as read_writer:
        item_lock = acquire_scrape_resolve_lock(staging_path, lambda: hold.excludes(read_writer()), scrape_locks_dir)
    if item_lock is None:
        msg = t("cli_acquisition.scrape_resolve.lock_busy")
        console.print("[yellow]" + msg + "[/yellow]")
        raise typer.Exit(3)

    try:
        # Re-check status inside the critical section (F45): the step-3 read
        # was outside the lock, so a concurrent invocation could have resolved
        # this row while we waited. Bail before doing any provider/NFO work.
        recheck = _lookup_decision(db_path, staging_path)
        if recheck is None or recheck[2] != "pending":
            now_status = recheck[2] if recheck else "gone"
            msg = t("cli_acquisition.scrape_resolve.no_longer_pending", decision_id=decision_id, now_status=now_status)
            console.print("[red]" + msg + "[/red]")
            raise typer.Exit(2)

        msg = t(
            "cli_acquisition.scrape_resolve.resolving",
            name=staging_path.name,
            provider=provider,
            provider_id=provider_id,
        )
        console.print("[bold]" + msg + "[/bold]")

        patterns = NamingPatterns()

        with per_step_boundary(config, settings) as app_context:
            # Delegate to the SAME scrape services as the automatic pipeline via
            # a forced provider match (the operator has already asserted the
            # identity). This produces a COMPLETE canonical result — folder +
            # video rename for movies, episode rename + per-episode NFOs for TV,
            # plus the NFO and artwork — instead of the previous NFO-only write
            # that left the folder/video/episodes unrenamed and the pipeline's
            # ``verify`` step blocking dispatch (product-intent §méthode; the
            # resolve-but-never-dispatch loop the operator reported).
            from personalscraper.dispatch import record_folder_medium  # noqa: PLC0415
            from personalscraper.scraper.orchestrator import Scraper  # noqa: PLC0415
            from personalscraper.scraper.run import _open_provenance_store  # noqa: PLC0415

            # F2 (decisions-spine): hold a live provenance store so we can keep the spine
            # in sync with the resolve — move ``current_path`` across the forced rename and
            # mirror the 'resolved' verdict (see the writes after the resolve-mark below).
            # The forced scrape does NOT auto-track the rename (that is why the move is
            # explicit), so the store is NOT wired into the Scraper here. Advisory /
            # fail-soft — never blocks the authoritative resolve.
            prov_resolve = _open_provenance_store(config)
            try:
                scraper = Scraper(
                    settings=settings,
                    patterns=patterns,
                    dry_run=False,
                    config=config,
                    event_bus=app_context.event_bus,
                    registry=app_context.provider_registry,
                    journal=require_destruction(app_context.destruction),
                )
                if media_kind == "movie":
                    scrape_result = scraper.scrape_movie_forced(staging_path, provider_id)
                else:
                    scrape_result = scraper.scrape_tvshow_forced(staging_path, provider, provider_id)

                # THE MEDIUM CHOSEN IS THE FOLDER'S AS SOON AS ITS SHEET SAYS SO, whatever fails after: read again from
                # what the torrent was grabbed for, the next run would take the choice back.
                if prov_resolve is not None and (scrape_result.nfo_written or not scrape_result.error):
                    if str(scrape_result.media_path) != str(staging_path):
                        prov_resolve.provenance.move_path(str(staging_path), str(scrape_result.media_path))
                    record_folder_medium(
                        prov_resolve.provenance, media_kind, scrape_result.media_path, provider, provider_id
                    )

                if scrape_result.error or scrape_result.action == "error":
                    detail = scrape_result.error or scrape_result.action
                    msg = t("cli_acquisition.scrape_resolve.scrape_failed", name=staging_path.name, detail=detail)
                    console.print("[red]" + msg + "[/red]")
                    raise typer.Exit(1)

                # ── 5b. Verify an NFO actually landed before marking resolved ──
                # 'resolved' must imply a scraped folder (an NFO on disk). The forced
                # write may have RENAMED the folder to its canonical ``Title (Year)``
                # form, so check the RESULT's ``media_path`` (the post-rename path),
                # not the original ``staging_path`` — otherwise a renamed-but-scraped
                # item looks unscraped. A scrape that left no NFO — a write no-op, or
                # an NFO removed mid-flight — must NOT report success, else the
                # library shows a 'resolved' item as unscraped and the operator
                # cannot tell it needs re-doing (webui-overhaul #3).
                from personalscraper.nfo_utils import glob_nfo_candidates  # noqa: PLC0415

                final_path = scrape_result.media_path
                if not glob_nfo_candidates(final_path):
                    msg = t("cli_acquisition.scrape_resolve.no_nfo", name=final_path.name, decision_id=decision_id)
                    console.print("[red]" + msg + "[/red]")
                    raise typer.Exit(1)

                # ── 6. Mark decision resolved ─────────────────────────────────
                # Fail-loud (F05): the NFO/artwork are already on disk, but if the
                # status write does not land the decision must NOT report success —
                # otherwise the item stays pending and gets re-resolved (duplicate
                # scrape). resolve() returns False when the row is no longer pending
                # and raises DecisionWriteError on a DB error.
                from personalscraper.scraper.decision_writer import (  # noqa: PLC0415
                    DecisionWriteError,
                    DecisionWriter,
                )

                writer = DecisionWriter(db_path)
                try:
                    marked = writer.resolve(decision_id, provider, provider_id, via=via)
                except DecisionWriteError as exc:
                    msg = t("cli_acquisition.scrape_resolve.mark_failed", decision_id=decision_id, error=str(exc))
                    console.print("[red]" + msg + "[/red]")
                    raise typer.Exit(1) from exc
                if not marked:
                    msg = t("cli_acquisition.scrape_resolve.mark_lost", decision_id=decision_id)
                    console.print("[red]" + msg + "[/red]")
                    raise typer.Exit(1)

                # F2: keep the spine live across the forced rename, then mirror 'resolved'.
                # The forced scrape (``scrape_{movie,tvshow}_forced``) may RENAME the folder
                # to its canonical name, but — unlike the automatic pipeline — it does NOT
                # call ``provenance.move_path`` (only ``process_movies``/``process_tvshows``
                # do, via ``_track_scrape_rename``). So we move ``current_path`` explicitly
                # here BEFORE the resolution write, otherwise the path-keyed update would
                # miss the (still pre-rename) row and the spine would stay 'awaiting'
                # forever (adversarial review — the resolve-rename gap). Both writes are
                # advisory / fail-soft and normalization-robust (NFC/NFD).
                if prov_resolve is not None:
                    if str(final_path) != str(staging_path):
                        prov_resolve.provenance.move_path(str(staging_path), str(final_path))
                    prov_resolve.provenance.set_resolution(
                        str(final_path),
                        state="resolved",
                        resolved_at=int(time.time()),
                        decision_id=decision_id,
                    )
            finally:
                if prov_resolve is not None:
                    prov_resolve.close()

        msg = t(
            "cli_acquisition.scrape_resolve.resolved",
            decision_id=decision_id,
            provider=provider,
            provider_id=provider_id,
        )
        console.print("[green]" + msg + "[/green]")

    finally:
        release_scrape_resolve_lock(item_lock)
