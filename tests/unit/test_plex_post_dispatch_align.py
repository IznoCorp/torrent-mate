"""Post-dispatch Plex match alignment — a dispatched film ends on its own tmdb id.

The bug this closes (L'Odyssée, 2026-12-12): the Plex Movie agent does not read
the ``tmdbid`` of the ``.plexmatch`` the scraper writes next to a film. Plex's
own auto-match — measured on the live server after the fact, with the file
still in the folder — picked « L'odyssée ( ou l'étonnante épopée d'un jouet) »
for « L'Odyssée (2026) » on title and year alone, and nothing after the
dispatch compared Plex's guid with the folder's id: ``plex.refresh_triggered``
was the last word.

What these tests pin, through the subscriber the dispatch really wires:

- a refreshed film whose Plex tmdb guid differs from the folder's ``.plexmatch``
  is re-matched to the folder's id (the match PUT carries the single candidate
  the id resolves to);
- a film Plex already matched correctly triggers no PUT;
- an id Plex resolves to no single candidate is never guessed — a warning
  names the folder and the expected id, so the miss is never silent;
- a folder whose ``.plexmatch`` is not a movie's (a show: ``tvdbid``) is left
  alone: shows are out of this fix's scope.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from personalscraper.api.plex import PlexItem, PlexMatchCandidate, PlexSection
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.subscribers.plex import PlexSubscriber

_EXPECTED_TMDB = "1368337"
_WRONG_ITEM_GUIDS = ["imdb://tt12345678", "tmdb://9999999"]
_RIGHT_ITEM_GUIDS = ["imdb://tt33764258", f"tmdb://{_EXPECTED_TMDB}"]
_CANDIDATE = PlexMatchCandidate("plex://movie/670cb74204e43056959bd4b3", "L'Odyssée", 2026)


class _FakePlex:
    """A Plex that holds one film and records what is asked of it.

    The match PUT flips the film's guids to the right ones, as the live server
    does, so the guard's verification re-read sees the repaired item.
    """

    def __init__(self, folder: Path, guids: list[str], candidates: list[PlexMatchCandidate]) -> None:
        self._folder = folder
        self._guids = list(guids)
        self._candidates = candidates
        self._section = PlexSection("4", "Films", [str(folder.parent)])
        self.matched: list[tuple[str, PlexMatchCandidate]] = []

    def refresh(self, target: Path) -> bool:
        """Accept every refresh."""
        return True

    def sections(self) -> list[PlexSection]:
        """Return the one library section."""
        return [self._section]

    def section_for(self, target: Path) -> PlexSection | None:
        """Resolve every path to the one section."""
        return self._section

    def section_items(self, section: PlexSection) -> list[PlexItem]:
        """List the film the way a section listing does: path, no guids."""
        return [PlexItem("217163", "L'odyssée", [], [str(self._folder / "L'Odyssée.mkv")], [])]

    def item(self, rating_key: str) -> PlexItem | None:
        """Read the film with its provider guids."""
        return PlexItem(rating_key, "L'odyssée", list(self._guids), [str(self._folder / "L'Odyssée.mkv")], [])

    def matches(self, rating_key: str, hint: str) -> tuple[bool, list[PlexMatchCandidate]]:
        """Resolve the id hint to the configured candidates."""
        assert hint == f"tmdb-{_EXPECTED_TMDB}"
        return True, list(self._candidates)

    def match(self, rating_key: str, candidate: PlexMatchCandidate) -> bool:
        """Apply the candidate: the film then carries the right guids."""
        self.matched.append((rating_key, candidate))
        self._guids = list(_RIGHT_ITEM_GUIDS)
        return True


def _film_folder(tmp_path: Path, plexmatch: str) -> Path:
    """Build a dispatched film folder holding the given ``.plexmatch``."""
    folder = tmp_path / "films" / "L'Odyssée (2026)"
    folder.mkdir(parents=True)
    (folder / "L'Odyssée.mkv").write_bytes(b"")
    (folder / ".plexmatch").write_text(plexmatch, encoding="utf-8")
    return folder


def _dispatch(client: _FakePlex, folder: Path) -> None:
    """Emit one ItemDispatched through a real subscriber, then close it (joins the work)."""
    bus = EventBus()
    subscriber = PlexSubscriber(bus, client)  # type: ignore[arg-type]
    bus.emit(
        ItemDispatched(
            source="dispatch",
            item="L'Odyssée (2026)",
            target_disk=folder.parent.parent,
            category_id="movies",
            action="moved",
            target_path=folder,
        )
    )
    subscriber.close()
    for thread in threading.enumerate():
        if thread.name == "plex-refresh":
            thread.join(timeout=10)


_MOVIE_PLEXMATCH = f"title: L'Odyssée\ntmdbid: {_EXPECTED_TMDB}\n"


def test_a_wrongly_matched_film_is_rematched_to_the_folders_tmdb_id(tmp_path: Path) -> None:
    """Plex holds another film's guid after the refresh: the folder's id is applied."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE])

    _dispatch(client, folder)

    assert client.matched == [("217163", _CANDIDATE)]


def test_a_correctly_matched_film_triggers_no_put(tmp_path: Path) -> None:
    """The right guid is already there: nothing is written to Plex."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    client = _FakePlex(folder, _RIGHT_ITEM_GUIDS, [_CANDIDATE])

    _dispatch(client, folder)

    assert client.matched == []


def test_no_single_candidate_is_never_guessed_and_is_logged(tmp_path: Path) -> None:
    """Two candidates for the id: no PUT, and a warning names the folder and the id."""
    folder = _film_folder(tmp_path, _MOVIE_PLEXMATCH)
    other = PlexMatchCandidate("plex://movie/69bde5ccc8191f11d8e079b5", "L'odyssée (jouet)", 2026)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE, other])

    with capture_logs() as logs:
        _dispatch(client, folder)

    assert client.matched == []
    warnings = [entry for entry in logs if entry["event"] == "plex.match_not_aligned"]
    assert len(warnings) == 1
    assert warnings[0]["log_level"] == "warning"
    assert warnings[0]["path"] == str(folder)
    assert warnings[0]["tmdb_id"] == _EXPECTED_TMDB
    assert warnings[0]["state"] == "ambiguous"


@pytest.mark.parametrize("plexmatch", ["title: Some Show\ntvdbid: 273181\n", "title: X\n", ""])
def test_a_folder_that_is_not_a_movie_hint_is_left_alone(tmp_path: Path, plexmatch: str) -> None:
    """A show's ``.plexmatch`` (or none worth reading) asks nothing of Plex."""
    folder = _film_folder(tmp_path, plexmatch)
    client = _FakePlex(folder, _WRONG_ITEM_GUIDS, [_CANDIDATE])

    _dispatch(client, folder)

    assert client.matched == []
