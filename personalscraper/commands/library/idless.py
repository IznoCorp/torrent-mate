"""List the media holding no provider id, and repair what their NFO can.

Prints the index rows holding no TVDB, TMDB or IMDB id and the media folders a
full scan skips for the same reason. ``--apply`` writes into those rows the ids
their NFO holds; without it (the default) nothing is written. No row is deleted
and no file on disk is touched.

Examples:
    personalscraper library-idless
    personalscraper library-idless --apply
    personalscraper --format json library-idless --db /custom/path/library.db
"""

from __future__ import annotations

import sqlite3 as _sqlite3
from pathlib import Path

import typer

from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_helpers.output import emit
from personalscraper.core.sqlite import refuse_newer_schema
from personalscraper.i18n import t
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR


@app.command("library-idless", help=t("cli_library.idless.command_help"))
@handle_cli_errors
def library_idless(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_library.idless.apply_help")),
    config: Path | None = typer.Option(None, "--config", "-c", help=t("cli_library.idless.config_help")),
    db: Path | None = typer.Option(None, "--db", help=t("cli_library.idless.db_help")),
) -> None:
    """List the media holding no provider id; with ``--apply``, repair the rows from their NFO.

    The output carries codes: ``idless_rows``, ``repaired`` / ``would_repair``,
    ``skipped_folders`` and ``unmounted_disks``.
    """
    from personalscraper.conf.loader import load_config  # noqa: PLC0415
    from personalscraper.indexer.db import _apply_pragmas  # noqa: PLC0415
    from personalscraper.indexer.idless import idless_rows, repair_idless_rows, skipped_folders  # noqa: PLC0415

    cfg = ctx.obj.config if ctx.obj is not None else load_config(config)
    db_path = db or (Path(cfg.indexer.db_path) if cfg.indexer.db_path is not None else None)
    if db_path is None:
        typer.echo(t("cli_library.idless.db_path_not_configured"), err=True)
        raise typer.Exit(code=1)
    if not db_path.exists():
        typer.echo(t("cli_library.idless.db_not_found", path=str(db_path)), err=True)
        raise typer.Exit(code=1)

    # A dry run opens the database read only: it cannot write, even by mistake.
    target = str(db_path) if apply else f"file:{db_path}?mode=ro"
    conn = _sqlite3.connect(target, uri=not apply, isolation_level=None)
    try:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        _apply_pragmas(conn)
        rows = idless_rows(conn)
        repaired = repair_idless_rows(conn, rows) if apply else sum(1 for row in rows if row.ids)
        skipped, unmounted = skipped_folders(conn, cfg)
    finally:
        conn.close()

    emit(
        {
            "apply": apply,
            "idless_rows": [
                {
                    "item_id": row.item_id,
                    "kind": row.kind,
                    "title": row.title,
                    "folder": row.folder,
                    "ids": row.ids,
                    "reason": row.reason,
                }
                for row in rows
            ],
            "repaired" if apply else "would_repair": repaired,
            "skipped_folders": [{"folder": folder, "reason": reason} for folder, reason in skipped],
            "unmounted_disks": unmounted,
        }
    )
