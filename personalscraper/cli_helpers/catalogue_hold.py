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
from typer.models import ArgumentInfo, OptionInfo

from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk
from personalscraper.app.maintenance.execution import _DRY_RUN_STYLE
from personalscraper.app.maintenance.registry import REGISTRY, MaintenanceAction
from personalscraper.cli_helpers import _resolve_category
from personalscraper.cli_helpers.write_hold import write_hold
from personalscraper.cli_state import state
from personalscraper.i18n import t

if TYPE_CHECKING:
    from rich.console import Console

    from personalscraper.conf.models.config import Config

#: The busy exit code of a ``library-*`` command: a busy exit, distinguishable from a real error (exit 1).
LIBRARY_BUSY_EXIT: Final = 3

#: The registry's actions the guard stands before: everything that may write, queueable or not.
GUARDED: Final[Mapping[str, MaintenanceAction]] = {entry.id: entry for entry in REGISTRY if entry.risk != "ro"} | {
    action.id: action.command for action in CATALOGUE.values() if action.risk is not ActionRisk.RO
}


#: The actions that only read until one of these flags is typed, by the parameters that make them write.
_WRITES_ONLY_WITH: Final = {"library-reconcile": ("enqueue_repairs", "clean_fk_orphans")}


def typed_for_real(action: MaintenanceAction, params: Mapping[str, Any]) -> bool:
    """Whether the command, typed with *params*, writes: the registry's dry-run style says which flag.

    Args:
        action: The registry's entry of the command.
        params: The command's parameters as Typer parsed them, by parameter name.

    Returns:
        ``False`` for a dry run and for a command that only reads; ``True`` for a real run, and for an action that
        has no dry run.
    """
    if action.dry_run != "supported":
        return True
    if params.get("dry_run") or params.get("read_only"):
        return False
    if action.id in _WRITES_ONLY_WITH:
        return any(params.get(flag) for flag in _WRITES_ONLY_WITH[action.id])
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
        if isinstance(value, list):
            # A repeated option travels as one comma-separated value, which its command splits.
            value = ",".join(value)
        if value is None or value is False or value == default:
            continue
        typed[option.name] = value
    return typed


#: The parameters that say whether the command writes: the queued request restates them itself (the runner
#: adds ``--apply``, and ``--fix`` for ``library-validate``), so they are carried whatever the registry lists.
_WRITING_FLAGS: Final = frozenset({"dry_run", "apply"})

#: The flags that turn a typed command into its trial: what the command is called with to validate its arguments.
_TRIAL_FLAGS: Final = {"dry_run": True, "apply": False, "fix": False}


def _uncarried(action: MaintenanceAction, callback: Callable[..., Any], params: Mapping[str, Any]) -> str | None:
    """The first typed flag a queued request would drop.

    A request carries the options the registry declares and nothing else, so a flag outside them (``--interactive``,
    ``--db``, ``--config``, the purge flags) typed beside a supervisor would be silently lost and the run would
    differ from what was asked.

    Args:
        action: The registry's entry of the command.
        callback: The command's function.
        params: The command's parameters as Typer parsed them.

    Returns:
        The flag's name without its dashes, or ``None`` when every typed parameter is carried.
    """
    declared = _option_params(callback)
    carried = _WRITING_FLAGS | {declared[option.name][0] for option in action.options if option.name in declared}
    if action.id == "library-validate":
        carried = carried | {"fix"}
    flags = {name: flag for flag, (name, _default) in declared.items()}
    for name, parameter in inspect.signature(callback).parameters.items():
        if name in carried or name not in params or name == "ctx":
            continue
        default = (
            parameter.default.default
            if isinstance(parameter.default, (OptionInfo, ArgumentInfo))
            else parameter.default
        )
        value = params[name]
        if isinstance(value, Enum):
            value = value.value
        if isinstance(default, Enum):
            default = default.value
        if value == default or (value in (None, False) and default in (None, False)):
            continue
        return flags.get(name, name.replace("_", "-"))
    return None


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
    dropped = _uncarried(action, callback, params)
    if dropped is not None:

        def refuse_flag() -> int:
            """Say which typed flag a request cannot carry, and end the command.

            Returns:
                ``1``.
            """
            # A command that writes only with ``--apply`` has no ``--dry-run``: its trial is the command without it.
            told = (
                t("cli_core.write_hold.refused_flag_apply", command=action.id, flag=dropped)
                if _DRY_RUN_STYLE.get(action.id) == "apply"
                else t("cli_core.write_hold.refused_flag", command=action.id, flag=dropped)
            )
            console.print("[red]" + told + "[/red]")
            return 1

        return refuse_flag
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


def _ruled_out(action: MaintenanceAction, callback: Callable[..., Any], params: Mapping[str, Any]) -> bool:
    """Whether a typed value is one the registry rules out (an enum option outside its values).

    Args:
        action: The registry's entry of the command.
        callback: The command's function.
        params: The command's parameters as Typer parsed them.

    Returns:
        ``True`` when one enum option holds a value outside its set; a list-valued option is read item by item.
    """
    declared = _option_params(callback)
    for option in action.options:
        if option.type != "enum" or not option.enum_values or option.name not in declared:
            continue
        value = params.get(declared[option.name][0])
        for item in value if isinstance(value, (list, tuple)) else [value]:
            item = item.value if isinstance(item, Enum) else item
            if item is not None and item not in option.enum_values:
                return True
    return False


def _refuse_invalid(
    action: MaintenanceAction, callback: Callable[..., Any], args: tuple[Any, ...], kwargs: Mapping[str, Any]
) -> None:
    """Let the command refuse its own argument before anything is claimed or queued.

    The guard is entered only for a real write: an argument the command refuses takes nothing (DESIGN § 2.5), where
    a claim would hold the lease for nothing and a queued request would fail in its child. A category the
    configuration does not know is refused here, as the command refuses it. A value the registry rules out is handed
    to the command as a dry run: it validates its arguments first and refuses with its own sentence, and nothing
    writes. Should it accept the value (the registry is the stricter), the real run goes on under the guard.

    Args:
        action: The registry's entry of the command.
        callback: The command's function.
        args: The command's positional arguments (the Typer context first).
        kwargs: The command's parameters as Typer parsed them.
    """
    ctx = args[0] if args else kwargs["ctx"]
    if kwargs.get("category") is not None:
        _resolve_category(ctx, kwargs["category"])
    if action.dry_run != "supported" or not _ruled_out(action, callback, kwargs):
        return
    probe = {**kwargs, **{name: value for name, value in _TRIAL_FLAGS.items() if name in kwargs}}
    callback(*args, **probe)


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
        _refuse_invalid(action, callback, args, kwargs)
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
