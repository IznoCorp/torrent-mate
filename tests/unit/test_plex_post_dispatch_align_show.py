"""Post-dispatch Plex match alignment, show half: a dispatched show ends on its own tvdb id.

The movie half (``test_plex_post_dispatch_align.py``) closes the Plex Movie agent
ignoring ``.plexmatch``. The measured fact behind this half (2026-12-13, live
server, read only): with a stale ``.plexmatch`` in the folder, Plex's auto-match of
a show still goes by title and year, so the hint file decides nothing and nothing
after the dispatch compared the show's Plex guid with the folder's id.

What these tests pin, through the subscriber the dispatch really wires:

- the authority is the folder's ``tvshow.nfo`` tvdb id, never the ``.plexmatch``
  (hand-written ones in the library name other series);
- a show Plex matched to another series is re-matched to the NFO's id;
- a show already on the right guid is read and never written;
- an id Plex resolves to no single candidate is never guessed and is logged;
- the show is located by the episodes under its folder (one cheap read), never by
  the section-wide episode listing (53 MB on the live library);
- a folder with no tvdb id in its NFO (a film, a TMDB-only show) is left alone.
"""

from __future__ import annotations

import logging
import os
import unicodedata
from pathlib import Path
from typing import Any, Literal

import pytest

from personalscraper.api.plex import PlexItem, PlexMatchCandidate, PlexSection
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.maintenance import plex_guard
from personalscraper.maintenance.plex_guard import (
    STATE_NOT_FOUND,
    STATE_REPAIR_FAILED,
    Filing,
    PlexGuardFinding,
    align_dispatched_show,
)
from personalscraper.subscribers.plex import PlexSubscriber

_EXPECTED_TVDB = "431093"
_WRONG_GUIDS = ["imdb://tt29688734", "tvdb://440976"]
_RIGHT_GUIDS = ["imdb://tt26737616", f"tvdb://{_EXPECTED_TVDB}"]
_CANDIDATE = PlexMatchCandidate("plex://show/5e1618ea03a303003f824478", "Pluto", 2023)
_NFO = (
    '<tvshow><title>Pluto</title><uniqueid default="true" type="tvdb">'
    f'{_EXPECTED_TVDB}</uniqueid><uniqueid type="imdb">tt26737616</uniqueid></tvshow>'
)
_STALE_PLEXMATCH = "Title: Pluto (2024)\nYear: 0\nTvdbId: 440976\n"


class _FakePlex:
    """A Plex that holds one show and records every call made to it.

    The match PUT flips the show's guids to the right ones, as the live server does.

    Args:
        folder: The dispatched show folder.
        guids: The guids Plex reports for the show.
        candidates: What the tvdb id resolves to.
        listed_from_read: The 1-based ``show_for_folder`` read from which the show is found
            (before that Plex has no episode under the folder, like a scan still running).
        match_takes: Whether the match PUT changes the show's guids (False: accepted, never applied).
        added_at: When the show entered Plex's library.
    """

    def __init__(
        self,
        folder: Path,
        guids: list[str],
        candidates: list[PlexMatchCandidate],
        *,
        listed_from_read: int = 1,
        match_takes: bool = True,
        added_at: int | None = None,
    ) -> None:
        self._folder = folder
        self._guids = list(guids)
        self._candidates = candidates
        self._listed_from_read = listed_from_read
        self._match_takes = match_takes
        self._added_at = added_at
        self.show_reads = 0
        self._section = PlexSection("5", "Series", [str(folder.parent)])
        self.matched: list[tuple[str, PlexMatchCandidate]] = []
        self.calls: list[str] = []

    def refresh(self, target: Path) -> bool:
        """Accept the refresh."""
        self.calls.append("refresh")
        return True

    def read_again(self, folder: Path) -> bool:
        """Record that the folder's images were asked to be read again."""
        self.calls.append("read_again")
        return True

    def sections(self) -> list[PlexSection]:
        """Return the one library section."""
        return [self._section]

    def section_for(self, target: Path) -> PlexSection | None:
        """Resolve every path to the one section."""
        return self._section

    def section_show_items(self, section: PlexSection) -> list[PlexItem]:
        """The section-wide episode listing: 53 MB live, the post-dispatch path must never ask for it."""
        self.calls.append("section_show_items")
        return []

    def show_for_folder(self, folder: Path) -> PlexItem | None:
        """The show whose episodes live under the folder, with its guids."""
        self.calls.append("show_for_folder")
        self.show_reads += 1
        if self.show_reads < self._listed_from_read:
            return None
        return PlexItem("91438", "Pluto", list(self._guids), [], [str(self._folder)], added_at=self._added_at)

    def item(self, rating_key: str) -> PlexItem | None:
        """Read the show with its provider guids."""
        self.calls.append("item")
        return PlexItem(rating_key, "Pluto", list(self._guids), [], [str(self._folder)])

    def matches(self, rating_key: str, hint: str) -> tuple[bool, list[PlexMatchCandidate]]:
        """Resolve the id hint to the configured candidates."""
        self.calls.append("matches")
        assert hint == f"tvdb-{_EXPECTED_TVDB}"
        return True, list(self._candidates)

    def match(self, rating_key: str, candidate: PlexMatchCandidate) -> bool:
        """Apply the candidate: the show then carries the right guids."""
        self.calls.append("match")
        self.matched.append((rating_key, candidate))
        if self._match_takes:
            self._guids = list(_RIGHT_GUIDS)
        return True


def _show_folder(tmp_path: Path, *, nfo: str | None = _NFO, plexmatch: str | None = _STALE_PLEXMATCH) -> Path:
    """Build a dispatched show folder holding the given ``tvshow.nfo`` and ``.plexmatch``."""
    folder = tmp_path / "series" / "Pluto (2023)"
    (folder / "Saison 01").mkdir(parents=True)
    (folder / "Saison 01" / "S01E01 - Episode 1.mkv").write_bytes(b"")
    if nfo is not None:
        (folder / "tvshow.nfo").write_text(nfo, encoding="utf-8")
    if plexmatch is not None:
        (folder / ".plexmatch").write_text(plexmatch, encoding="utf-8")
    return folder


def _none_confirmed(folder: Path, finding: PlexGuardFinding) -> bool:
    """No match was confirmed by a person."""
    return False


_FILING = Filing(0, _none_confirmed)


def _dispatch(client: _FakePlex, folder: Path, action: Literal["moved", "merged"] = "merged") -> PlexSubscriber:
    """Emit one ItemDispatched through a real subscriber, then close it (``close()`` waits for the work)."""
    bus = EventBus()
    subscriber = PlexSubscriber(bus, client, _none_confirmed)  # type: ignore[arg-type]
    bus.emit(
        ItemDispatched(
            source="dispatch",
            item="Pluto (2023)",
            target_disk=folder.parent.parent,
            category_id="tv_shows_animation",
            action=action,
            target_path=folder,
        )
    )
    subscriber.close()
    return subscriber


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    """The structlog event dicts of one event name, read from caplog (see the movie half's note)."""
    return [record.msg for record in caplog.records if isinstance(record.msg, dict) and record.msg.get("event") == name]


def test_a_show_matched_to_another_series_is_rematched_to_the_nfos_tvdb_id(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Plex holds another series' guid: the NFO's id is applied, whatever the stale ``.plexmatch`` says."""
    folder = _show_folder(tmp_path)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    assert client.matched == [("91438", _CANDIDATE)]
    aligned = _events(caplog, "plex.match_aligned")
    assert [(entry["state"], entry["tvdb_id"], entry["path"]) for entry in aligned] == [
        ("repaired", _EXPECTED_TVDB, str(folder))
    ]


def test_a_correctly_matched_show_is_judged_aligned_and_never_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The right guid is already there: no match is asked or sent, and the section listing is never read."""
    folder = _show_folder(tmp_path)
    client = _FakePlex(folder, _RIGHT_GUIDS, [_CANDIDATE])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    assert [entry["state"] for entry in _events(caplog, "plex.match_aligned")] == ["aligned"]
    assert "matches" not in client.calls
    assert "section_show_items" not in client.calls
    assert client.matched == []


def test_a_tvdb_id_plex_resolves_to_two_candidates_is_never_guessed_and_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Two candidates: no PUT, and a warning names the folder and the id."""
    folder = _show_folder(tmp_path)
    other = PlexMatchCandidate("plex://show/5d9c08712df347001e3b2c8e", "Pluto, another", 2023)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE, other])

    with caplog.at_level(logging.INFO):
        _dispatch(client, folder)

    assert client.matched == []
    warnings = _events(caplog, "plex.match_not_aligned")
    assert [(entry["path"], entry["tvdb_id"], entry["state"]) for entry in warnings] == [
        (str(folder), _EXPECTED_TVDB, "ambiguous")
    ]


@pytest.mark.parametrize(
    "nfo",
    [
        None,
        "<tvshow><title>X</title></tvshow>",
        '<tvshow><uniqueid type="tmdb" default="true">299939</uniqueid></tvshow>',
        '<tvshow><uniqueid type="tvdb" default="true">0</uniqueid></tvshow>',
        "<tvshow><uniqueid type=",
    ],
    ids=["no-nfo", "no-id", "tmdb-only", "zero-id", "unparseable"],
)
def test_a_folder_without_a_tvdb_id_in_its_nfo_is_never_aligned(tmp_path: Path, nfo: str | None) -> None:
    """No NFO tvdb id (even with a ``.plexmatch`` naming one): nothing beyond the scan and its images is asked."""
    folder = _show_folder(tmp_path, nfo=nfo)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE])

    _dispatch(client, folder)

    assert client.calls == ["refresh", "read_again"]


# ---------------------------------------------------------------------------
# The show half's own poll: a show Plex has not listed yet, and a match that never takes
# ---------------------------------------------------------------------------


def test_the_poll_reads_until_the_show_is_listed_and_sleeps_between_reads(tmp_path: Path) -> None:
    """Found from the 3rd read: three reads, two sleeps, then the re-match."""
    folder = _show_folder(tmp_path)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE], listed_from_read=3)
    sleeps: list[float] = []

    finding = align_dispatched_show(client, folder, _FILING, attempts=8, delay=5.0, sleep=sleeps.append)  # type: ignore[arg-type]

    assert finding is not None and finding.state == "repaired"
    assert client.show_reads == 3
    assert sleeps == [5.0, 5.0]
    assert client.matched == [("91438", _CANDIDATE)]


def test_the_poll_is_bounded_and_ends_in_a_not_found_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A show Plex never lists: ``attempts`` reads, ``attempts - 1`` sleeps, one warning naming folder and id."""
    folder = _show_folder(tmp_path)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE], listed_from_read=10_000)
    sleeps: list[float] = []

    with caplog.at_level(logging.INFO):
        finding = align_dispatched_show(client, folder, _FILING, attempts=4, delay=2.0, sleep=sleeps.append)  # type: ignore[arg-type]

    assert finding is not None and finding.state == STATE_NOT_FOUND
    assert client.show_reads == 4
    assert sleeps == [2.0, 2.0, 2.0]
    assert client.matched == []
    warnings = _events(caplog, "plex.match_not_aligned")
    assert [(entry["path"], entry["tvdb_id"], entry["state"]) for entry in warnings] == [
        (str(folder), _EXPECTED_TVDB, STATE_NOT_FOUND)
    ]
    assert _events(caplog, "plex.match_aligned") == []


def test_a_match_plex_accepts_but_never_applies_ends_in_repair_failed_and_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The PUT is accepted, the guids never change (the agent won the race): repair_failed, logged, never aligned."""
    monkeypatch.setattr(plex_guard.time, "sleep", lambda _seconds: None)
    folder = _show_folder(tmp_path)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE], match_takes=False)

    with caplog.at_level(logging.INFO):
        finding = align_dispatched_show(client, folder, _FILING, attempts=1, delay=0.0)  # type: ignore[arg-type]

    assert finding is not None and finding.state == STATE_REPAIR_FAILED
    assert client.matched == [("91438", _CANDIDATE)]
    warnings = _events(caplog, "plex.match_not_aligned")
    assert [(entry["path"], entry["tvdb_id"], entry["state"]) for entry in warnings] == [
        (str(folder), _EXPECTED_TVDB, STATE_REPAIR_FAILED)
    ]
    assert _events(caplog, "plex.match_aligned") == []


# ---------------------------------------------------------------------------
# PlexClient.show_for_folder: the one small read that locates the show
# ---------------------------------------------------------------------------

_BASE = "http://localhost:32400"
_FOLDER = Path("/Volumes/Disk1/medias/series/Pluto (2023)")


class _Response:
    """Minimal stand-in for :class:`requests.Response`."""

    def __init__(self, status_code: int = 200, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        """Return the canned payload."""
        return self._payload


class _Session:
    """Answers the sections, the filtered episode listing and the item read; records the GETs."""

    def __init__(self, episodes: Any, *, listing_status: int = 200) -> None:
        self._episodes = episodes
        self._listing_status = listing_status
        self.calls: list[tuple[str, Any]] = []

    def get(self, url: str, *, params: Any = None, **_kwargs: Any) -> _Response:
        """Route by URL and record it."""
        self.calls.append((url, params))
        if url == f"{_BASE}/library/sections":
            return _Response(
                payload={
                    "MediaContainer": {
                        "Directory": [{"key": "5", "title": "Series", "Location": [{"path": "/Volumes/Disk1/medias"}]}]
                    }
                }
            )
        if url == f"{_BASE}/library/sections/5/all":
            return _Response(self._listing_status, {"MediaContainer": {"Metadata": self._episodes}})
        if url.startswith(f"{_BASE}/library/metadata/"):
            key = url.rsplit("/", 1)[1]
            return _Response(
                payload={
                    "MediaContainer": {
                        "Metadata": [{"ratingKey": key, "title": "Pluto", "Guid": [{"id": "tvdb://431093"}]}]
                    }
                }
            )
        return _Response(404, {})


def _episode(show_key: str, path: str) -> dict[str, Any]:
    """One episode entry of the filtered listing."""
    return {"ratingKey": f"e{show_key}", "grandparentRatingKey": show_key, "Media": [{"Part": [{"file": path}]}]}


def _plex_client(session: _Session) -> Any:
    """A real client over the fake session."""
    from personalscraper.api.plex import PlexClient  # noqa: PLC0415

    return PlexClient(_BASE, "token", session=session)  # type: ignore[arg-type]


def test_show_for_folder_asks_for_the_episodes_under_the_folder_and_reads_their_show() -> None:
    """One filtered listing (type 4, ``file`` = the folder), then the item read: never the bare listing."""
    session = _Session([_episode("91438", f"{_FOLDER}/Saison 01/S01E01.mkv")])

    show = _plex_client(session).show_for_folder(_FOLDER)

    assert show is not None
    assert (show.rating_key, show.guids) == ("91438", ["tvdb://431093"])
    listing = [params for url, params in session.calls if url.endswith("/sections/5/all")]
    assert listing == [{"type": "4", "file": str(_FOLDER)}]


def test_show_for_folder_ignores_a_sibling_folder_sharing_the_prefix() -> None:
    """Plex's filter is a byte prefix: ``Pluto (2023) extra`` comes back too and must not be taken for the show."""
    session = _Session([_episode("777", f"{_FOLDER} extra/Saison 01/S01E01.mkv")])

    assert _plex_client(session).show_for_folder(_FOLDER) is None


def test_show_for_folder_refuses_two_shows() -> None:
    """Episodes of two shows under one folder: no show is guessed."""
    session = _Session([_episode("1", f"{_FOLDER}/a.mkv"), _episode("2", f"{_FOLDER}/b.mkv")])

    assert _plex_client(session).show_for_folder(_FOLDER) is None


def test_show_for_folder_refuses_a_failed_listing_whatever_its_body_carries(caplog: pytest.LogCaptureFixture) -> None:
    """A 500 whose body holds the show's episodes is still refused: only the status check can say so."""
    session = _Session([_episode("91438", f"{_FOLDER}/Saison 01/S01E01.mkv")], listing_status=500)

    with caplog.at_level(logging.INFO):
        show = _plex_client(session).show_for_folder(_FOLDER)

    assert show is None
    assert [entry["status"] for entry in _events(caplog, "plex.show_for_folder_http_error")] == [500]
    assert not any(url.startswith(f"{_BASE}/library/metadata/") for url, _params in session.calls)


def test_show_for_folder_survives_an_unreachable_plex(caplog: pytest.LogCaptureFixture) -> None:
    """A transport error on the listing is a warning and ``None``, never an exception."""

    class _Unreachable(_Session):
        def get(self, url: str, **kwargs: Any) -> _Response:
            if url.endswith("/sections/5/all"):
                raise ConnectionError("boom")
            return super().get(url, **kwargs)

    with caplog.at_level(logging.INFO):
        show = _plex_client(_Unreachable([])).show_for_folder(_FOLDER)

    assert show is None
    assert [entry["error"] for entry in _events(caplog, "plex.show_for_folder_unreachable")] == ["ConnectionError"]


_ACCENTED_NFC = "/Volumes/Disk1/medias/emissions/Nus & Culott\u00e9s"


def test_show_for_folder_matches_a_decomposed_folder_against_the_composed_paths_plex_stores() -> None:
    """A folder handed decomposed (NFD) finds the NFC paths Plex stores: sent NFC, cut on both folded."""
    nfd = unicodedata.normalize("NFD", _ACCENTED_NFC)
    assert nfd != _ACCENTED_NFC
    session = _Session([_episode("215017", f"{_ACCENTED_NFC}/Saison 01/S01E01.mp4")])

    show = _plex_client(session).show_for_folder(Path(nfd))

    assert show is not None
    assert show.rating_key == "215017"
    sent = [params for url, params in session.calls if url.endswith("/sections/5/all")]
    assert sent == [{"type": "4", "file": _ACCENTED_NFC}]


def test_show_for_folder_matches_a_folder_whose_case_differs_from_plexs_paths() -> None:
    """A folder renamed in case after Plex scanned it still finds its show (casefold on the cut)."""
    session = _Session([_episode("215017", f"{_ACCENTED_NFC}/Saison 01/S01E01.mp4")])

    show = _plex_client(session).show_for_folder(Path("/Volumes/Disk1/medias/emissions/NUS & CULOTT\u00c9S"))

    assert show is not None
    assert show.rating_key == "215017"


def test_show_for_folder_matches_episode_paths_plex_returns_decomposed() -> None:
    """Episode paths coming back in NFD still sit under the NFC folder (both sides folded on the cut)."""
    stored_nfd = unicodedata.normalize("NFD", f"{_ACCENTED_NFC}/Saison 01/S01E01.mp4")
    assert stored_nfd != f"{_ACCENTED_NFC}/Saison 01/S01E01.mp4"
    session = _Session([_episode("215017", stored_nfd)])

    show = _plex_client(session).show_for_folder(Path(_ACCENTED_NFC))

    assert show is not None
    assert show.rating_key == "215017"


def test_a_show_that_was_in_plex_before_new_episodes_keeps_its_match_and_is_named(tmp_path: Path) -> None:
    """A person may have made that match: it stands, and the command says what Plex shows."""
    folder = _show_folder(tmp_path)
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE], added_at=1000)

    assert _dispatch(client, folder).left == [(folder, "Pluto")]
    assert client.matched == []


@pytest.mark.parametrize(("action", "sent"), [("moved", True), ("merged", False)])
def test_a_show_dated_by_an_episode_is_the_filings_own_only_in_a_folder_it_made(
    tmp_path: Path, action: Literal["moved", "merged"], sent: bool
) -> None:
    """In a folder of before, an episode of that date may be of before too."""
    folder = _show_folder(tmp_path)
    os.utime(folder / "Saison 01" / "S01E01 - Episode 1.mkv", (1000, 1000))
    client = _FakePlex(folder, _WRONG_GUIDS, [_CANDIDATE], added_at=1000)

    _dispatch(client, folder, action)

    assert client.matched == ([("91438", _CANDIDATE)] if sent else [])


def test_show_under_names_the_files_listed_under_the_folder_and_no_sibling_s() -> None:
    """What tells an episode Plex holds: the listing's own files, those of ``Pluto (2023) extra`` left out."""
    held = f"{_FOLDER}/Saison 01/S01E01.mkv"
    session = _Session([_episode("91438", held), _episode("91438", f"{_FOLDER} extra/S01E02.mkv")])

    found = _plex_client(session).show_under(_FOLDER)

    assert found is not None
    assert (found[0].rating_key, found[1]) == ("91438", frozenset({held}))
