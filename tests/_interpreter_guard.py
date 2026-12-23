"""Refuse a test session that would test another checkout's code, or run on another environment.

A workspace whose ``.venv`` lacks the ``dev`` extra has no pytest of its own: ``pytest`` then
resolves to a global interpreter, with other dependency versions and an editable install of ANOTHER
checkout's ``personalscraper``. Such a run prints « N passed » about code it never imported. The
root conftest calls :func:`refusal` before anything else is imported and stops the session on an
answer.
"""

from __future__ import annotations

from pathlib import Path

#: What fixes a refused session, named in the refusal.
REMEDY = "run `uv sync --locked --extra dev` in the checkout, then `.venv/bin/python -m pytest`"


def refusal(checkout: Path, package_origin: str | None, prefix: Path) -> str | None:
    """Say why this session would not test *checkout*, or ``None`` when it does.

    Args:
        checkout: The checkout the tests are collected in.
        package_origin: Where ``personalscraper`` would be imported from (its spec's origin), or
            ``None`` when it cannot be found.
        prefix: The running interpreter's environment (``sys.prefix``).

    Returns:
        The refusal, naming what is wrong and the remedy, or ``None``.
    """
    root = checkout.resolve()
    if package_origin is None or not Path(package_origin).resolve().is_relative_to(root):
        return f"personalscraper is imported from {package_origin}, outside {root}: {REMEDY}"
    venv = root / ".venv"
    if prefix.resolve() != venv.resolve():
        return f"the interpreter's environment is {prefix}, not {venv}: {REMEDY}"
    return None
