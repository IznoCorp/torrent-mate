"""The write hold of the catalogue's commands, in one place (DESIGN § 2.5, Question 3).

Every maintenance action of risk ``write`` or ``destructive`` is a command a person may also type. Typed
for real, it answers to the supervisor's lease as the pipeline steps do
(:func:`~personalscraper.cli_helpers.write_hold.write_hold`); typed as a dry run, it takes nothing. The
registry says which flag writes (``DRY_RUN_STYLE``: ``--dry-run`` absent, or ``--apply`` present, or an
action that has no dry run), so the guard is derived from it rather than copied into the thirty-odd
commands: a command added to the registry is guarded with no further edit, and the test that walks the
registry fails when its flag does not exist on the command.

Under a supervisor's lease a real run of an action that can be queued is asked of the queue with the options
typed, and followed (case 2, Question 1 of the operator); the action's own guards apply to that ask as to the
interface's, so a destructive action still needs a fresh whole-action dry run. An action that needs an option
a request does not carry (``library-refresh-path``, ``library-rescrape-item``) is refused with the sentence
that names ``run`` and the interface.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Mapping
from enum import Enum
from typing import TYPE_CHECKING, Any, Final

import typer
from typer.models import OptionInfo

from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk
from personalscraper.app.maintenance.registry import REGISTRY, MaintenanceAction
from personalscraper.app.maintenance.runner import _DRY_RUN_STYLE
from personalscraper.cli_helpers.write_hold import write_hold
from personalscraper.cli_state import state

if TYPE_CHECKING:
    from rich.console import Console

    from personalscraper.conf.models.config import Config

#: The busy exit code of a ``library-*`` command: the maintenance runner re-queues on it (exit 1 is a real error).
LIBRARY_BUSY_EXIT: Final = 3

#: The registry's actions the guard stands before: everything that may write, queueable or not.
GUARDED: Final[Mapping[str, MaintenanceAction]] = {entry.id: entry for entry in REGISTRY if entry.risk != "ro"} | {
    action.id: action.command for action in CATALOGUE.values() if action.risk is not ActionRisk.RO
}


def typed_for_real(action: MaintenanceAction, params: Mapping[str, Any]) -> bool:
    """Whether the command, typed with *params*, writes: the registry's dry-run style says which flag.

    Args:
        action: The registry's entry of the command.
        params: The command's parameters as Typer parsed them, by parameter name.

    Returns:
        ``False`` for a dry run; ``True`` for a real run, and for an action that has no dry run.
    """
    if action.dry_run != "supported":
        return True
    if params.get("dry_run"):
        return False
    if _DRY_RUN_STYLE.get(action.id, "flag") == "apply":
        # ``library-validate`` writes only with ``--fix --apply``; ``--apply`` alone is a refused argument.
        return bool(params.get("apply")) and (action.id != "library-validate" or bool(params.get("fix")))
    return True


def _option_params(callback: Callable[..., Any]) -> dict[str, tuple[str, Any]]:
    """The command's options by the flag name the registry uses.

    Args:
        callback: The command's function.

    Returns:
        ``{flag name: (parameter name, default)}`` for every parameter declared with ``typer.Option``; the flag
        name is the first long form without its dashes, or the parameter's own name with dashes.
    """
    found: dict[str, tuple[str, Any]] = {}
    for name, parameter in inspect.signature(callback).parameters.items():
        info = parameter.default
        if not isinstance(info, OptionInfo):
            continue
        longs = [decl for decl in (info.param_decls or ()) if decl.startswith("--")]
        flag = longs[0][2:] if longs else name.replace("_", "-")
        found[flag] = (name, info.default)
    return found


def typed_options(action: MaintenanceAction, callback: Callable[..., Any], params: Mapping[str, Any]) -> dict[str, Any]:
    """The options the command was typed with that the registry declares and that differ from the default.

    Args:
        action: The registry's entry of the command.
        callback: The command's function.
        params: The command's parameters as Typer parsed them.

    Returns:
        The options as a maintenance request carries them: a ``bool`` only when set, no ``None``.
    """
    declared = _option_params(callback)
    typed: dict[str, Any] = {}
    for option in action.options:
        if option.name not in declared:
            continue
        name, default = declared[option.name]
        value = params.get(name)
        if isinstance(value, Enum):
            value = value.value
        if value is None or value is False or value == default:
            continue
        typed[option.name] = value
    return typed


def _asking(
    action: MaintenanceAction, callback: Callable[..., Any], params: Mapping[str, Any], config: Config, console: Console
) -> Callable[[], int] | None:
    """What the command does instead of writing while a supervisor's lease is live.

    Args:
        action: The registry's entry of the command.
        callback: The command's function.
        params: The command's parameters.
        config: The loaded configuration.
        console: Where it prints.

    Returns:
        The ask-and-follow, or ``None`` when the action cannot be asked of the queue: it is refused instead.
    """
    listed = CATALOGUE.get(action.id)
    if listed is None or listed.risk is ActionRisk.RO:
        return None
    options = typed_options(action, callback, params)

    def ask_and_follow() -> int:
        """Ask one real run with the options typed and follow it to its end.

        Returns:
            The request's exit code.
        """
        from personalscraper.commands import run_follow  # noqa: PLC0415 — the commands load only for a command
        from personalscraper.config import get_settings  # noqa: PLC0415

        services = run_follow.open_services(config, get_settings())
        try:
            return run_follow.enqueue_and_follow_maintenance(services, config, console, action.id, options=options)
        finally:
            services.close()

    return ask_and_follow


def _guarded(action: MaintenanceAction, callback: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap one command's function in the write hold.

    Args:
        action: The registry's entry of the command.
        callback: The command's function.

    Returns:
        A function with the same signature that holds the right to write when typed for real.
    """

    @functools.wraps(callback)
    def guard(*args: Any, **kwargs: Any) -> Any:
        """Hold the right to write around the command when it is typed for real.

        Args:
            *args: The command's positional arguments.
            **kwargs: The command's parameters.

        Returns:
            What the command returns.
        """
        if not typed_for_real(action, kwargs):
            return callback(*args, **kwargs)
        ctx = args[0] if args else kwargs["ctx"]  # every catalogue command takes the Typer context first
        config = ctx.obj.config
        console = state["console"]
        busy = LIBRARY_BUSY_EXIT if action.id.startswith("library-") else 1
        with write_hold(
            config,
            action.id,
            exit_busy=busy,
            console=console,
            queued=_asking(action, callback, kwargs, config, console),
        ):
            return callback(*args, **kwargs)

    guard.__write_hold__ = True  # type: ignore[attr-defined]
    return guard


def guard_catalogue(app: typer.Typer) -> list[str]:
    """Stand the write hold before every registered command that is a write or destructive catalogue action.

    Called once, after the commands are registered, so that the command modules stay free of it.

    Args:
        app: The shared Typer application.

    Returns:
        The ids of the commands guarded, in registration order.
    """
    guarded: list[str] = []
    for info in app.registered_commands:
        if info.callback is None or getattr(info.callback, "__write_hold__", False):
            continue
        name = info.name or info.callback.__name__.replace("_", "-")
        action = GUARDED.get(name)
        if action is None:
            continue
        info.callback = _guarded(action, info.callback)
        guarded.append(name)
    return guarded
