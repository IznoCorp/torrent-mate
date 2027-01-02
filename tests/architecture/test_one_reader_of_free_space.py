"""Free space is read in one place, :mod:`personalscraper.core.disk_space`, which knows what is promised.

Another reader would count room a filing or a download already holds. Fails when a module of the package or a
script names ``disk_usage`` or ``statvfs`` itself.
"""

from __future__ import annotations

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_AUTHORITY = "personalscraper/core/disk_space.py"
_FORBIDDEN = frozenset({"disk_usage", "statvfs", "fstatvfs"})


def _named(node: ast.AST) -> tuple[str, ...]:
    """Name what a node reads: an attribute, a bare name or what it imports."""
    if isinstance(node, ast.Attribute):
        return (node.attr,)
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.ImportFrom):
        return tuple(alias.name for alias in node.names)
    return ()


def test_free_space_has_one_reader() -> None:
    """Only the authority reads a disk."""
    found: list[str] = []
    for folder in ("personalscraper", "scripts"):
        for path in sorted((_ROOT / folder).rglob("*.py")):
            relative = path.relative_to(_ROOT).as_posix()
            if relative == _AUTHORITY:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                found += [
                    f"{relative}:{getattr(node, 'lineno', 0)} {name}" for name in _named(node) if name in _FORBIDDEN
                ]
    assert found == []
