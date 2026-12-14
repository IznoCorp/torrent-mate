"""The engine writes ``app.db`` through ports its composition root hands it, never from a path (k9 P17a, DESIGN § 2.6).

The run history, the scrape decisions and the destructive journal each have a port in ``core/``
(:class:`~personalscraper.core.run_history_port.RunHistoryPort`,
:class:`~personalscraper.core.decision_port.DecisionPort`,
:class:`~personalscraper.core.destruction_port.DestructionPort`), as ``core/provenance_port.py`` has for
the provenance. The composition roots (:func:`~personalscraper.app.composition.build_engine_ports`, called by
the process's ``build_app_context`` and by the CLI's command boundary) build the concrete writers; a module
of the engine receives the port as a parameter.

This test fails when an engine module builds a concrete writer itself (``PipelineRunWriter(...)``,
``DecisionWriter(...)``, ``AppDestructionJournal(...)``) or appends to the journal with the path-taking
``record_destruction(...)``. The application layer (``app/``) and the CLI composition (``commands/``,
``cli_helpers/``) are the composition: they may build them, the engine may not.
"""

from __future__ import annotations

import ast
from pathlib import Path

_PACKAGE_DIR = Path(__file__).parent.parent.parent / "personalscraper"

#: The constructors and the path-taking function the engine does not call.
_FORBIDDEN = frozenset({"PipelineRunWriter", "DecisionWriter", "AppDestructionJournal", "record_destruction"})

#: The files that DEFINE the concrete writers.
_DEFINITIONS = frozenset(
    {"pipeline_history.py", "scraper/decision_writer.py", "indexer/destructive_journal.py"},
)

#: The composition: the application layer and the CLI layer build the concrete writers.
_COMPOSITION_PREFIXES = ("app/", "commands/", "cli_helpers/")


def _called_name(node: ast.Call) -> str | None:
    """Name what a call calls, for a plain name or an attribute.

    Args:
        node: A call node.

    Returns:
        The called name, or ``None`` for anything else.
    """
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _violations() -> list[str]:
    """List every engine call to a concrete writer, as ``path:line name``.

    Returns:
        The violations, sorted.
    """
    found: list[str] = []
    for path in sorted(_PACKAGE_DIR.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_DIR).as_posix()
        if relative in _DEFINITIONS or relative.startswith(_COMPOSITION_PREFIXES):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and _called_name(node) in _FORBIDDEN:
                found.append(f"{relative}:{node.lineno} {_called_name(node)}")
    return found


def test_the_engine_builds_no_concrete_app_db_writer() -> None:
    """No engine module builds a run-history, decision or journal writer: the composition root hands it one."""
    assert _violations() == []
