"""Closing several things in order, each one whatever the others raise."""

from __future__ import annotations

from collections.abc import Callable

from personalscraper.logger import get_logger

__all__ = ["close_each"]

log = get_logger("core.closing")


def close_each(*closings: Callable[[], object]) -> None:
    """Run every closing, in order, then let the first error leave.

    A stop (Ctrl-C, an exit) that comes during one closing skips none of the next.

    Args:
        *closings: What to run.

    Raises:
        BaseException: The first one a closing raised; the later ones are logged.
    """
    first: BaseException | None = None
    for closing in closings:
        try:
            closing()
        except BaseException as exc:  # noqa: BLE001 — a stop too: it leaves below, once the rest is closed
            if first is None:
                first = exc
            else:
                log.warning("closing_failed_after_another", error=repr(exc), exc_info=True)
    if first is not None:
        raise first
