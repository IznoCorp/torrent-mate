"""Post-dispatch Plex match alignment: a dispatched film ends on its own tmdb id.

The bug this closes (2026-12-12): the Plex Movie agent does not read the
``tmdbid`` of the ``.plexmatch`` the scraper writes next to a film. Plex's own
auto-match, measured on the live server with the file still in the folder, picked
another 2026 film that shares the title and year, and nothing after the dispatch
compared Plex's guid with the folder's id: ``plex.refresh_triggered`` was the last
word.

What these tests pin, through the subscriber the dispatch really wires:

- a refreshed film whose Plex tmdb guid differs from the folder's ``.plexmatch``
  is re-matched to the folder's id (the match PUT carries the single candidate
  the id resolves to);
- a film Plex already matched correctly is read, judged aligned, and never written;
- an id Plex resolves to no single candidate is never guessed: a warning names the
  folder and the expected id, so the miss is never silent;
- the poll for a film Plex has not listed yet is bounded, and ends in a warning;
- a refresh Plex refused asks nothing more of it;
- a folder whose ``.plexmatch`` is not a movie's (a show: ``tvdbid``) is left alone;
- ``close()`` waits for the work in flight, within a budget, and names every
  alignment it had to abandon.
"""

from __future__ import annotations

import io
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import pytest
from rich.console import Console

import personalscraper.subscribers.plex as plex_subscriber_module
from personalscraper.api.plex import PlexItem, PlexMatchCandidate, PlexSection
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.maintenance.plex_guard import (
    STATE_NO_CANDIDATE,
    STATE_NOT_FOUND,
    Filing,
    PlexGuardFinding,
    align_dispatched_movie,
)
from personalscraper.subscribers.plex import PlexSubscriber

_EXPECTED_TMDB = "1368337"
_WRONG_ITEM_GUIDS = ["imdb://tt12345678", "tmdb://9999999"]
_RIGHT_ITEM_GUIDS = ["imdb://tt33764258", f"tmdb://{_EXPECTED_TMDB}"]
_CANDIDATE = PlexMatchCandidate("plex://movie/670cb74204e43056959bd4b3", "The Odyssey", 2026)
_MOVIE_PLEXMATCH = f"title: The Odyssey\ntmdbid: {_EXPECTED_TMDB}\n"
_DECOY = PlexItem("1", "Another film", [], ["/Volumes/Disk1/medias/films/Another (2020)/Another.mkv"], [])


class _FakePlex:
    """A Plex that holds one film and records every call made to it.

    The match PUT flips the film's guids to the right ones, as the live server
    does, so the guard's verification re-read sees the repaired item.

    Args:
        folder: The dispatched film folder.
        guids: The guids Plex reports for the film.
        candidates: What the tmdb id resolves to.
        listed_from_read: The 1-based listing read from which the film appears
            (before that Plex lists only a decoy, like a scan still running).
        refresh_ok: What ``refresh`` answers.
        gate: When set, the section listing blocks on it (a Plex that is slow).
        added_at: When the film entered Plex's library.
        own_guid: The film's own guid.
    """

    def __init__(
        self,
        folder: Path,
        guids: list[str],
        candidates: list[PlexMatchCandidate],
        *,
        listed_from_read: int = 1,
        refresh_ok: bool = True,
        gate: threading.Event | None = None,
        added_at: int | None = None,
        own_guid: str = "",
    ) -> None:
        self._folder = folder
        self._guids = list(guids)
        self._candidates = candidates
        self._listed_from_read = listed_from_read
        self._refresh_ok = refresh_ok
        self._gate = gate
        self._added_at = added_at
        self._own_guid = own_guid
        self._section = PlexSection("4", "Films", [str(folder.parent)])
        self.matched: list[tuple[str, PlexMatchCandidate]] = []
        self.calls: list[str] = []
        self.listing_reads = 0

    def refresh(self, target: Path) -> bool:
        """Answer the configured refresh outcome."""
        self.calls.append("refresh")
        return self._refresh_ok

    def read_again(self, folder: Path) -> bool:
        """Record that the folder's images were asked to be read again."""
        self.calls.append("read_again")
        return True

    def sections(self) -> list[PlexSection]:
        """Return the one library section."""
        self.calls.append("sections")
        return [self._section]

    def section_for(self, target: Path) -> PlexSection | None:
        """Resolve every path to the one section."""
        return self._section

    def section_items(self, section: PlexSection) -> list[PlexItem]:
        """List the section the way Plex does: paths, no guids; the film once scanned."""
        self.calls.append("section_items")
        self.listing_reads += 1
        if self._gate is not None:
            self._gate.wait(timeout=30)
        if self.listing_reads < self._listed_from_read:
            return [_DECOY]
        return [_DECOY, PlexItem("217163", "Odyssey", [], [str(self._folder / "The Odyssey.mkv")], [])]

    def item(self, rating_key: str) -> PlexItem | None:
        """Read the film with its provider guids."""
        self.calls.append("item")
        return PlexItem(
            rating_key,
            "Odyssey",
            list(self._guids),
            [str(self._folder / "The Odyssey.mkv")],
            [],
            own_guid=self._own_guid,
            added_at=self._added_at,
        )

    def matches(self, rating_key: str, hint: str) -> tuple[bool, list[PlexMatchCandidate]]:
        """Resolve the id hint to the configured candidates."""
        self.calls.append("matches")
        assert hint == f"tmdb-{_EXPECTED_TMDB}"
        return True, list(self._candidates)

    def match(self, rating_key: str, candidate: PlexMatchCandidate) -> bool:
        """Apply the candidate: the film then carries the right guids."""
        self.calls.append("match")
        self.matched.append((rating_key, candidate))
        self._guids = list(_RIGHT_ITEM_GUIDS)
        return True


def _film_folder(tmp_path: Path, plexmatch: str) -> Path:
    """Build a dispatched film folder holding the given ``.plexmatch``."""
    folder = tmp_path / "films" / "The Odyssey (2026)"
    folder.mkdir(parents=True)
    (folder / "The Odyssey.mkv").write_bytes(b"")
    (folder / ".plexmatch").write_text(plexmatch, encoding="utf-8")
    return folder


def _emit(bus: EventBus, folder: Path, action: Literal["moved", "replaced"] = "moved") -> None:
    """Emit one ItemDispatched for the folder."""
    bus.emit(
        ItemDispatched(
            source="dispatch",
            item="The Odyssey (2026)",
            target_disk=folder.parent.parent,
            category_id="movies",
            action=action,
            target_path=folder,
        )
    )


def _none_confirmed(folder: Path, finding: PlexGuardFinding) -> bool:
    """No match was confirmed by a person."""
    return False


_FILING = Filing(0, _none_confirmed)


def _dispatch(
    client: _FakePlex,
    folder: Path,
    action: Literal["moved", "replaced"] = "moved",
    confirmed: Callable[[Path, PlexGuardFinding], bool] = _none_confirmed,
) -> PlexSubscriber:
    """Emit through a real subscriber, then close it: ``close()`` alone waits for the work."""
    bus = EventBus()
    subscriber = PlexSubscriber(bus, client, confirmed)  # type: ignore[arg-type]
    _emit(bus, folder, action)
    subscriber.close()
    return subscriber


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    """The structlog event dicts of one event name, read from caplog.

    The project bridges structlog to stdlib logging, and ``personalscraper.logger``
    caches each module's logger on first use: ``structlog.testing.capture_logs``
    swaps the processors of the CONFIGURATION, so it misses a logger another test
    already used in the same worker. caplog reads the stdlib record, whatever the
    order of the suite.
    """
    return [record.msg for record in caplog.records if isinstance(record.msg, dict) and record.msg.get("event") == name]


def test_a_wrongly_matched_film_is_rematched_to_the_folders_tmdb_id(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Plex holds another film's guid after the refresh: the folder's id is applied."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    assert client.matched == [("217163", _CANDIDATE)]
    assert [entry["state"] for entry in _events(caplog, "plex.match_aligned")] == ["repaired"]


def test_a_correctly_matched_film_is_judged_aligned_and_never_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The right guid is already there: the film is read, judged aligned, and no match is asked or sent."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _RIGHT_ITEM_GUIDS, [_CANDIDATE])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    aligned = _events(caplog, "plex.match_aligned")
    assert len(aligned) == 1
    assert aligned[0]["state"] == "aligned"
    assert aligned[0]["tmdb_id"] == _EXPECTED_TMDB
    assert aligned[0]["path"] == str(folder)
    assert "item" in client.calls
    assert "matches" not in client.calls
    assert client.matched == []


def test_two_candidates_are_never_guessed_and_are_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Two candidates for the id: no PUT, and a warning names the folder and the id."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    other = PlexMatchCandidate("plex://movie/69bde5ccc8191f11d8e079b5", "The Odyssey, a toy story", 2026)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE, other])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    assert client.matched == []
    warnings = _events(caplog, "plex.match_not_aligned")
    assert len(warnings) == 1
    assert warnings[0]["level"] == "warning"
    assert warnings[0]["path"] == str(folder)
    assert warnings[0]["tmdb_id"] == _EXPECTED_TMDB
    assert warnings[0]["state"] == "ambiguous"


def test_an_id_plex_resolves_to_nothing_is_never_guessed_and_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """No candidate for the id: no PUT, and a warning with the ``no_candidate`` state."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    assert client.matched == []
    warnings = _events(caplog, "plex.match_not_aligned")
    assert [(entry["path"], entry["tmdb_id"], entry["state"]) for entry in warnings] == [
        (str(folder), _EXPECTED_TMDB, STATE_NO_CANDIDATE)
    ]


def test_plex_reads_the_images_of_a_medium_filed_again(tmp_path: Path) -> None:
    """A scan reads no image of a film Plex already knows: it went on showing the former poster (dev, 2026-12-29)."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _RIGHT_ITEM_GUIDS, [_CANDIDATE])

    _dispatch(client, folder)

    assert client.calls[-1] == "read_again"


def test_a_refused_refresh_asks_nothing_more_of_plex(tmp_path: Path) -> None:
    """The refresh answered False: the alignment is not attempted."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], refresh_ok=False)

    _dispatch(client, folder)

    assert client.calls == ["refresh"]


@pytest.mark.parametrize("plexmatch", ["title: Some Show\ntvdbid: 273181\n", "title: X\n", ""])
def test_a_folder_that_is_not_a_movie_hint_is_never_aligned(tmp_path: Path, plexmatch: str) -> None:
    """A show's ``.plexmatch`` (or none worth reading) asks nothing of Plex beyond the scan and its images."""
    folder = _film_folder(tmp_path, plexmatch)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE])

    _dispatch(client, folder)

    assert client.calls == ["refresh", "read_again"]


# ---------------------------------------------------------------------------
# The bounded poll for a film Plex has not listed yet
# ---------------------------------------------------------------------------


def test_the_poll_reads_until_the_film_is_listed_and_sleeps_between_reads(tmp_path: Path) -> None:
    """Listed from the 3rd read: three reads, two sleeps, then the re-match."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], listed_from_read=3)
    sleeps: list[float] = []

    finding = align_dispatched_movie(client, folder, _FILING, attempts=8, delay=5.0, sleep=sleeps.append)  # type: ignore[arg-type]

    assert finding is not None and finding.state == "repaired"
    assert client.listing_reads == 3
    assert sleeps == [5.0, 5.0]
    assert client.matched == [("217163", _CANDIDATE)]


def test_the_poll_is_bounded_and_ends_in_a_not_found_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A film Plex never lists: exactly ``attempts`` reads, ``attempts - 1`` sleeps, one warning."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], listed_from_read=10_000)
    sleeps: list[float] = []

    with caplog.at_level(logging.INFO):
        finding = align_dispatched_movie(client, folder, _FILING, attempts=4, delay=2.0, sleep=sleeps.append)  # type: ignore[arg-type]

    assert finding is not None and finding.state == STATE_NOT_FOUND
    assert client.listing_reads == 4
    assert sleeps == [2.0, 2.0, 2.0]
    assert client.matched == []
    warnings = _events(caplog, "plex.match_not_aligned")
    assert [(entry["path"], entry["tmdb_id"], entry["state"]) for entry in warnings] == [
        (str(folder), _EXPECTED_TMDB, STATE_NOT_FOUND)
    ]


# ---------------------------------------------------------------------------
# close(): waits for the work in flight, within a budget, and names what it abandons
# ---------------------------------------------------------------------------


def test_close_waits_for_an_alignment_still_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plex answers 0.3 s after the dispatch: when ``close()`` returns the film is already re-matched."""
    monkeypatch.setattr(plex_subscriber_module, "_CLOSE_JOIN_SECONDS", 10.0)
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    gate = threading.Event()
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], gate=gate)
    threading.Timer(0.3, gate.set).start()

    _dispatch(client, folder)

    assert client.matched == [("217163", _CANDIDATE)]


def test_close_gives_up_within_its_budget_and_names_the_unfinished_alignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A Plex that never answers: ``close()`` waits its budget, returns, and logs the folder and the id."""
    monkeypatch.setattr(plex_subscriber_module, "_CLOSE_JOIN_SECONDS", 0.4)
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    gate = threading.Event()
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], gate=gate)
    try:
        with caplog.at_level(logging.INFO):
            started = time.monotonic()
            _dispatch(client, folder)
            elapsed = time.monotonic() - started
            matched_at_close = list(client.matched)
    finally:
        gate.set()
        for thread in threading.enumerate():
            if thread.name == "plex-refresh":
                thread.join(timeout=10)

    assert 0.35 <= elapsed < 5.0
    unfinished = _events(caplog, "plex.match_alignment_unfinished")
    assert [(entry["path"], entry["tmdb_id"]) for entry in unfinished] == [(str(folder), _EXPECTED_TMDB)]
    assert matched_at_close == []


# ---------------------------------------------------------------------------
# A match a person may have made is never overwritten
# ---------------------------------------------------------------------------


def test_a_film_that_was_in_plex_before_the_filing_keeps_its_match_and_the_command_says_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Plex does not say whether its match was made by hand: nothing is sent, and the command names it."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], added_at=1000)

    with caplog.at_level(logging.INFO):
        subscriber = _dispatch(client, folder, "replaced")

    assert client.matched == []
    assert [entry["state"] for entry in _events(caplog, "plex.match_not_aligned")] == ["kept"]
    printed = io.StringIO()
    plex_subscriber_module.print_left_matches(subscriber, Console(file=printed, width=400))
    assert folder.name in printed.getvalue() and "Odyssey" in printed.getvalue()


def test_a_film_deleted_then_filed_again_keeps_the_match_plex_brings_back(tmp_path: Path) -> None:
    """A new folder proves nothing of the item: Plex gives back the one of before, with its date."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], added_at=1000)

    assert _dispatch(client, folder).left == [(folder, "Odyssey")]
    assert client.matched == []


@pytest.mark.parametrize("dated", ["now", "file"])
def test_a_film_the_filing_brought_is_put_right(tmp_path: Path, dated: str) -> None:
    """Dated by its scan or by its file, which kept the date of its download."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    os.utime(folder / "The Odyssey.mkv", (1000, 1000))
    added = 1000 if dated == "file" else int(time.time()) + 5
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE], added_at=added)

    assert _dispatch(client, folder).left == []
    assert client.matched == [("217163", _CANDIDATE)]


def test_an_older_film_plex_matched_to_nothing_is_put_right(tmp_path: Path) -> None:
    """No match stands on it: none is lost."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, [], [_CANDIDATE], added_at=1000, own_guid="local://217163")

    _dispatch(client, folder, "replaced")

    assert client.matched == [("217163", _CANDIDATE)]


def test_an_older_film_under_its_own_medium_with_no_provider_id_is_aligned(tmp_path: Path) -> None:
    """Plex numbers some media by its own guid alone: that is the medium held, nothing to say nor to send."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, [], [_CANDIDATE], added_at=1000, own_guid=_CANDIDATE.guid)

    assert _dispatch(client, folder, "replaced").left == []
    assert client.matched == []


def test_a_match_a_person_confirmed_stands_and_is_not_said_again(tmp_path: Path) -> None:
    """Confirmed for this folder: neither another match, nor a word, even on an item just brought."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE])

    assert _dispatch(client, folder, confirmed=lambda asked, _finding: asked == folder).left == []
    assert client.matched == []


def test_nothing_is_sent_when_the_confirmed_matches_cannot_be_read(tmp_path: Path) -> None:
    """An unread answer is no leave to replace a match, and never fails the dispatch."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE])

    def _unread(_folder: Path, _finding: PlexGuardFinding) -> bool:
        raise sqlite3.OperationalError("database is locked")

    _dispatch(client, folder, confirmed=_unread)

    assert client.matched == []
