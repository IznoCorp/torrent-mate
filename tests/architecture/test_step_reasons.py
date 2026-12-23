"""AST guard: a step report carries no sentence (i18n OPEN-5 = B, S-1b).

A step says what happened as a :class:`~personalscraper.reports.reasons.StepReason` in
``reasons``: a code and its parameters, which the interface and the command line word in the
reader's language. ``StepReport.details`` and ``.warnings`` stay for counts and machine facts
(the paths a cleanup removed, which :class:`~personalscraper.reports.cleanup.CleanupDetails`
reads), never for English or French text. Three shapes are walked in the step packages:

* ``x.details.append(...)`` / ``x.warnings.append(...)`` (``extend``, ``insert``, ``+=``, or a
  local ``details``/``warnings`` list);
* ``record(..., detail=|warning=)``;
* ``StepReport(..., details=|warnings=)``.

:data:`_EXEMPT` holds the files whose lists are no step report's text, with why. :data:`_ALLOWED_SITES`
holds, by statement, the machine-fact adds of a file that is otherwise walked.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from pathlib import Path

import pytest

_PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "personalscraper"

#: The packages and modules whose texts end in a step report.
_STEP_PACKAGES = ("dispatch", "enforce", "ingest", "process", "scraper", "sorter", "trailers", "verify")
_STEP_MODULES = ("pipeline.py", "pipeline_protocol.py", "pipeline_steps.py")

#: Files the walk reads past, with why their ``details``/``warnings`` are no step report's text.
_EXEMPT = {
    "pipeline_protocol.py": "record() itself carries the machine-fact channel; its callers are walked",
    "verify/config_home.py": "the warnings of the configuration directory's check, no step",
    "verify/library_checks.py": "the check names of a library verification, no step",
    "enforce/structure_validator.py": "a StructureResult's warnings, logged by the step; its reasons go to the report",
    "scraper/_root_videos.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
    "scraper/_writeback.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
    "scraper/movie_service.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
    "scraper/rename_service.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
    "scraper/tv_service.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
    "scraper/tv_service_nfo.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
    "scraper/tv_service_write.py": "a ScrapeResult's warnings, never a report's; its reasons go to the report",
}

#: The statements allowed in a walked file, by their source text, with why: each adds machine facts
#: (paths), never a sentence. Any other statement of the same file is still refused.
_ALLOWED_SITES = {
    "process/cleanup.py": {
        "report.details.append(f'[DRY-RUN] {rel_path}')": "a removed directory's path, previewed",
        "report.details.append(str(rel_path))": "a removed directory's path: CleanupDetails.removed is built from it",
    },
    "process/run.py": {
        "cleanup_report.details.extend(cat_report.details)": "merges each category's removed paths",
    },
}

_TEXT_LISTS = ("details", "warnings")
_ADDERS = ("append", "extend", "insert")
#: A call that takes texts, with the keywords that carry them.
_TEXT_CALLS = {"record": ("detail", "warning"), "StepReport": _TEXT_LISTS}


def _added_list(statement: ast.stmt) -> str | None:
    """Name the list a statement adds to.

    Args:
        statement: Any statement of a block.

    Returns:
        The list's name; ``None`` when the statement adds to no named list.
    """
    target: ast.expr | None = None
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        func = statement.value.func
        if isinstance(func, ast.Attribute) and func.attr in _ADDERS:
            target = func.value
    elif isinstance(statement, ast.AugAssign):
        target = statement.target
    if isinstance(target, ast.Attribute):
        return target.attr
    if isinstance(target, ast.Name):
        return target.id
    return None


def _statements(tree: ast.AST) -> Iterator[ast.stmt]:
    """Yield every statement of a module.

    Args:
        tree: The parsed module.

    Yields:
        Each statement, in any block.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt):
            yield node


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


def _lines_with_text(source: str, allowed: Iterable[str] = ()) -> list[int]:
    """Find the lines of *source* that give a step report a sentence.

    Args:
        source: A module's source.
        allowed: The source text of the statements that add machine facts, which pass.

    Returns:
        The offending line numbers, sorted.
    """
    tree = ast.parse(source)
    lines = {
        s.lineno for s in _statements(tree) if _added_list(s) in _TEXT_LISTS and ast.unparse(s) not in set(allowed)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _TEXT_CALLS:
            if any(_passes(node, text) for text in _TEXT_CALLS[node.func.id]):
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
def test_a_step_report_carries_no_sentence(name: str) -> None:
    """A step module adds nothing to ``details``/``warnings`` and passes no ``detail``/``warning``."""
    lines = _lines_with_text((_PACKAGE_ROOT / name).read_text(encoding="utf-8"), _ALLOWED_SITES.get(name, {}))

    assert not lines, f"{name}: a sentence for a step report at line(s) {lines}: give a StepReason instead"


def test_the_allowed_sites_still_exist() -> None:
    """An allowed statement that is gone from its file leaves the list."""
    stale = sorted(
        f"{name}: {site}"
        for name, sites in _ALLOWED_SITES.items()
        for site in sites
        if site not in {ast.unparse(s) for s in _statements(ast.parse((_PACKAGE_ROOT / name).read_text("utf-8")))}
    )

    assert not stale


def test_the_exempt_files_exist() -> None:
    """A renamed or removed file does not linger in the list."""
    missing = sorted(name for name in _EXEMPT if not (_PACKAGE_ROOT / name).is_file())

    assert not missing


def test_an_exempt_file_still_needs_its_exemption() -> None:
    """A file with nothing left to exempt leaves the list."""
    idle = sorted(
        name
        for name in _EXEMPT
        if name != "pipeline_protocol.py" and not _lines_with_text((_PACKAGE_ROOT / name).read_text(encoding="utf-8"))
    )

    assert not idle, f"remove from _EXEMPT: {idle}"


@pytest.mark.parametrize(
    "source",
    [
        "report.details.append('x')",
        "report.warnings.extend(other.warnings)",
        "report.details.insert(0, 'x')",
        "report.details += ['x']",
        "details.append('x')",
        "if broken:\n    report.warnings.append('x')",
        "record(report, bus, detail='x')",
        "record(report, bus, warning='x', reason=r)",
        "StepReport(name='sort', details=['x'])",
        "StepReport(name='sort', warnings=['x'], reasons=[r])",
        "cleanup_report.details.extend(cat_report.details)\ncleanup_report.details.append(f'x {n}')",
    ],
)
def test_the_walk_sees_a_sentence(source: str) -> None:
    """Each way of adding a sentence to a step report is caught, a code beside it or not."""
    assert _lines_with_text(source)


def test_an_allowed_site_passes_and_its_neighbour_does_not() -> None:
    """Only the statement named passes: a sentence beside it in the same file is refused."""
    allowed = ["cleanup_report.details.extend(cat_report.details)"]

    assert not _lines_with_text("cleanup_report.details.extend(cat_report.details)", allowed)
    assert _lines_with_text(
        "cleanup_report.details.extend(cat_report.details)\nreport.details.append('x')", allowed
    ) == [2]
    assert _lines_with_text("cleanup_report.details.extend(['x'])", allowed)


@pytest.mark.parametrize(
    "source",
    [
        "report.reasons.append(r)",
        "record(report, bus, status='skipped', reason=r)",
        "record(report, bus, detail=None, reason=r)",
        "StepReport(name='sort', reasons=[r])",
        "details.moved.append('x')",
    ],
)
def test_the_walk_accepts_a_reason(source: str) -> None:
    """A reason, and a typed payload's list, pass."""
    assert not _lines_with_text(source)
