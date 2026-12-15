"""Unit tests for :func:`personalscraper.app.maintenance.execution._build_argv`.

The argument vector of a maintenance command: positionals after ``--``, flags, booleans and the four
dry-run styles. Pure: no process, no store.
"""

from __future__ import annotations

import json
import sys

from personalscraper.app.maintenance.execution import _build_argv
from personalscraper.app.maintenance.registry import REGISTRY, MaintenanceAction


def _action(action_id: str) -> MaintenanceAction:
    """The registry's entry of a command.

    Args:
        action_id: The command's id.

    Returns:
        The entry.
    """
    return next(entry for entry in REGISTRY if entry.id == action_id)


class TestBuildArgv:
    """CLI argument vector covers positional, flags, bool, and dry-run styles."""

    def test_base_argv_starts_with_executable_and_module(self) -> None:
        """The argv always starts with [sys.executable, -m, personalscraper, <id>]."""
        action = _action("library-gc")
        argv = _build_argv(action, "{}", dry_run=False)
        assert argv[0] == sys.executable
        assert argv[1] == "-m"
        assert argv[2] == "personalscraper"
        assert argv[3] == "library-gc"

    def test_positional_required_option(self) -> None:
        """Required options become positional arguments (no --flag prefix)."""
        action = _action("library-search")  # query is required
        argv = _build_argv(action, json.dumps({"query": "hello world"}), dry_run=False)
        assert "hello world" in argv
        assert "--query" not in argv

    def test_optional_str_flag(self) -> None:
        """Optional str options become --name value."""
        action = _action("library-clean")  # disk is optional str
        argv = _build_argv(action, json.dumps({"disk": "Disk1"}), dry_run=False)
        idx = argv.index("--disk")
        assert argv[idx + 1] == "Disk1"

    def test_optional_bool_true_appends_flag(self) -> None:
        """Bool True → --flag; bool False → omitted."""
        action = _action("library-backfill-ids")  # ids-only is optional bool
        argv = _build_argv(action, json.dumps({"ids-only": True}), dry_run=False)
        assert "--ids-only" in argv

    def test_optional_bool_false_omitted(self) -> None:
        """Bool False → not present in argv."""
        action = _action("library-backfill-ids")
        argv = _build_argv(action, json.dumps({"ids-only": False}), dry_run=False)
        assert "--ids-only" not in argv

    def test_dry_run_flag_style_adds_flag(self) -> None:
        """Flag-style commands add --dry-run when DRY_RUN=1."""
        action = _action("library-index")  # flag style
        argv = _build_argv(action, "{}", dry_run=True)
        assert "--dry-run" in argv

    def test_dry_run_flag_style_omits_when_false(self) -> None:
        """Flag-style commands omit --dry-run when DRY_RUN=0 (already default)."""
        action = _action("library-index")
        argv = _build_argv(action, "{}", dry_run=False)
        assert "--dry-run" not in argv

    def test_dry_run_apply_style_omits_when_dry(self) -> None:
        """Apply-style commands add nothing when DRY_RUN=1 (default is dry-run)."""
        action = _action("library-clean")  # apply style
        argv = _build_argv(action, "{}", dry_run=True)
        assert "--apply" not in argv

    def test_dry_run_apply_style_adds_apply_when_not_dry(self) -> None:
        """Apply-style commands add --apply when DRY_RUN=0."""
        action = _action("library-clean")
        argv = _build_argv(action, "{}", dry_run=False)
        assert "--apply" in argv

    def test_merge_duplicate_items_previews_unless_applied(self) -> None:
        """``library-merge-duplicate-items`` is apply-style, like its siblings: no flag previews."""
        action = _action("library-merge-duplicate-items")
        assert "--apply" not in _build_argv(action, "{}", dry_run=True)
        assert "--dry-run" not in _build_argv(action, "{}", dry_run=True)
        assert "--apply" in _build_argv(action, "{}", dry_run=False)

    def test_unsupported_dry_run_omits_all_flags(self) -> None:
        """When dry_run='unsupported', no dry-run/apply flag is added."""
        action = _action("library-status")  # dry_run='unsupported'
        argv_true = _build_argv(action, "{}", dry_run=True)
        argv_false = _build_argv(action, "{}", dry_run=False)
        assert "--dry-run" not in argv_true
        assert "--apply" not in argv_true
        assert "--dry-run" not in argv_false
        assert "--apply" not in argv_false

    # ── Finding B — library-validate apply requires --fix ──────────────────

    def test_library_validate_apply_emits_fix_and_apply(self) -> None:
        """library-validate apply run emits BOTH --fix and --apply (Finding B).

        The CLI enforces ``--apply requires --fix``; without --fix the apply
        run exits 1, so a dashboard apply of library-validate always failed.
        """
        action = _action("library-validate")
        apply_argv = _build_argv(action, "{}", dry_run=False)
        assert "--fix" in apply_argv
        assert "--apply" in apply_argv

    def test_library_validate_dry_run_emits_neither_flag(self) -> None:
        """library-validate dry-run (the bare validation report) emits neither flag."""
        action = _action("library-validate")
        dry_argv = _build_argv(action, "{}", dry_run=True)
        assert "--fix" not in dry_argv
        assert "--apply" not in dry_argv

    def test_other_apply_command_does_not_get_fix(self) -> None:
        """A non-validate apply-style command (library-clean) gets --apply but NOT --fix."""
        action = _action("library-clean")
        apply_argv = _build_argv(action, "{}", dry_run=False)
        assert "--apply" in apply_argv
        assert "--fix" not in apply_argv

    # ── Finding H — positional flag-injection hardening ────────────────────

    def test_required_positional_placed_after_double_dash(self) -> None:
        """A required value beginning with '-' is passed after ``--`` (Finding H).

        The ``--`` sentinel prevents click from reparsing a positional value
        like ``--config=/x`` as an option.
        """
        action = _action("library-search")  # query is a required positional
        argv = _build_argv(action, json.dumps({"query": "--config=/x"}), dry_run=False)
        assert "--" in argv
        assert "--config=/x" in argv
        assert argv.index("--") < argv.index("--config=/x")

    def test_no_double_dash_when_no_positionals(self) -> None:
        """Commands without required positionals get no bare ``--`` sentinel."""
        action = _action("library-clean")  # no required positionals
        argv = _build_argv(action, "{}", dry_run=True)
        assert "--" not in argv
