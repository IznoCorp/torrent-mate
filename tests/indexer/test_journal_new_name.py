"""The new name a move's journal line says, read from its row."""

from __future__ import annotations

import pytest

from personalscraper.indexer.destructive_journal import OP_DELETE, OP_MOVE, renamed_to

_OLD, _NEW = "tv/Orbit/Saison 01/S01E12 - Old, and so.mkv", "tv/Orbit/Saison 01/S01E05 - New, and so.mkv"
_SUBTITLE = "tv/Orbit/Saison 01/S01E05 - New, and so.fr.srt"
_LABEL = f"{_OLD} -> {_NEW}"


@pytest.mark.parametrize(
    ("op", "detail", "named"),
    [
        (OP_MOVE, _LABEL, True),
        (OP_MOVE, f"library-rescrape: /d/{_OLD} -> /d/{_NEW}", True),
        (OP_MOVE, f"partial: {_NEW}, {_SUBTITLE} left; {_LABEL}", True),
        (OP_MOVE, f"partial: {_SUBTITLE} left; {_LABEL}", False),
        (OP_MOVE, f"intent: {_LABEL} [wrote x ab]", False),
        (OP_MOVE, f"unknown: {_LABEL}", False),
        (OP_MOVE, f"failed: {_LABEL}", False),
        (OP_MOVE, None, False),
        (OP_DELETE, _LABEL, False),
    ],
    ids=["whole", "rescrape", "video-left", "video-back", "begun", "unknown", "failed", "silent", "delete"],
)
def test_a_line_says_the_new_name_only_of_a_file_that_bears_it(op: str, detail: str | None, named: bool) -> None:
    """An act that put the video back read « renamed: old becomes new » over a file still under its old name."""
    assert renamed_to(op, f"/d/{_OLD}", detail) == ("S01E05 - New, and so.mkv" if named else None)
