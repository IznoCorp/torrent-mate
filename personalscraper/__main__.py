"""Entry point for ``python -m personalscraper``.

Used by the Watcher daemon to spawn ``personalscraper run`` /
``personalscraper cross-seed`` as subprocesses (``sys.executable -m
personalscraper <command>``).

Importing ``personalscraper.cli`` triggers the side-effect registration
of all Typer commands (pipeline, cross-seed, library, …) onto the shared
``cli_app.app`` instance.  Importing ``cli_app`` alone would give an empty
Typer with no registered commands.

A command a maintenance worker starts takes ``pipeline.lock`` over before anything runs
(:func:`~personalscraper.lock.command_under_parent_lock`).
"""

from __future__ import annotations

import personalscraper.cli  # noqa: F401 — side-effect command registration
from personalscraper.cli_app import app
from personalscraper.lock import command_under_parent_lock

if __name__ == "__main__":
    with command_under_parent_lock():
        app()
