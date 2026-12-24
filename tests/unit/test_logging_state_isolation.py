"""The stdlib logging handlers do not outlive the test that configured them.

One test and a module-scoped fixture. The test calls ``configure_logging`` with its own logs folder, as
``tests/test_logger_cli.py`` does. The fixture, of a wider scope than the restore of ``tests/conftest.py``,
is set up before it and torn down after it: its teardown reads the handlers the next test of the worker
would write through. Both run in one worker whatever the run's distribution — as a pair of tests they
did not: pytest-xdist may deal two tests of a file to two workers, and the second then had nothing to read.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

import personalscraper.logger as logger_mod


def _file_handlers() -> list[Path]:
    """List the files the root logger's file handlers write to.

    Returns:
        The path of each file handler on the root logger.
    """
    return [Path(h.baseFilename) for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)]


@pytest.fixture(scope="module")
def read_after_the_restore() -> Iterator[list[Path]]:
    """Read the root logger once the test's own fixtures are torn down.

    Yields:
        The list the test puts its log file in.
    """
    configured: list[Path] = []
    yield configured
    files = _file_handlers()

    assert configured, "the test configured logging into its folder"
    assert configured[0] not in files, "the handler of the test was removed"
    assert files, "the session's own file handler is back"


def test_a_test_configures_logging_into_its_own_folder(tmp_path, monkeypatch, read_after_the_restore):
    """``configure_logging`` puts a file handler on the test's folder; the fixture reads what is left of it."""
    monkeypatch.setattr(logger_mod, "LOGS_DIR", tmp_path / "logs")
    logger_mod.configure_logging(verbose=False, quiet=True)
    read_after_the_restore.append(tmp_path / "logs" / "personalscraper.json")

    assert read_after_the_restore[0] in _file_handlers()
