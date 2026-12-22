"""The stdlib logging handlers do not outlive the test that configured them.

The two tests are a pair, in file order: the first calls ``configure_logging`` with its own logs
folder, as ``tests/test_logger_cli.py`` does, the second reads the handlers the next test of the
worker would write through.
"""

from __future__ import annotations

import logging
from pathlib import Path

import personalscraper.logger as logger_mod

#: The log file of the pair's first test, which the second must not find on the root logger.
_LEAKED: list[Path] = []


def test_a_test_configures_logging_into_its_own_folder(tmp_path, monkeypatch):
    """The first of the pair: ``configure_logging`` puts a file handler on the test's folder."""
    monkeypatch.setattr(logger_mod, "LOGS_DIR", tmp_path / "logs")
    logger_mod.configure_logging(verbose=False, quiet=True)
    _LEAKED.append(tmp_path / "logs" / "personalscraper.json")

    files = [Path(h.baseFilename) for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)]
    assert _LEAKED[0] in files


def test_the_next_test_finds_no_handler_on_the_folder_of_the_test_before():
    """The second of the pair: the handler of the test before it was removed and the session's is back."""
    files = [Path(h.baseFilename) for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)]

    assert _LEAKED and _LEAKED[0] not in files
    assert files, "the session's own file handler is back"
