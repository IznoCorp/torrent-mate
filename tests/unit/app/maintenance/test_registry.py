"""Tests for the maintenance action registry (sub-phase 1.2).

Covers:
1. Completeness — registry IDs match Typer-registered ``library-*`` commands.
2. Uniqueness — no duplicate ``id`` values.
3. Option-flag validity — every ``options[].name`` maps to a real CLI flag.
4. Destructive → dry-run invariant — every ``risk='destructive'`` action has
   ``dry_run='supported'``.
5. Maquette parity — the maquette's seed draws exactly the registry's actions.
6. No word — the models hold no French field and the module no French literal.
"""

from __future__ import annotations

import ast
import importlib
import json
import re
import sys
from pathlib import Path
from typing import cast

import pytest
from _repo_paths import DESIGN_SRC, ROOT

# Import the library commands package to register all @app.command callbacks.
import personalscraper.commands.library  # noqa: F401 — triggers @app.command registration
from personalscraper.app.maintenance.actions import CATALOGUE
from personalscraper.app.maintenance.registry import REGISTRY
from personalscraper.cli_app import app

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _kebab(name: str) -> str:
    """Convert a snake_case function name to its kebab-case CLI name.

    The Typer ``@app.command`` decorator with an explicit ``name`` argument
    takes precedence; this function handles the common case where the CLI
    name is derived from the function name by replacing underscores with
    hyphens (Typer's default).

    Args:
        name: Function name (snake_case), e.g. ``"library_ghost_audit"``.

    Returns:
        Kebab-case name, e.g. ``"library-ghost-audit"``.
    """
    return name.replace("_", "-")


def _get_cli_command_names() -> set[str]:
    """Return the set of ``library-*`` command names registered on the Typer app.

    Introspects ``app.registered_commands``, deriving each CLI name from
    ``command.name`` (explicit ``@app.command("name")``) or the kebab-cased
    callback ``__name__`` (Typer default).

    Returns:
        Set of strings like ``{"library-status", "library-search", ...}``.
    """
    names: set[str] = set()
    for cmd in app.registered_commands:
        if cmd.name is not None:
            cli_name = cmd.name
        elif cmd.callback is not None:
            cli_name = _kebab(cmd.callback.__name__)
        else:
            continue
        if cli_name.startswith("library-"):
            names.add(cli_name)
    return names


def _source_file_for_command(cli_name: str) -> Path:
    """Find the source file for a library-* command via its Typer callback.

    Uses ``callback.__module__`` to locate the defining module (not the
    re-exporting ``__init__.py``), then resolves ``module.__file__``.

    Args:
        cli_name: Kebab-case CLI name, e.g. ``"library-index"``.

    Returns:
        Absolute ``Path`` to the ``.py`` file that defines the callback.

    Raises:
        ValueError: If the command is not registered or its source file
            cannot be determined.
    """
    for cmd in app.registered_commands:
        resolved = cmd.name if cmd.name is not None else (_kebab(cmd.callback.__name__) if cmd.callback else None)
        if resolved == cli_name and cmd.callback is not None:
            mod = importlib.import_module(cmd.callback.__module__)
            src = mod.__file__
            if src is None:
                raise ValueError(
                    f"Could not resolve source file for {cli_name!r} "
                    f"(module {cmd.callback.__module__} has __file__=None)"
                )
            return Path(src).resolve()
    raise ValueError(f"Command {cli_name!r} not found in registered_commands")


def _extract_param_names(source: str, func_name: str) -> set[str]:
    """Extract parameter names from a function definition in source code.

    Parses the source with ``ast`` and returns the set of parameter names
    (excluding ``ctx``, ``self``, ``*args``, ``**kwargs``). Used to verify
    that positional-argument option names correspond to real function
    parameters.

    Args:
        source: Full source text of the module.
        func_name: Name of the function to find (e.g. ``"library_search"``).

    Returns:
        Set of parameter name strings.
    """
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            params: set[str] = set()
            for arg in node.args.args:
                if arg.arg not in ("ctx", "self"):
                    params.add(arg.arg)
            return params
    return set()


def _extract_flag_names(source: str) -> set[str]:
    """Extract all ``--flag`` names mentioned in the source text.

    Uses a regex to find ``--flag-name`` patterns in the source. This is a
    conservative heuristic: it may miss flags constructed dynamically, but
    all 25 library-* commands use literal ``typer.Option(...)`` decorators
    so every flag appears as a ``"--flag-name"`` string literal.

    Args:
        source: Full source text of the module.

    Returns:
        Set of flag name strings (WITHOUT the leading ``--``), e.g.
        ``{"disk", "dry-run", "mode"}``.
    """
    flags: set[str] = set()
    for match in re.finditer(r"--([a-z][a-z0-9_-]*)", source):
        flags.add(match.group(1))
    return flags


# ---------------------------------------------------------------------------
# Test 1 — Completeness vs Typer ground truth
# ---------------------------------------------------------------------------


def test_registry_commands_match_typer_app() -> None:
    """The registry MUST cover every ``library-*`` command registered on the Typer app.

    If a 26th command is added later without a registry entry, this test fails
    loudly — the developer must add the corresponding :class:`MaintenanceAction`.
    """
    cli_names = _get_cli_command_names()
    registry_ids = {a.id for a in REGISTRY}

    missing_from_registry = cli_names - registry_ids
    extra_in_registry = registry_ids - cli_names

    assert not missing_from_registry, (
        f"Commands registered on Typer but missing from REGISTRY: {sorted(missing_from_registry)}"
    )
    assert not extra_in_registry, f"Entries in REGISTRY not found on Typer app: {sorted(extra_in_registry)}"


# ---------------------------------------------------------------------------
# Test 2 — Unique IDs
# ---------------------------------------------------------------------------


def test_registry_ids_unique() -> None:
    """Every :attr:`MaintenanceAction.id` must be unique."""
    ids = [a.id for a in REGISTRY]
    duplicates = {i for i in ids if ids.count(i) > 1}
    assert not duplicates, f"Duplicate registry ids: {sorted(duplicates)}"


# ---------------------------------------------------------------------------
# Test 3 — Every option name maps to a real CLI flag
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", REGISTRY, ids=lambda a: a.id)
def test_option_names_match_cli_flags(action: object) -> None:
    """For each action, every ``options[].name`` must appear in the CLI source.

    Positional arguments (no ``--`` prefix in the CLI) are verified by
    checking the function's parameter names. Optional flags are verified
    by grepping for ``--<name>`` in the source file.
    """
    from personalscraper.app.maintenance.registry import MaintenanceAction  # noqa: PLC0415

    action = cast(MaintenanceAction, action)
    src_file = _source_file_for_command(action.id)
    source = src_file.read_text(encoding="utf-8")

    # The callback function name is the snake_case version of the CLI name.
    func_name = action.id.replace("-", "_")
    param_names = _extract_param_names(source, func_name)
    flag_names = _extract_flag_names(source)

    for opt in action.options:
        if opt.required:
            # Positional argument — must appear as a function parameter.
            assert opt.name in param_names, (
                f"{action.id}: option {opt.name!r} (required) not found in "
                f"function parameters {sorted(param_names)} in {src_file.name}"
            )
        else:
            # Optional flag — must appear as --<name> in the source.
            assert opt.name in flag_names, (
                f"{action.id}: option --{opt.name!r} not found in flags {sorted(flag_names)} in {src_file.name}"
            )


# ---------------------------------------------------------------------------
# Test 4 — Destructive → dry-run invariant
# ---------------------------------------------------------------------------


def test_destructive_actions_support_dry_run() -> None:
    """Every action with ``risk='destructive'`` MUST have ``dry_run='supported'``.

    This is a backend-enforced invariant: a destructive action without a
    dry-run toggle is a safety hazard in the web UI.
    """
    violations: list[str] = []
    for action in REGISTRY:
        if action.risk == "destructive" and action.dry_run != "supported":
            violations.append(action.id)
    assert not violations, f"Destructive actions without dry_run='supported': {violations}"


# ---------------------------------------------------------------------------
# Test 5 — Maquette seed parity
# ---------------------------------------------------------------------------

_MAQUETTE_SEED = DESIGN_SRC / "mocks/seeds/maintenance-actions.json"


def test_maquette_seed_matches_registry() -> None:
    """The maquette's maintenance seed draws exactly v1's action ids.

    v1's catalogue is ``app/maintenance/actions.py``'s. A command added to (or removed
    from) it must be mirrored in the seed, otherwise the maquette's parity rule fails only in the slow harness.

    Raises:
        AssertionError: When ids are missing from or extra in the seed; the
            message names them and the seed file to edit.
    """
    catalogue_ids = set(CATALOGUE)
    seed_ids = {entry["id"] for entry in json.loads(_MAQUETTE_SEED.read_text(encoding="utf-8"))}
    missing = sorted(catalogue_ids - seed_ids)
    extra = sorted(seed_ids - catalogue_ids)
    assert not missing and not extra, (
        f"maquette seed out of step with v1's catalogue — missing from the seed: {missing}; "
        f"extra in the seed: {extra}. Edit {_MAQUETTE_SEED.relative_to(ROOT)}"
    )


# ---------------------------------------------------------------------------
# Test 6 — The registry carries no word
# ---------------------------------------------------------------------------


def test_registry_models_carry_no_word() -> None:
    """The registry's models hold no French wording field.

    v1's ``MaintenanceActionModel`` carries no word (the interface words the action by its
    ``id``) and v0, the only reader of ``title``/``description``/``label``/``help``, is gone.
    A field coming back would put user text in the backend again, outside the translation layer.
    """
    from personalscraper.app.maintenance.registry import ActionOption, MaintenanceAction  # noqa: PLC0415

    assert not {"title", "description"} & set(MaintenanceAction.model_fields)
    assert not {"label", "help"} & set(ActionOption.model_fields)


def test_registry_module_holds_no_french_literal() -> None:
    """No string literal of ``registry.py`` is French, docstrings included (arm 14).

    Raises:
        AssertionError: When the guard's own scanner finds a French literal in the module; the
            message names the lines.
    """
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import nofrench_backend  # noqa: PLC0415

    registry = (ROOT / "personalscraper/app/maintenance/registry.py").resolve()
    lines = [line for path, line in nofrench_backend.backend_french_literals(ROOT) if path.resolve() == registry]
    assert lines == [], f"French literals left in registry.py at lines {lines}"


def test_the_defaults_the_interface_words_as_facts_are_still_the_registry_s() -> None:
    """The screen states two defaults as facts: a whole scan of every disk, fifty series a launch.

    The descriptions of ``library-index`` and ``library-catalogue-refresh`` (``screens.maintenance.actions`` of
    the interface's ``fr.json`` and ``en.json``) say them in words. A default that moves makes those words
    untrue: reword both languages in the change that moves it, then this test.
    """
    defaults = {(action.id, option.name): option.default for action in REGISTRY for option in action.options}

    assert defaults[("library-index", "mode")] == "full"
    assert defaults[("library-catalogue-refresh", "max")] == 50


def test_the_orphan_files_repair_is_a_write_not_a_deletion() -> None:
    """``library-fix-orphan-files`` deletes nothing as the registry serves it.

    Its two purge flags are the command line's alone (``options=[]``): the run the interface asks for re-links
    rows. Declared destructive, it was tagged « supprime » and locked behind a trial (preprod reading, 2026-12-26).
    """
    action = next(one for one in REGISTRY if one.id == "library-fix-orphan-files")

    assert action.options == []
    assert action.risk == "write"
