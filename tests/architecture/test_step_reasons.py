"""AST guard: a step report gains no text without its reason code (i18n OPEN-5 = B).

A step writes its "why" in ``details`` and ``warnings``, which the command line and v0
print, and the same thing as a :class:`~personalscraper.reports.reasons.StepReason` in
``reasons``, which the interface words. Three shapes are walked in the step packages:

* ``x.details.append(...)`` / ``x.warnings.append(...)`` (``extend``, ``insert``, ``+=``,
  or a local ``details``/``warnings`` list): the same block adds to ``x.reasons`` at least
  as many times as to the longer of the two texts;
* ``record(..., detail=|warning=)``: it passes ``reason=``;
* ``StepReport(..., details=|warnings=)``: it passes ``reasons=``.

:data:`_TO_CONVERT` holds the files whose sites do not give their code yet. It only
shrinks: a listed file with nothing left to convert fails until it is removed.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

_PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "personalscraper"

#: The packages and modules whose texts end in a step report.
_STEP_PACKAGES = ("dispatch", "enforce", "ingest", "process", "scraper", "sorter", "trailers", "verify")
_STEP_MODULES = ("pipeline.py", "pipeline_protocol.py", "pipeline_steps.py")

#: Files the walk reads past, with why their ``details``/``warnings`` are no step report's text.
_EXEMPT = {
    "pipeline_protocol.py": "record() itself adds each argument under its own guard; its callers are walked",
    "verify/config_home.py": "the warnings of the configuration directory's check, no step",
    "verify/library_checks.py": "the check names of a library verification, no step",
}

#: Files whose sites do not give their code yet.
_TO_CONVERT = {
    "dispatch/run.py",
    "enforce/run.py",
    "enforce/structure_validator.py",
    "process/cleanup.py",
    "process/extract.py",
    "process/reclean.py",
    "process/run.py",
    "scraper/_writeback.py",
    "scraper/movie_service.py",
    "scraper/rename_service.py",
    "scraper/run.py",
    "scraper/tv_service.py",
    "scraper/tv_service_nfo.py",
    "scraper/tv_service_write.py",
    "trailers/step.py",
    "verify/run.py",
}

_TEXT_LISTS = ("details", "warnings")
_ADDERS = ("append", "extend", "insert")
#: A call that takes texts, with the keyword that carries their codes.
_TEXT_CALLS = {"record": (("detail", "warning"), "reason"), "StepReport": (_TEXT_LISTS, "reasons")}


def _added_list(statement: ast.stmt) -> tuple[str, str] | None:
    """Name the list a statement adds to, as ``(owner, list name)``.

    Args:
        statement: Any statement of a block.

    Returns:
        The owner's syntax dump (empty for a local list) and the list's name; ``None``
        when the statement adds to no named list.
    """
    target: ast.expr | None = None
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        func = statement.value.func
        if isinstance(func, ast.Attribute) and func.attr in _ADDERS:
            target = func.value
    elif isinstance(statement, ast.AugAssign):
        target = statement.target
    if isinstance(target, ast.Attribute):
        return ast.dump(target.value), target.attr
    if isinstance(target, ast.Name):
        return "", target.id
    return None


def _blocks(tree: ast.AST) -> Iterator[list[ast.stmt]]:
    """Yield every statement block of a module.

    Args:
        tree: The parsed module.

    Yields:
        Each ``body``, ``orelse`` and ``finalbody`` statement list.
    """
    for node in ast.walk(tree):
        for name in ("body", "orelse", "finalbody"):
            block = getattr(node, name, None)
            if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
                yield block


def _passes(call: ast.Call, keyword: str) -> bool:
    """Tell whether *call* passes *keyword* with something other than ``None``.

    Args:
        call: The call.
        keyword: The keyword argument's name.

    Returns:
        True when the argument is given.
    """
    return any(
        kw.arg == keyword and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
        for kw in call.keywords
    )


def _lines_without_reason(source: str) -> list[int]:
    """Find the lines of *source* that give a step report a text without its code.

    Args:
        source: A module's source.

    Returns:
        The offending line numbers, sorted.
    """
    tree = ast.parse(source)
    lines: set[int] = set()
    for block in _blocks(tree):
        added: Counter[tuple[str, str]] = Counter()
        first: dict[str, int] = {}
        for statement in block:
            found = _added_list(statement)
            if found is None:
                continue
            added[found] += 1
            if found[1] in _TEXT_LISTS:
                first.setdefault(found[0], statement.lineno)
        for owner, line in first.items():
            if added[owner, "reasons"] < max(added[owner, name] for name in _TEXT_LISTS):
                lines.add(line)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _TEXT_CALLS:
            texts, codes = _TEXT_CALLS[node.func.id]
            if any(_passes(node, text) for text in texts) and not _passes(node, codes):
                lines.add(node.lineno)
    return sorted(lines)


def _step_files() -> list[str]:
    """List the walked files, relative to the package.

    Returns:
        The step packages' modules and the pipeline's, the exempt ones left out.
    """
    files = [path for package in _STEP_PACKAGES for path in (_PACKAGE_ROOT / package).rglob("*.py")]
    files += [_PACKAGE_ROOT / module for module in _STEP_MODULES]
    names = (path.relative_to(_PACKAGE_ROOT).as_posix() for path in files)
    return sorted(name for name in names if name not in _EXEMPT)


@pytest.mark.parametrize("name", _step_files())
def test_a_step_text_comes_with_its_code(name: str) -> None:
    """A converted file has no bare text; a file still listed has one left."""
    lines = _lines_without_reason((_PACKAGE_ROOT / name).read_text(encoding="utf-8"))

    if name in _TO_CONVERT:
        assert lines, f"{name} gives every code: remove it from _TO_CONVERT"
    else:
        assert not lines, f"{name}: text without its StepReason at line(s) {lines}"


def test_the_listed_files_exist() -> None:
    """A renamed or removed file does not linger in a list."""
    missing = sorted(name for name in _TO_CONVERT | set(_EXEMPT) if not (_PACKAGE_ROOT / name).is_file())

    assert not missing


@pytest.mark.parametrize(
    "source",
    [
        "report.details.append('x')",
        "report.warnings.extend(other.warnings)",
        "report.details.insert(0, 'x')",
        "report.details += ['x']",
        "details.append('x')",
        "report.details.append('x')\nother.reasons.append(r)",
        "report.details.append('x')\nreport.details.append('y')\nreport.reasons.append(r)",
        "if broken:\n    report.warnings.append('x')\nreport.reasons.append(r)",
        "record(report, bus, detail='x')",
        "record(report, bus, warning='x', reason=None)",
        "StepReport(name='sort', details=['x'])",
    ],
)
def test_the_walk_sees_a_bare_text(source: str) -> None:
    """Each way of adding a text without its code is caught."""
    assert _lines_without_reason(source)


@pytest.mark.parametrize(
    "source",
    [
        "report.details.append('x')\nreport.reasons.append(r)",
        "report.warnings.append('x')\nreport.details.append('x')\nreport.reasons.append(r)",
        "details.append('x')\nreasons.append(r)",
        "record(report, bus, detail='x', reason=r)",
        "record(report, bus, status='skipped')",
        "StepReport(name='sort', details=['x'], reasons=[r])",
        "details.moved.append('x')",
    ],
)
def test_the_walk_accepts_a_coded_text(source: str) -> None:
    """A text beside its code, and a typed payload's list, pass."""
    assert not _lines_without_reason(source)
