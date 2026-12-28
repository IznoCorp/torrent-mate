"""Every ``event_bus`` parameter of the package is required and never optional, read from the syntax tree."""

from __future__ import annotations

import ast
from pathlib import Path

# ---------------------------------------------------------------------------
# AST sweep — exhaustive guard against future regressions
# ---------------------------------------------------------------------------
#
# Walks every ``personalscraper/**/*.py`` file. Add new exemptions to ``_AST_SWEEP_EXEMPT``
# only with a written rationale.


_PERSONALSCRAPER_ROOT = Path(__file__).parent.parent.parent / "personalscraper"

# Documented exemptions: (module path relative to repo root, qualified name).
# Empty by design — the contract is "no exemptions". Any future entry must
# come with a written explanation in DESIGN.md.
_AST_SWEEP_EXEMPT: frozenset[tuple[str, str]] = frozenset()


def _iter_event_bus_params(tree: ast.AST) -> list[tuple[str, ast.arg, ast.AST | None]]:
    """Yield ``(qualified_name, arg_node, default_node)`` for each ``event_bus`` parameter.

    Walks the module AST, descending into classes and nested functions, and
    returns the qualified name (e.g. ``ClassName.method``) of every function
    whose signature contains an ``event_bus`` parameter.

    Args:
        tree: The parsed module AST.

    Returns:
        A list of ``(qualified_name, arg_node, default_or_None)`` tuples.
    """
    out: list[tuple[str, ast.arg, ast.AST | None]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qname = f"{prefix}{node.name}" if prefix else node.name
            args = node.args
            all_args = list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)
            all_defaults: list[ast.AST | None] = (
                [None] * (len(args.posonlyargs) + len(args.args) - len(args.defaults))
                + list(args.defaults)
                + list(args.kw_defaults)
            )
            for arg, default in zip(all_args, all_defaults, strict=False):
                if arg.arg == "event_bus":
                    out.append((qname, arg, default))
            new_prefix = f"{qname}."
            for child in node.body:
                visit(child, new_prefix)
        elif isinstance(node, ast.ClassDef):
            cls_prefix = f"{prefix}{node.name}." if prefix else f"{node.name}."
            for child in node.body:
                visit(child, cls_prefix)
        elif isinstance(node, ast.Module):
            for child in node.body:
                visit(child, prefix)

    visit(tree, "")
    return out


def _annotation_allows_none(annotation: ast.AST | None) -> bool:
    """Return True if the AST annotation declares ``EventBus | None`` (PEP 604) or ``Optional[EventBus]``.

    Detects both shapes:
    - ``EventBus | None`` → ``ast.BinOp(op=BitOr, ..., ast.Constant(None))``
    - ``Optional[EventBus]`` → ``ast.Subscript(value=Name(id="Optional"), ...)``
    - ``Union[EventBus, None]`` → ``ast.Subscript(value=Name(id="Union"), slice=Tuple(...))``
    """
    if annotation is None:
        return False
    # PEP 604 union: X | None
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        for side in (annotation.left, annotation.right):
            if isinstance(side, ast.Constant) and side.value is None:
                return True
            if isinstance(side, ast.Name) and side.id == "None":
                return True
    # typing.Optional[X] or typing.Union[X, None]
    if isinstance(annotation, ast.Subscript):
        if isinstance(annotation.value, ast.Name) and annotation.value.id == "Optional":
            return True
        if isinstance(annotation.value, ast.Name) and annotation.value.id == "Union":
            slice_node = annotation.slice
            if isinstance(slice_node, ast.Tuple):
                for elt in slice_node.elts:
                    if isinstance(elt, ast.Constant) and elt.value is None:
                        return True
    return False


def test_ast_sweep_no_event_bus_optional_annotation() -> None:
    """No ``personalscraper/**/*.py`` function signature may declare ``event_bus`` as ``Optional``.

    Catches future regressions where a contributor adds a new public function
    with ``event_bus: EventBus | None = None`` outside the hand-maintained
    REQUIRED_BUS_SITES list. The architecture contract is: every public site
    that takes an ``event_bus`` parameter MUST take it as required ``EventBus``.
    """
    violations: list[str] = []
    for py_file in sorted(_PERSONALSCRAPER_ROOT.rglob("*.py")):
        rel = py_file.relative_to(_PERSONALSCRAPER_ROOT.parent)
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover — defensive
            continue
        for qname, arg, _default in _iter_event_bus_params(tree):
            if (str(rel), qname) in _AST_SWEEP_EXEMPT:
                continue
            if _annotation_allows_none(arg.annotation):
                violations.append(f"{rel}:{qname} — event_bus annotation allows None")
    assert not violations, "AST sweep found Optional event_bus parameters:\n  " + "\n  ".join(violations)


def test_ast_sweep_no_event_bus_default() -> None:
    """No ``personalscraper/**/*.py`` function signature may give ``event_bus`` a default value.

    A default value (``= None`` or any other) lets callers forget the bus and
    silently route emits to nowhere — exactly the silent-regression class the
    Phase 5 required-bus contract was written to eliminate.
    """
    violations: list[str] = []
    for py_file in sorted(_PERSONALSCRAPER_ROOT.rglob("*.py")):
        rel = py_file.relative_to(_PERSONALSCRAPER_ROOT.parent)
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover — defensive
            continue
        for qname, _arg, default in _iter_event_bus_params(tree):
            if (str(rel), qname) in _AST_SWEEP_EXEMPT:
                continue
            if default is not None:
                violations.append(f"{rel}:{qname} — event_bus has a default value")
    assert not violations, "AST sweep found event_bus parameters with defaults:\n  " + "\n  ".join(violations)
