"""Maintenance action registry — typed models for the 37 ``library-*`` CLI commands.

Each :class:`MaintenanceAction` entry models a single Typer-registered
``library-*`` command with its risk classification, dry-run capability,
long-running flag, and curated targeting options for the S3 web UI.

Category mapping (from module to registry category):

* ``query.py`` (status/search/show) → ``"query"``
* ``scan.py`` (index/init-canonical/scan/backfill-ids) → ``"scan"``
* ``maintenance.py`` (verify/repair) → ``"repair"``
* ``maintenance.py`` (clean/validate) → ``"clean"``
* ``analyze.py`` (analyze/recommend/rescrape/report) → ``"analyze"``
* ``audit.py`` (reconcile/ghost-audit/relink) → ``"fix"`` (reconcile and relink
  are mutating repairs; ghost-audit is ro diagnostics mapped to ``"query"``)
* ``doctor.py`` → ``"query"`` (read-only health diagnostics)
* ``gc.py`` → ``"fix"`` (mutating cleanup of ``index_outbox``)
* ``fix_canonical_provider.py`` → ``"fix"``
* ``fix_nfo.py`` → ``"fix"``
* ``fix_nfo_language.py`` → ``"fix"`` (rewrites the titles and summaries an old fault wrote in another
  language than the library's; reversible with ``--undo``)
* ``fix_orphan_files.py`` → ``"fix"``
* ``fix_season_counts.py`` → ``"fix"``
* ``dedup_titles.py`` → ``"fix"``
* ``duplicates_by_id.py`` → ``"query"`` (read-only report of provider ids held by
  two rows or two media folders)
* ``idless.py`` → ``"fix"`` (lists the media holding no provider id and writes
  into the rows the ids their NFO holds)
* ``remove_phantom_rows.py`` → ``"fix"`` (removes the 0-file index rows beside a
  row of the same provider id that holds files)
* ``keep_best_copy.py`` → ``"fix"`` (deletes the lower-ranked copies of a medium one
  row holds in several folders)
* ``name_subtitles.py`` → ``"fix"`` (renames the filed subtitles Plex attaches to nothing or
  whose language it cannot tell; no video is touched)
* ``merge_duplicate_items.py`` → ``"fix"``
* ``retire_ghost_items.py`` → ``"fix"``
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel


class ActionOption(BaseModel):
    """A single targeting option for a maintenance action.

    Models one CLI flag or positional argument. The ``type`` field drives
    the form control rendered in the web UI (text input, number input,
    checkbox, or dropdown). Enum values are the valid choices for a
    ``select`` / dropdown control.

    Attributes:
        name: CLI-facing name (flag name without leading dashes, or
            positional arg name). Used as the JSON key in ``options_json``.
        type: Form-control type — ``"str"`` for text, ``"int"`` for number,
            ``"bool"`` for checkbox, ``"enum"`` for dropdown.
        enum_values: Valid choices when ``type="enum"``. ``None`` otherwise.
        default: Default value matching the CLI default. ``None`` when the
            CLI has no default (optional flags) or when the value is a
            required positional.
        required: ``True`` for mandatory positional arguments (e.g.
            ``library-search``'s ``query``). ``False`` for optional flags.
    """

    name: str
    type: Literal["str", "int", "bool", "enum"]
    enum_values: list[str] | None = None
    default: str | int | bool | None = None
    required: bool = False


class MaintenanceAction(BaseModel):
    """A single maintenance action backed by a ``library-*`` CLI command.

    Each entry in :data:`REGISTRY` maps 1:1 to a Typer-registered
    ``library-*`` command. The web UI reads the registry to render the
    action panels and the ``POST /api/maintenance/run`` endpoint uses it
    to validate incoming requests and build the subprocess invocation.

    Attributes:
        id: Kebab-case CLI command name (e.g. ``"library-index"``).
        category: UI grouping — ``"query"`` (read-only info), ``"scan"``
            (indexer scans), ``"repair"`` (repair-queue based fixes),
            ``"clean"`` (filesystem cleanup), ``"analyze"`` (insights),
            ``"fix"`` (targeted DB/filesystem repairs).
        risk: Write-impact classification — ``"ro"`` (read-only, safe to
            run anytime), ``"write"`` (mutates DB or filesystem but is
            reversible / non-destructive), ``"destructive"`` (deletes files,
            drops rows, or truncates data — needs confirmation UI).
        long_running: ``True`` when the command walks disks, makes network
            calls, or processes the full library. The web UI uses this to
            route execution through the S2 subprocess + lock path and show
            a progress indicator.
        dry_run: ``"supported"`` when the CLI exposes ``--dry-run`` or an
            ``--apply`` flag whose absence means dry-run. ``"unsupported"``
            otherwise. The web UI sends ``dry_run`` separately; this field
            tells it whether to show the toggle.
        options: Curated list of high-value targeting flags/arguments.
            Plumbing flags (``--config``, ``--db``, ``--wait-for-lock``,
            ``--confirm-bulk-change``, ``--list-checks``, ``--export``,
            ``--backfill-streams``, ``--rebuild``, ``--replaced``, ``--no-enqueue``,
            ``--interactive``, ``--read-only``, ``--enqueue-repairs``,
            ``--clean-fk-orphans``, ``--purge-unrecoverable``,
            ``--purge-release-orphans``, ``--from-index``, ``--fix``) are
            excluded — the web layer handles them separately or they are
            irrelevant outside a terminal.
    """

    id: str
    category: Literal["query", "scan", "repair", "clean", "analyze", "fix"]
    risk: Literal["ro", "write", "destructive"]
    long_running: bool
    dry_run: Literal["unsupported", "supported"]
    options: list[ActionOption]


def canonical_options_json(options: dict[str, object]) -> str:
    """Serialize validated options to canonical JSON (sorted keys, no spaces).

    The canonical form is what ``POST /api/maintenance/run`` stores in the
    ``options_json`` column of ``pipeline_run`` and what the 428
    precondition compares by string equality.

    Args:
        options: A dictionary of validated key-value pairs representing
            CLI flags/arguments for a maintenance action.

    Returns:
        A canonical JSON string with keys sorted alphabetically and no
        whitespace between tokens, suitable for deterministic string
        comparison.
    """
    return json.dumps(options, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Registry — 37 library-* commands registered on the Typer app.
# Ground truth: @app.command decorators in personalscraper/commands/library/*.py
# (NOT __all__, which is stale at 23 entries).
# ---------------------------------------------------------------------------

REGISTRY: list[MaintenanceAction] = [
    # ── query.py (3 commands) ─────────────────────────────────────────────
    MaintenanceAction(
        id="library-status",
        category="query",
        risk="ro",
        long_running=False,
        dry_run="unsupported",
        options=[],
    ),
    MaintenanceAction(
        id="library-search",
        category="query",
        risk="ro",
        long_running=False,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="query",
                type="str",
                required=True,
            ),
            ActionOption(
                name="limit",
                type="int",
                default=50,
            ),
        ],
    ),
    MaintenanceAction(
        id="library-show",
        category="query",
        risk="ro",
        long_running=False,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="item_id",
                type="int",
                required=True,
            ),
        ],
    ),
    # ── scan.py (4 commands) ──────────────────────────────────────────────
    MaintenanceAction(
        id="library-index",
        category="scan",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="mode",
                type="enum",
                enum_values=["full", "quick", "incremental", "enrich"],
                default="full",
            ),
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="budget",
                type="int",
            ),
            ActionOption(
                name="no-budget",
                type="bool",
                default=False,
            ),
        ],
    ),
    MaintenanceAction(
        id="library-init-canonical",
        category="scan",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    MaintenanceAction(
        id="library-scan",
        category="scan",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="disk",
                type="str",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-backfill-ids",
        category="scan",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="show",
                type="str",
            ),
            ActionOption(
                name="ids-only",
                type="bool",
                default=False,
            ),
            ActionOption(
                name="ratings-only",
                type="bool",
                default=False,
            ),
        ],
    ),
    # ── maintenance.py (4 commands) ───────────────────────────────────────
    MaintenanceAction(
        id="library-verify",
        category="repair",
        risk="write",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="budget",
                type="int",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-repair",
        category="repair",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="budget",
                type="int",
                default=60,
            ),
        ],
    ),
    MaintenanceAction(
        id="library-clean",
        category="clean",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="only",
                type="enum",
                enum_values=["actors", "empty", "junk", "release", "orphans"],
            ),
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="category",
                type="str",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-validate",
        category="clean",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="category",
                type="str",
            ),
            ActionOption(
                name="check",
                type="str",
            ),
        ],
    ),
    # ── audit.py (3 commands) ─────────────────────────────────────────────
    MaintenanceAction(
        id="library-reconcile",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="scope",
                type="enum",
                enum_values=[
                    "merkle",
                    "dispatch_path",
                    "enrich",
                    "release",
                    "season",
                    "item",
                    "path_missing",
                ],
            ),
        ],
    ),
    MaintenanceAction(
        id="library-ghost-audit",
        category="query",
        risk="ro",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="disk",
                type="str",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-relink",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    MaintenanceAction(
        id="library-refresh-path",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="paths",
                type="str",
                required=True,
            ),
        ],
    ),
    # ── analyze.py (4 commands) ───────────────────────────────────────────
    MaintenanceAction(
        id="library-analyze",
        category="analyze",
        risk="ro",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="category",
                type="str",
            ),
            ActionOption(
                name="max-items",
                type="int",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-recommend",
        category="analyze",
        risk="ro",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="sort",
                type="enum",
                enum_values=["priority", "size", "codec"],
                default="priority",
            ),
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="category",
                type="str",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-rescrape",
        category="analyze",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[
            ActionOption(
                name="only",
                type="enum",
                enum_values=["nfo", "artwork", "episodes"],
            ),
            ActionOption(
                name="disk",
                type="str",
            ),
            ActionOption(
                name="category",
                type="str",
            ),
            ActionOption(
                name="max-items",
                type="int",
            ),
            ActionOption(
                name="item-id",
                type="int",
            ),
        ],
    ),
    MaintenanceAction(
        id="library-rescrape-item",
        category="analyze",
        risk="write",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="item_id",
                type="int",
                required=True,
            ),
        ],
    ),
    MaintenanceAction(
        id="library-report",
        category="analyze",
        risk="ro",
        long_running=True,
        dry_run="unsupported",
        options=[],
    ),
    # ── doctor.py (1 command) ─────────────────────────────────────────────
    MaintenanceAction(
        id="library-doctor",
        category="query",
        risk="ro",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="repair-queue-threshold",
                type="int",
                default=100,
            ),
            ActionOption(
                name="outbox-lag-threshold-s",
                type="int",
                default=3600,
            ),
            ActionOption(
                name="canonical-threshold-pct",
                type="int",
                default=50,
            ),
            ActionOption(
                name="stuck-scan-threshold-s",
                type="int",
                default=3600,
            ),
            ActionOption(
                name="read-videos",
                type="bool",
                default=False,
            ),
        ],
    ),
    # ── gc.py (1 command) ─────────────────────────────────────────────────
    MaintenanceAction(
        id="library-gc",
        category="fix",
        risk="write",
        long_running=False,
        dry_run="supported",
        options=[
            ActionOption(
                name="older-than-days",
                type="int",
                default=30,
            ),
        ],
    ),
    # ── catalogue.py (1 command) ──────────────────────────────────────────
    MaintenanceAction(
        id="library-catalogue-refresh",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="unsupported",
        options=[
            ActionOption(
                name="max",
                type="int",
                default=50,
            ),
        ],
    ),
    # ── fix_canonical_provider.py (1 command) ─────────────────────────────
    MaintenanceAction(
        id="library-fix-canonical-provider",
        category="fix",
        risk="write",
        long_running=False,
        dry_run="supported",
        options=[],
    ),
    # ── fix_nfo.py (1 command) ────────────────────────────────────────────
    MaintenanceAction(
        id="library-fix-nfo",
        category="fix",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    # ── fix_nfo_language.py (1 command) ───────────────────────────────────
    # It overwrites NFO files: a real run asked from the interface needs a recent preview, as a rescrape does.
    MaintenanceAction(
        id="library-fix-nfo-language",
        category="fix",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[ActionOption(name="undo", type="bool", default=False)],
    ),
    # ── fix_orphan_files.py (1 command) ───────────────────────────────────
    # A WRITE, NOT A DELETION: the two purge flags are the command line's alone (no option is served here), and
    # the run the interface asks for re-links rows.
    MaintenanceAction(
        id="library-fix-orphan-files",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    # ── fix_season_counts.py (1 command) ──────────────────────────────────
    MaintenanceAction(
        id="library-fix-season-counts",
        category="fix",
        risk="write",
        long_running=False,
        dry_run="supported",
        options=[],
    ),
    # ── dedup_titles.py (1 command) ───────────────────────────────────────
    MaintenanceAction(
        id="library-dedup-titles",
        category="fix",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    # ── duplicates_by_id.py (1 command) ───────────────────────────────────
    MaintenanceAction(
        id="library-duplicates-by-id",
        category="query",
        risk="ro",
        long_running=False,
        dry_run="unsupported",
        options=[],
    ),
    # ── idless.py (1 command) ─────────────────────────────────────────────
    MaintenanceAction(
        id="library-idless",
        # french-ok: web maintenance registry copy, the registry has no translation layer
        # french-ok: web maintenance registry copy, the registry has no translation layer
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    # ── keep_best_copy.py (1 command) ─────────────────────────────────────
    MaintenanceAction(
        id="library-keep-best-copy",
        # french-ok: web maintenance registry copy, the registry has no translation layer
        # french-ok: web maintenance registry copy, the registry has no translation layer
        category="fix",
        risk="destructive",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    # ── name_subtitles.py (1 command) ─────────────────────────────────────
    # A WRITE, NOT A DELETION: it gives names to subtitles, and takes none away.
    MaintenanceAction(
        id="library-name-subtitles",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[],
    ),
    # ── recategorize.py (1 command) ───────────────────────────────────────
    # A WRITE, NOT A DELETION: it renames folders between the categories of their disk. The interface lists; the
    # options are what a command typed by hand hands to the queue.
    MaintenanceAction(
        id="library-recategorize",
        category="fix",
        risk="write",
        long_running=True,
        dry_run="supported",
        options=[ActionOption(name="only", type="str"), ActionOption(name="undo", type="bool", default=False)],
    ),
    # ── remove_phantom_rows.py (1 command) ────────────────────────────────
    MaintenanceAction(
        id="library-remove-phantom-rows",
        category="fix",
        risk="destructive",
        long_running=False,
        dry_run="supported",
        options=[],
    ),
    # ── merge_duplicate_items.py (1 command) ──────────────────────────────
    MaintenanceAction(
        id="library-merge-duplicate-items",
        # french-ok: web maintenance registry copy, the registry has no translation layer
        # french-ok: web maintenance registry copy, the registry has no translation layer
        category="fix",
        risk="destructive",
        long_running=False,
        dry_run="supported",
        options=[],
    ),
    # ── retire_ghost_items.py (1 command) ─────────────────────────────────
    MaintenanceAction(
        id="library-retire-ghost-items",
        # french-ok: web maintenance registry copy, the registry has no translation layer
        # french-ok: web maintenance registry copy, the registry has no translation layer
        category="fix",
        risk="destructive",
        long_running=False,
        dry_run="supported",
        options=[
            ActionOption(
                name="disk",
                type="str",
                # french-ok: web maintenance registry copy, the registry has no translation layer
            ),
        ],
    ),
]
