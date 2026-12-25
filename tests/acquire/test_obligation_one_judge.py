"""One question, one answer: only ``obligations.judge`` decides on a seed obligation's ``satisfied_at`` (row 960).

A stamp written under a floor looser than its tracker's today no longer says « met » alone. Every reader that
asks whether an obligation is met — the sweep, the delete authority, the seed-purge and ingest's move, the
removal answer, the two panels — asks :func:`personalscraper.acquire.obligations.judge`. This scan fails when a
module of the package tests ``satisfied_at`` itself, in Python (``is None``, ``is not None``, a truth test) or
in SQL (``satisfied_at IS NULL``), outside the places listed below with their reason.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "personalscraper"
#: The one judge.
JUDGE = ("acquire/obligations.py", "judge")
#: (module, enclosing function) → why it may test the stamp itself.
ALLOWED = {
    ("acquire/obligations.py", "sweep_obligations"): "a write guard: the sweep never stamps a row twice",
    ("acquire/obligations.py", "owed_now"): "a write guard: a row stamped met is never stamped broken afterwards",
    ("acquire/store.py", "mark_satisfied"): "a write guard: the stamp is written once, never moved",
    ("acquire/store.py", "adopt_rule"): "a write guard: a rule is adopted only on a row never stamped",
    ("acquire/store.py", "find_by_dispatched_path"): "no production caller (tests only): it decides nothing",
    ("acquire/store.py", "list_open"): "no production caller (tests only): it decides nothing",
}
_SQL = re.compile(r"satisfied_at\s+IS\s+(NOT\s+)?NULL", re.IGNORECASE)


def _is_stamp(node: ast.AST) -> bool:
    """Whether *node* reads an obligation's ``satisfied_at``.

    Args:
        node: An expression.

    Returns:
        True for ``<anything>.satisfied_at``.
    """
    return isinstance(node, ast.Attribute) and node.attr == "satisfied_at"


def _decisions(tree: ast.Module) -> list[tuple[str, int]]:
    """Every place a module decides on ``satisfied_at``, with its enclosing function.

    Args:
        tree: The module's syntax tree.

    Returns:
        (enclosing function name, line) of each test of the stamp.
    """
    found: list[tuple[str, int]] = []

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        tested: list[ast.AST] = []
        if isinstance(node, ast.Compare) and any(isinstance(op, ast.Is | ast.IsNot) for op in node.ops):
            tested = [node.left, *node.comparators]
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            tested = [node.operand]
        elif isinstance(node, ast.If | ast.IfExp | ast.While):
            tested = [node.test]
        elif isinstance(node, ast.BoolOp):
            tested = list(node.values)
        if any(_is_stamp(one) for one in tested):
            found.append((function, node.lineno))  # type: ignore[attr-defined]
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL.search(node.value):
            found.append((function, node.lineno))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, "<module>")
    return found


def test_only_the_judge_decides_on_the_stamp() -> None:
    """No module outside ``judge`` (and the places listed with their reason) tests ``satisfied_at``."""
    offenders = []
    for path in sorted(PACKAGE.rglob("*.py")):
        module = path.relative_to(PACKAGE).as_posix()
        for function, line in _decisions(ast.parse(path.read_text(encoding="utf-8"))):
            if (module, function) != JUDGE and (module, function) not in ALLOWED:
                offenders.append(f"{module}:{line} ({function})")
    assert offenders == []


def test_the_scan_sees_a_decision_on_the_stamp() -> None:
    """The scan's own red: each form of the test is found."""
    source = """
def reader(obligation, conn):
    if obligation.satisfied_at is not None:
        pass
    met = not obligation.satisfied_at
    conn.execute("SELECT id FROM seed_obligation WHERE satisfied_at IS NULL")
"""
    assert [line for _, line in _decisions(ast.parse(source))] == [3, 5, 6]


def test_the_allowed_readers_have_no_production_caller() -> None:
    """The two readers allowed as « tests only » are called by no module of the package."""
    callers = []
    for path in sorted(PACKAGE.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for name in ("find_by_dispatched_path", "list_open"):
            if re.search(rf"\.{name}\(", text):
                callers.append(f"{path.relative_to(PACKAGE).as_posix()}: {name}")
    assert callers == []
