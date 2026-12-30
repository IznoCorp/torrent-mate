"""What a filing adds, read by the dispatch before its intent row and its transfer (row 820).

``ItemDispatched.adds_media`` counts the episodes the filing puts in the library: a replace counts none,
the episodes a later choice holds aside are never filed by the merge, and a reading that fails costs neither
the filing nor its journal. The show below is invented.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.tunnels.model import FilingUnit
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event
from personalscraper.dispatch import _item
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.indexer.destructive_journal import INTENT_PREFIX
from tests.dispatch.test_dispatch_item import _FakeTransfer, _spec
from tests.dispatch.test_filing_precedence import (  # noqa: F401 — fixtures
    _SEASON,
    _SHOW,
    _dispatch,
    _folder,
    _in_place,
    _Journal,
    _on_disk,
    _precedence,
    _rsync_available,
    config,
    disk,
)

_NAME = "Harbour Lights (2022)"


def _dispatched(events: list[Event]) -> ItemDispatched:
    """The one filing the bus carried.

    Args:
        events: Every event of the bus.

    Returns:
        The ``ItemDispatched``.
    """
    [event] = [event for event in events if isinstance(event, ItemDispatched)]
    return event


def test_a_replace_adds_nothing_whatever_its_folders_hold(tmp_path: Path) -> None:
    """A replace adds nothing, even when the staged copy holds an episode missing from the library's folder."""
    staged = _folder(tmp_path / "staging", _NAME, {f"{_SEASON}/Harbour S01E01.mkv": b"new"})
    in_place = _folder(tmp_path / "library", _NAME, {"film.mkv": b"old"})

    assert (
        _item._what_arrives(
            _spec(existing_action="replaced", transfer_fn=_FakeTransfer(success=True, destroyed=True)), staged, in_place
        )
        == (False, ())
    )
    # The same folders merged do add the episode: the replace alone answers False.
    assert (
        _item._what_arrives(
            _spec(existing_action="merged", transfer_fn=_FakeTransfer(success=True, destroyed=True)), staged, in_place
        )
        == (True, ((1, 1),))
    )


def test_the_episodes_a_later_choice_holds_are_not_an_arrival(config: Config, disk: Path, tmp_path: Path) -> None:
    """Staged episodes 1 and 2, episode 2 held by a later choice, the library holding episode 1: nothing arrives."""
    _on_disk(config, disk, CID.TV_SHOWS, _NAME, {"tvshow.nfo": b"<tvshow/>", f"{_SEASON}/Harbour S01E01.mkv": b"e1"})
    source = _folder(
        tmp_path / "staging",
        _NAME,
        {
            "tvshow.nfo": b"<tvshow/>",
            f"{_SEASON}/Harbour S01E01.mkv": b"pack-e1",
            f"{_SEASON}/Harbour S01E02.mkv": b"pack-e2",
        },
    )
    newer_e2 = _in_place(FilingUnit(_SHOW, 1, 2), "Harbour.S01E02.2160p", chosen_at=200)
    events: list[Event] = []

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, newer_e2), events=events)

    assert result.action == "merged"
    assert result.kept_newer == ((1, 2),)
    assert _dispatched(events).adds_media is False


def test_a_reading_that_raises_costs_neither_the_filing_nor_its_journal(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library folder's episodes cannot be parsed: the show is still filed and counted as an arrival.

    The journal holds the intent row and the row closing it, nothing left open.
    """
    in_place = _on_disk(
        config, disk, CID.TV_SHOWS, _NAME, {"tvshow.nfo": b"<tvshow/>", f"{_SEASON}/Harbour S01E01.mkv": b"old-e1"}
    )
    source = _folder(
        tmp_path / "staging",
        _NAME,
        {
            "tvshow.nfo": b"<tvshow/>",
            f"{_SEASON}/Harbour S01E01.mkv": b"new-e1",
            f"{_SEASON}/Harbour S01E02.mkv": b"new-e2",
        },
    )
    episodes_of = _item._episodes_of

    def unparsable_library(show: Path) -> tuple[tuple[int, int], ...]:
        """Read the staged show; fail on the library's folder, as an unparsable name would.

        Args:
            show: The show folder.

        Returns:
            Its episodes, the staged show's only.

        Raises:
            ValueError: On the library's folder.
        """
        if show == in_place:
            raise ValueError("an episode name nothing parses")
        return episodes_of(show)

    monkeypatch.setattr(_item, "_episodes_of", unparsable_library)
    journal = _Journal()
    events: list[Event] = []

    result = _dispatch(config, source, CID.TV_SHOWS, None, events=events, destruction=journal)

    assert result.action == "merged"
    assert (in_place / _SEASON / "Harbour S01E02.mkv").read_bytes() == b"new-e2"
    assert _dispatched(events).adds_media is True
    rows = [detail for _op, path, detail, _existed in journal.rows if path == str(in_place)]
    assert len(rows) == 2
    assert rows[0] is not None and rows[0].startswith(INTENT_PREFIX)
    assert rows[1] is None or not rows[1].startswith(INTENT_PREFIX)
