"""The library's synopses in the metadata language: what the daily pass asks, keeps and leaves, and what is read back.

The store is a real one under ``tmp_path``; the providers are fakes that record each call.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

from personalscraper.acquire.library_synopses import (
    EMPTY_ASKED_AGAIN_S,
    complete_synopses,
    lacks_synopses,
    read_synopses,
    synopsis_for,
)
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.suggestions_refresh import HeldTitle
from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.api.transport._policy import RetryPolicy
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_NOW = 1_800_000_000
_LANGUAGE = "fr-FR"


class _Client:
    """A provider: answers canned texts, raises what an id is told to, and records every call."""

    def __init__(self, texts: dict[str, str] | None = None, raises: dict[str, Exception] | None = None) -> None:
        """Hold the answers."""
        self.texts = texts or {}
        self.raises = raises or {}
        self.calls: list[tuple[str, MediaType]] = []

    def get_synopsis(self, provider_id: str, media_type: MediaType) -> str | None:
        """Record the call, then raise or answer."""
        self.calls.append((provider_id, media_type))
        if provider_id in self.raises:
            raise self.raises[provider_id]
        return self.texts.get(provider_id)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store, closed after the test."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    yield opened
    opened.close()


def _fill(
    store: ConcreteAcquireStore,
    titles: list[HeldTitle],
    clients: dict[str, _Client],
    *,
    now: int = _NOW,
    calls: int = 100,
) -> tuple[int, int]:
    """Run the pass."""
    return complete_synopses(store, titles, clients, language=_LANGUAGE, now=now, calls=calls)


def test_each_medium_is_asked_once_by_the_provider_its_sheet_prefers(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A show at TVDB, a film at TMDB; both texts are read back by any id, and the next run asks nobody."""
    tvdb, tmdb = _Client({"1": "Localized show."}), _Client({"2": "Localized film."})
    titles: list[HeldTitle] = [(MediaRef(tvdb_id=1, tmdb_id=11), "show"), (MediaRef(tvdb_id=22, tmdb_id=2), "movie")]

    assert _fill(store, titles, {"tvdb": tvdb, "tmdb": tmdb}) == (2, 0)
    assert _fill(store, titles, {"tvdb": tvdb, "tmdb": tmdb}) == (0, 0)

    assert (tvdb.calls, tmdb.calls) == ([("1", MediaType.TV)], [("2", MediaType.MOVIE)])
    media = [("show", {"tvdb": 1, "tmdb": 11}), ("movie", {"tmdb": 2}), ("movie", {"tvdb": 1})]
    held = read_synopses(tmp_path / "acquire.db", _LANGUAGE, media)
    assert [synopsis_for(held, *one) for one in media] == ["Localized show.", "Localized film.", None]
    assert read_synopses(tmp_path / "acquire.db", "en-US", media) == {}


def test_the_library_lacks_synopses_until_each_medium_was_asked_for(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """True over an empty table, false once each medium was answered for, text or none; an IMDb id is never asked."""
    titles: list[HeldTitle] = [
        (MediaRef(tvdb_id=1), "show"),
        (MediaRef(tmdb_id=2), "movie"),
        (MediaRef(imdb_id="tt3"), "movie"),
    ]

    def lacks(language: str = _LANGUAGE) -> bool:
        return lacks_synopses(tmp_path / "acquire.db", titles, language=language, now=_NOW)

    assert lacks()
    _fill(store, titles, {"tvdb": _Client({"1": "Localized show."})})
    assert lacks()
    _fill(store, titles, {"tmdb": _Client()})
    assert not lacks()
    assert lacks("en-US")
    assert not lacks_synopses(tmp_path / "acquire.db", [], language=_LANGUAGE, now=_NOW)


def test_the_other_provider_is_asked_where_the_first_holds_no_text(store: ConcreteAcquireStore) -> None:
    """« No translation » (a 404) and an empty text are answers: the second provider's text is kept."""
    unknown = ApiError(provider="tvdb", http_status=404, message="not found")
    tvdb, tmdb = _Client(raises={"1": unknown}), _Client({"11": "Localized show."})

    assert _fill(store, [(MediaRef(tvdb_id=1, tmdb_id=11), "show")], {"tvdb": tvdb, "tmdb": tmdb}) == (1, 0)


def test_a_medium_without_a_text_is_asked_again_after_a_month(store: ConcreteAcquireStore) -> None:
    """None found is recorded, not asked at every run; a translation written since is found."""
    client = _Client()
    titles: list[HeldTitle] = [(MediaRef(tmdb_id=2), "movie")]
    assert _fill(store, titles, {"tmdb": client}) == (0, 0)
    assert _fill(store, titles, {"tmdb": client}, now=_NOW + EMPTY_ASKED_AGAIN_S) == (0, 0)
    assert len(client.calls) == 1

    client.texts["2"] = "Localized film."
    assert _fill(store, titles, {"tmdb": client}, now=_NOW + EMPTY_ASKED_AGAIN_S + 1) == (1, 0)


def test_the_bound_leaves_the_rest_to_the_next_run(store: ConcreteAcquireStore) -> None:
    """Two calls over three films: the two most recently added are filled, the third by the next run."""
    client = _Client({"1": "One.", "2": "Two.", "3": "Three."})
    titles: list[HeldTitle] = [(MediaRef(tmdb_id=n), "movie") for n in (1, 2, 3)]

    assert _fill(store, titles, {"tmdb": client}, calls=2) == (2, 1)
    assert _fill(store, titles, {"tmdb": client}, calls=2) == (1, 0)
    assert [asked for asked, _ in client.calls] == ["1", "2", "3"]


@pytest.mark.parametrize(
    ("raised", "answer", "asked"),
    [
        (ApiError(provider="tmdb", http_status=503, message="down"), (1, 1), ["1", "2"]),
        (ApiError(provider="tmdb", http_status=429, message="slow down"), (0, 2), ["1"]),
        (CircuitOpenError("tmdb", 0.0), (0, 2), ["1"]),
        (ApiError(provider="tmdb", http_status=401, message="bad key"), (0, 2), ["1"]),
        (ApiError(provider="tmdb", http_status=403, message="forbidden"), (0, 2), ["1"]),
    ],
    ids=["outage", "too-many", "circuit-open", "key-refused", "forbidden"],
)
def test_a_provider_that_does_not_answer_leaves_the_medium_waiting(
    store: ConcreteAcquireStore, raised: Exception, answer: tuple[int, int], asked: list[str]
) -> None:
    """An outage records nothing for the medium; a 429, an open circuit and a refused key stop the run's calls."""
    client = _Client({"1": "One.", "2": "Two."}, raises={"1": raised})
    titles: list[HeldTitle] = [(MediaRef(tmdb_id=1), "movie"), (MediaRef(tmdb_id=2), "movie")]

    assert _fill(store, titles, {"tmdb": client}) == answer
    assert [one for one, _ in client.calls] == asked
    client.raises.clear()
    assert _fill(store, titles, {"tmdb": client}) == (answer[1], 0)


@pytest.mark.parametrize(
    "raised",
    [
        ApiError(provider="tvdb", http_status=503, message="down"),
        ApiError(provider="tvdb", http_status=0, message="no JSON object"),
        requests.ConnectTimeout("no answer"),
    ],
    ids=["server-error", "unreadable", "timeout"],
)
def test_a_provider_down_is_left_after_a_few_failures_in_a_row(store: ConcreteAcquireStore, raised: Exception) -> None:
    """Every show failing: TVDB is asked three times, not once per show; TMDB is still asked for each."""
    ids = range(1, 11)
    tvdb, tmdb = _Client(raises={str(n): raised for n in ids}), _Client({str(n): "Localized." for n in ids})
    titles: list[HeldTitle] = [(MediaRef(tvdb_id=n, tmdb_id=n), "show") for n in ids]

    assert _fill(store, titles, {"tvdb": tvdb, "tmdb": tmdb}) == (10, 0)
    assert (len(tvdb.calls), len(tmdb.calls)) == (3, 10)


@pytest.mark.parametrize("answer", ["1", "404", "400"], ids=["text", "not-found", "bad-request"])
def test_failures_apart_do_not_leave_the_provider(store: ConcreteAcquireStore, answer: str) -> None:
    """Two failures, an answer (a text, a 404, a 400), two failures: the provider is asked to the end."""
    raises: dict[str, Exception] = {
        n: ApiError(provider="tmdb", http_status=status, message="no")
        for n, status in {"404": 404, "400": 400, "10": 503, "11": 503, "12": 503, "13": 503}.items()
    }
    client = _Client({"1": "One."}, raises=raises)
    order = ["10", "11", answer, "12", "13"]

    _fill(store, [(MediaRef(tmdb_id=int(n)), "movie") for n in order], {"tmdb": client})

    assert [asked for asked, _ in client.calls] == order


@pytest.mark.parametrize(("status", "logins"), [(401, 1), (500, 3)], ids=["key-refused", "server-error"])
def test_a_failed_tvdb_login_is_not_tried_for_every_show(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, status: int, logins: int
) -> None:
    """The real client logs in at its first call, on a new circuit each time: the pass itself must stop."""
    asked: list[str] = []

    def request(_session: requests.Session, method: str, url: str, **_kwargs: object) -> requests.Response:
        """Refuse every request, and record it."""
        asked.append(f"{method} {url}")
        response = requests.Response()
        response.status_code, response._content, response.url = status, b"{}", url
        return response

    monkeypatch.setattr(requests.Session, "request", request)
    client = TVDBClient("invented-key", event_bus=EventBus(), retry=RetryPolicy(max_attempts=1))
    titles: list[HeldTitle] = [(MediaRef(tvdb_id=n), "show") for n in range(1, 11)]

    assert complete_synopses(store, titles, {"tvdb": client}, language=_LANGUAGE, now=_NOW, calls=100) == (0, 10)
    assert asked == ["POST https://api4.thetvdb.com/v4/login"] * logins


def test_a_defect_is_raised_never_taken_for_an_outage(store: ConcreteAcquireStore) -> None:
    """What is no transport failure reaches the job, which settles in error."""
    with pytest.raises(KeyError):
        _fill(store, [(MediaRef(tmdb_id=1), "movie")], {"tmdb": _Client(raises={"1": KeyError("x")})})


def test_a_medium_no_configured_provider_names_leaves_nothing_waiting(store: ConcreteAcquireStore) -> None:
    """An IMDb id alone, or the id of a provider with no key, is not counted as left to ask."""
    titles: list[HeldTitle] = [(MediaRef(imdb_id="tt1"), "movie"), (MediaRef(tvdb_id=1), "show")]
    assert _fill(store, titles, {"tmdb": _Client()}) == (0, 0)


def test_a_store_absent_or_older_than_the_table_answers_nothing(tmp_path: Path) -> None:
    """The lists keep the NFO's text; reading creates no store."""
    absent, older = tmp_path / "absent.db", tmp_path / "older.db"
    sqlite3.connect(older).close()
    for path in (absent, older):
        assert read_synopses(path, _LANGUAGE, [("movie", {"tmdb": 1})]) == {}
    assert not absent.exists()
