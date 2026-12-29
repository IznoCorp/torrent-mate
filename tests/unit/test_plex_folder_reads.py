"""What Plex holds under a folder, and the reading again of its images (dev, 2026-12-29).

A scan asked of a folder finds its videos: the item Plex already knew kept a poster the folder no longer held, and
nothing said whether a deleted medium had left its library.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from personalscraper.api.plex import PlexClient
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.maintenance.rescraper import LibraryRescrapeResult, RescrapeAction, tell_plex_of_rescrape

_FOLDER = Path("/d1/series/Maid (2021)")
_SECTIONS = {
    "MediaContainer": {
        "Directory": [{"key": "19", "title": "Shows", "Location": [{"path": "/d1/series"}, {"path": "/d1/anime"}]}]
    }
}


def _entry(key: str, path: str, show: str | None = None) -> dict[str, Any]:
    """An entry of a listing: a film, or an episode of *show*."""
    entry: dict[str, Any] = {"ratingKey": key, "title": "x", "Media": [{"Part": [{"file": path}]}]}
    if show is not None:
        entry["grandparentRatingKey"] = show
    return entry


class _Answer:
    """A canned answer."""

    def __init__(self, payload: Any, status: int = 200) -> None:
        """Keep it."""
        self.status_code = status
        self._payload = payload

    def json(self) -> Any:
        """The payload."""
        return self._payload


class _Session:
    """Answers each address, and records the writes."""

    def __init__(self, episodes: list[dict[str, Any]], status: int = 200) -> None:
        """Keep what the listing by episode answers."""
        self.episodes, self.status = episodes, status
        self.put_paths: list[str] = []
        self.accepts = True

    def get(self, url: str, *, params: Any = None, **_: Any) -> _Answer:
        """The sections, or a listing."""
        if url.endswith("/library/sections"):
            return _Answer(_SECTIONS)
        entries = self.episodes if (params or {}).get("type") == "4" else []
        return _Answer({"MediaContainer": {"Metadata": entries}}, self.status)

    def put(self, url: str, **_: Any) -> _Answer:
        """Record the write."""
        self.put_paths.append(url.split(":32400", 1)[1])
        return _Answer(None, 200 if self.accepts else 500)


def _client(monkeypatch: pytest.MonkeyPatch, session: _Session) -> PlexClient:
    """A client over the canned session."""
    client = PlexClient("http://localhost:32400", "token")
    monkeypatch.setattr(client, "_session", session)
    return client


@pytest.mark.parametrize(
    ("file", "listed"),
    [
        (f"{_FOLDER}/Saison 01/S01E01.mkv", True),
        (f"{_FOLDER}", True),
        ("/d1/series/Maid (2021) extra/S01E01.mkv", False),
        (None, False),
    ],
)
def test_plex_says_whether_it_lists_something_under_a_folder(
    monkeypatch: pytest.MonkeyPatch, file: str | None, listed: bool
) -> None:
    """On a path boundary: a neighbour whose name begins alike is another medium."""
    session = _Session([_entry("7", file, "70")] if file else [])

    assert _client(monkeypatch, session).lists_under(_FOLDER) is listed


def test_a_plex_that_refuses_says_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """« Not read » is never « gone »."""
    assert _client(monkeypatch, _Session([], status=503)).lists_under(_FOLDER) is None


def test_a_show_is_read_again_once_whatever_its_episodes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The show's own item, whose images are beside its videos: a scan reads none of them again."""
    session = _Session([_entry(str(n), f"{_FOLDER}/Saison 01/S01E0{n}.mkv", "70") for n in (1, 2)])
    client = _client(monkeypatch, session)

    assert client.read_again(_FOLDER) is True
    assert session.put_paths == ["/library/metadata/70/refresh"]

    session.accepts = False
    assert client.read_again(_FOLDER) is False


def test_nothing_is_read_again_where_plex_holds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder it has not scanned yet: said, so the caller asks again."""
    session = _Session([])

    assert _client(monkeypatch, session).read_again(_FOLDER) is False
    assert session.put_paths == []


def _did(folder: Path, taken: list[str]) -> RescrapeAction:
    """What a rescrape did of one medium."""
    return RescrapeAction(str(folder), folder.name, "tvshow", "d1", "series", taken, [], [], "1", "nfo", None)


def test_a_rescrape_has_plex_read_what_it_wrote(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """It told Plex nothing: the poster it had just put in place never showed."""
    told: list[Path] = []
    monkeypatch.setattr(PlexClient, "changed", lambda self, folder: bool(told.append(folder)) or True)
    settings = Settings(_env_file=None, plex_url="http://plex.test", plex_token="token")  # type: ignore[call-arg]
    items = [_did(_FOLDER, ["artwork_downloaded"]), _did(Path("/d1/series/Other"), [])]
    result = LibraryRescrapeResult("", None, None, None, False, 1, 1, 0, items=items)

    tell_plex_of_rescrape(test_config, settings, result)
    tell_plex_of_rescrape(test_config, settings, dataclasses.replace(result, dry_run=True))

    assert told == [_FOLDER]


def test_a_changed_folder_is_scanned_then_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both, in that order; a scan refused is no success."""
    calls: list[str] = []
    client = PlexClient("http://plex.test", "token")
    monkeypatch.setattr(client, "refresh", lambda folder: bool(calls.append("scan")))
    monkeypatch.setattr(client, "read_again", lambda folder: not calls.append("read"))

    assert (client.changed(_FOLDER), calls) == (False, ["scan", "read"])
