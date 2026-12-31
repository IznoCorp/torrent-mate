"""Shared Typer application instances for the PersonalScraper CLI."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import typer
from typer.core import TyperGroup

from personalscraper.cli_telemetry import cli_telemetry
from personalscraper.i18n import t


class _Commands(TyperGroup):
    """The commands, each ending on words where it fails for a reason the index knows."""

    def invoke(self, ctx: Any) -> Any:
        """Run the command asked: a damaged base or an unknown disk is said, on code 1, and never crashes.

        Any other exception goes through: it is a fault of the code, and its traceback says where.

        Args:
            ctx: The invocation.

        Returns:
            What the command returned.

        Raises:
            typer.Exit: On code 1, once the failure is said.
        """
        try:
            return super().invoke(ctx)
        except Exception as exc:
            # Loaded on a failure alone: the index's modules cost every command its start.
            from personalscraper.indexer.failures import IndexerFailure, failure_of, failure_words  # noqa: PLC0415

            if failure_of(exc)[0] is IndexerFailure.UNEXPECTED:
                raise
            typer.echo(failure_words(exc), err=True)
            raise typer.Exit(1) from exc


app = typer.Typer(
    cls=_Commands, help=t("cli_core.app.help"), invoke_without_command=True, pretty_exceptions_enable=False
)
config_app = typer.Typer(help=t("cli_core.app.config_help"))


def command_with_telemetry(
    name: str | None = None,
    **typer_command_kwargs: Any,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Combine ``@app.command(name)`` + ``@cli_telemetry(name)`` into a single decorator.

    The decorator wraps the function with ``@cli_telemetry`` first (so it
    sits between ``@app.command`` and ``@handle_cli_errors`` per the
    contract in ``cli_telemetry.py``), then registers it with Typer.

    Args:
        name: Public CLI command name (e.g. ``"torrents-list"``). If
            omitted, defaults to the wrapped function's ``__name__``
            (Typer's own default).
        **typer_command_kwargs: Additional kwargs forwarded to
            ``@app.command`` (e.g. ``help=`` for richer help text).

    Returns:
        A decorator that applies both ``@cli_telemetry(cmd_name)`` and
        ``@app.command(name, **kwargs)`` to the wrapped function.

    Example::

        @command_with_telemetry("torrents-list")
        @handle_cli_errors
        def torrents_list(ctx: typer.Context) -> None:
            ...
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        cmd_name = name if name is not None else fn.__name__
        telemetry_wrapped = cli_telemetry(cmd_name)(fn)
        return app.command(name, **typer_command_kwargs)(telemetry_wrapped)

    return decorator


__all__ = ["app", "config_app", "command_with_telemetry"]
