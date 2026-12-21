"""Tests for personalscraper.logger — structured logging and log cleanup."""

import json
import logging
import time

import pytest

from personalscraper.logger import cleanup_old_logs, configure_logging, get_logger


def test_configure_logging_creates_logs_dir(tmp_path, monkeypatch):
    """configure_logging creates the logs/ directory if it doesn't exist."""
    import personalscraper.logger as logger_mod

    monkeypatch.setattr(logger_mod, "LOGS_DIR", tmp_path / "logs")
    configure_logging()
    assert (tmp_path / "logs").exists()


def test_log_writes_json_file(tmp_path, monkeypatch):
    """Logging writes valid JSON Lines to the log file."""
    import personalscraper.logger as logger_mod

    logs_dir = tmp_path / "logs"
    monkeypatch.setattr(logger_mod, "LOGS_DIR", logs_dir)
    configure_logging()
    log = get_logger("test")
    log.info("test_event", key="value")

    log_file = logs_dir / "personalscraper.json"
    assert log_file.exists()
    line = log_file.read_text().strip().split("\n")[-1]
    data = json.loads(line)
    assert data["event"] == "test_event"
    assert data["key"] == "value"
    assert "timestamp" in data
    assert data["level"] == "info"


def test_configure_logging_silences_enzyme_error_noise(tmp_path, monkeypatch):
    """Enzyme's mislabeled logger.error() calls must not reach personalscraper.json.

    Regression: enzyme's EBML parser calls ``logger.error()`` for a benign,
    expected condition (an unrecognised/vendor EBML element id while parsing
    an MKV — parsing continues normally). Left unsilenced, this floods the
    JSON log with level="error" lines that health-check's log scanner treats
    as real anomalies, triggering false-positive alerts during library scans.
    """
    import personalscraper.logger as logger_mod

    logs_dir = tmp_path / "logs"
    monkeypatch.setattr(logger_mod, "LOGS_DIR", logs_dir)
    configure_logging()

    logging.getLogger("enzyme").error("Element with id 0x22b59d is not in the specs")

    log_file = logs_dir / "personalscraper.json"
    assert log_file.exists()
    lines = log_file.read_text().strip().split("\n")
    assert not any("is not in the specs" in line for line in lines), (
        f"enzyme's error-level noise leaked into the log: {lines}"
    )


@pytest.mark.parametrize("verbose", [False, True])
# uvicorn hands websockets its own ``uvicorn.error`` logger, so the handshake trace is
# written there, not under ``websockets``: both names must stay out of the file.
@pytest.mark.parametrize("logger_name", ["websockets.server", "uvicorn.error"])
def test_configure_logging_keeps_websocket_handshakes_out_of_the_log(tmp_path, monkeypatch, verbose, logger_name):
    """The websockets library's handshake trace never reaches personalscraper.json.

    Regression: at DEBUG, ``websockets`` logs every handshake header, the
    ``tm_v1_session`` cookie included, as free text that ``redact_secrets``
    cannot see; every live session was written in clear to the log.
    """
    import personalscraper.logger as logger_mod

    logs_dir = tmp_path / "logs"
    monkeypatch.setattr(logger_mod, "LOGS_DIR", logs_dir)
    configure_logging(verbose=verbose)

    logging.getLogger(logger_name).debug("< cookie: tm_v1_session=not-a-real-value")

    log_file = logs_dir / "personalscraper.json"
    text = log_file.read_text() if log_file.exists() else ""
    assert "tm_v1_session" not in text, f"a handshake header leaked into the log: {text}"


def test_cleanup_old_logs_deletes_old_files(tmp_path):
    """cleanup_old_logs removes files older than retention_days."""
    old_file = tmp_path / "old.json"
    new_file = tmp_path / "new.json"
    old_file.write_text("old")
    new_file.write_text("new")

    # Make old_file appear 60 days old
    old_time = time.time() - (60 * 86400)
    import os

    os.utime(old_file, (old_time, old_time))

    deleted = cleanup_old_logs(tmp_path, retention_days=30)
    assert deleted == 1
    assert not old_file.exists()
    assert new_file.exists()


def test_cleanup_old_logs_empty_dir(tmp_path):
    """cleanup_old_logs handles an empty directory gracefully."""
    deleted = cleanup_old_logs(tmp_path, retention_days=30)
    assert deleted == 0


def test_cleanup_old_logs_missing_dir(tmp_path):
    """cleanup_old_logs handles a non-existent directory gracefully."""
    deleted = cleanup_old_logs(tmp_path / "nonexistent", retention_days=30)
    assert deleted == 0
