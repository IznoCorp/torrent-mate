"""Opening and closing a store writes no log line.

A supervisor opens the acquisition store several times a minute and every command after it, so a line
per opening and per closing was most of what an ordinary day wrote to the logs, and pushed the errors
out of the lines the health check reads.
"""

from __future__ import annotations

from pathlib import Path

from structlog.testing import capture_logs

from personalscraper.acquire.store import build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.indexer.ownership import IndexerOwnershipChecker


def test_the_acquire_store_opens_and_closes_without_a_line(tmp_path: Path) -> None:
    """A store that opened its connection and closed it says nothing."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    store._ensure_open()
    store.close()

    with capture_logs() as logs:
        again = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        again._ensure_open()
        again.close()

    assert [line["event"] for line in logs if line["event"].startswith("acquire.store.")] == []


def test_the_ownership_checker_opens_and_closes_without_a_line(tmp_path: Path) -> None:
    """A checker that opened its connection and closed it says nothing."""
    checker = IndexerOwnershipChecker(tmp_path / "library.db")

    with capture_logs() as logs:
        checker._ensure_open()
        checker.close()

    assert [line["event"] for line in logs if line["event"].startswith("indexer.ownership.")] == []
