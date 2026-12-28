"""Test double: a record in which every sheet, image, hint and trailer is the application's own.

A test of WHAT a cleaning takes for a leftover, and not of whose the file is, hands this to it. Whose the file is has
its own tests, over the real record: ``tests/scraper/test_own_files_only.py``.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.written_files import WrittenFiles


class AllOurs(WrittenFiles):
    """A :class:`~personalscraper.written_files.WrittenFiles` that answers « the application wrote it » to all."""

    def __init__(self, app_db: Path | None = None) -> None:
        """Bind to no store.

        Args:
            app_db: Ignored: nothing is read.
        """
        super().__init__(None)

    def wrote(self, path: Path) -> bool:
        """Say every file is the application's.

        Args:
            path: The file.

        Returns:
            ``True``.
        """
        return True
