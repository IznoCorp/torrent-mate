"""Neither the application layer nor the supervisor's command imports the ``watch`` command.

``commands/watch.py`` is v0's daemon and goes with v0: whatever the supervisor needs of it lives in
``app/``, so deleting the command breaks no import of v1.
"""

from __future__ import annotations

from pathlib import Path

from tests.architecture.test_app_library_imports import _imports

_ROOT = Path(__file__).resolve().parents[2]
_APP_DIR = _ROOT / "personalscraper" / "app"
_SUPERVISE = _ROOT / "personalscraper" / "commands" / "supervise.py"
_WATCH = "personalscraper.commands.watch"


def _violations(source: str, package: str) -> list[str]:
    """The imports of one source that reach the ``watch`` command.

    Args:
        source: Python source.
        package: The dotted package the source lives in.

    Returns:
        The imported names that are the command module or something of it.
    """
    return [name for name in _imports(source, package) if name == _WATCH or name.startswith(_WATCH + ".")]


def test_app_and_supervise_do_not_import_the_watch_command() -> None:
    """No module of ``app/``, nor ``commands/supervise.py``, imports ``commands.watch``."""
    modules = sorted(_APP_DIR.rglob("*.py"))
    assert modules, "personalscraper/app/ is missing (the guard would scan nothing)"

    found = {
        str(path.relative_to(_ROOT)): _violations(
            path.read_text(encoding="utf-8"), ".".join(path.parent.relative_to(_ROOT).parts)
        )
        for path in [*modules, _SUPERVISE]
    }

    assert {name: bad for name, bad in found.items() if bad} == {}


def test_the_guard_bites() -> None:
    """POSITIVE control: each form that reaches the command is flagged, a sibling command is not."""
    package = "personalscraper.commands"

    assert _violations("from personalscraper.commands import watch as w\n", package) == [_WATCH]
    assert _violations("from . import watch\n", package) == [_WATCH]
    assert _violations("import personalscraper.commands.watch\n", package) == [_WATCH]
    assert _violations("def f():\n    from personalscraper.commands.watch import _poll\n", package) == [
        _WATCH,
        f"{_WATCH}._poll",
    ]
    assert _violations("from personalscraper.commands import watchdog, supervise\n", package) == []
