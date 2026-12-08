"""The carried write of an ingested torrent: its date kept, never an overwrite."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.staging.carried import carry_ingested
from personalscraper.core.carried import CarriedAnswer
from personalscraper.ingest.tracker import IngestTracker, TrackerUnwritable

HASH = "d" * 40
DATE = "2025-03-04T05:06:07.123456"


def _carry(path: Path, info_hash: str = HASH, **changes: str | None) -> CarriedAnswer:
    """Carry one invented ingestion.

    Args:
        path: The tracker's file.
        info_hash: The torrent.
        **changes: Facts replaced.

    Returns:
        The answer.
    """
    facts: dict[str, str | None] = {"name": "Invented.2020.1080p", "action": "copied", "date": DATE}
    facts.update(changes)
    return carry_ingested(path, info_hash, **facts)  # type: ignore[arg-type]


def test_a_carried_torrent_keeps_its_date(tmp_path: Path) -> None:
    """The entry is written with the date given, and the torrent reads ingested."""
    path = tmp_path / "ingested_torrents.json"

    assert _carry(path, dest_path="/staging/097/Invented") is CarriedAnswer.CARRIED
    assert IngestTracker(path).get_entry(HASH) == {
        "name": "Invented.2020.1080p",
        "action": "copied",
        "date": DATE,
        "dest_path": "/staging/097/Invented",
    }


def test_a_torrent_carried_twice_is_already_there(tmp_path: Path) -> None:
    """A second run leaves the file byte for byte."""
    path = tmp_path / "ingested_torrents.json"
    _carry(path)
    before = path.read_bytes()

    assert _carry(path) is CarriedAnswer.ALREADY_THERE
    assert path.read_bytes() == before


def test_an_entry_v1_wrote_differs_and_is_left(tmp_path: Path) -> None:
    """What v1 recorded for the hash is kept."""
    path = tmp_path / "ingested_torrents.json"
    IngestTracker(path).mark_ingested(HASH, "Invented.2020.1080p", "moved")
    before = path.read_bytes()

    assert _carry(path) is CarriedAnswer.DIFFERS
    assert path.read_bytes() == before


def test_the_other_entries_are_kept(tmp_path: Path) -> None:
    """A carried write adds one entry to what the file holds."""
    path = tmp_path / "ingested_torrents.json"
    IngestTracker(path).mark_ingested("e" * 40, "Other", "moved")

    _carry(path)

    assert set(json.loads(path.read_text(encoding="utf-8"))) == {HASH, "e" * 40}


def test_an_unreadable_file_is_not_written_over(tmp_path: Path) -> None:
    """A corrupted file would be replaced by the one entry: the carried write raises instead."""
    path = tmp_path / "ingested_torrents.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(TrackerUnwritable):
        _carry(path)

    assert path.read_text(encoding="utf-8") == "{not json"


@pytest.mark.parametrize(
    ("info_hash", "changes", "field"),
    [(" ", {}, "infoHash"), (HASH, {"date": "yesterday"}, "date")],
)
def test_a_torrent_the_api_would_refuse_is_refused(
    tmp_path: Path, info_hash: str, changes: dict[str, str], field: str
) -> None:
    """A blank hash or a date that is none: nothing is written."""
    path = tmp_path / "ingested_torrents.json"

    with pytest.raises(AppRefusal) as refused:
        _carry(path, info_hash, **changes)

    assert refused.value.code is RefusalCode.REQUEST_INVALID
    assert refused.value.params["fields"] == [field]
    assert not path.exists()
