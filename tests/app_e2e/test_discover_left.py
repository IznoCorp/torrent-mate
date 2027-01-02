"""Rules of « Découvrir » for each account, played against the real server; the metadata provider is the double.

A follow known by its TVDB id alone is joined to the listed title, the recommendation sources are listed to who reads
the configuration, and a reader's deck holds the cards a page may serve it.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any

import pytest

from personalscraper.acquire.domain import FollowedSeries, SuggestionRow
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._tmdb_catalogue import CatalogueTitle, Credit
from personalscraper.api.metadata._tmdb_explore import PersonRecord
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from tests.app_e2e import test_discover_rights as rights
from tests.app_e2e.conftest import SearchableClient
from tests.unit.app.library.world import FixtureIndex

pytestmark = pytest.mark.app_e2e

#: The play's accounts, as « Découvrir » by rights seeds them.
accounts = rights.accounts

#: The shows of the person's page: TMDB id, title, first air date.
_LISTED = (
    (7001, "Invented Current", "2001-03-01"),
    (7002, "Invented Orchard", "2002-03-01"),
    (7003, "Invented Yearless", "2003-03-01"),
    (7004, "Invented Apart", "2004-03-01"),
    (7005, "Invented Twins", "2005-03-01"),
    (7006, "Invented Echo", "2006-03-01"),
    (7007, "Invented Echo", "2006-09-01"),
    (7008, "Invented Elsewhere", "2008-03-01"),
    (7010, "Invented Shelf", "2010-03-01"),
    (7011, "Invented Card", "2011-03-01"),
    (7012, "Invented Asked", "2012-03-01"),
    (7013, "Invented Double", "2013-03-01"),
)


@pytest.fixture(autouse=True)
def _person(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the lane's provider a person who played in the shows.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    credits = {
        "acting": tuple(
            Credit(CatalogueTitle(number, MediaType.TV, title, "", aired, None, 1.0), ("A part",), "main")
            for number, title, aired in _LISTED
        )
    }
    record = PersonRecord("Ann Invented", None, None, None, "Acting", credits)
    monkeypatch.setattr(SearchableClient, "person_record", lambda _self, _id: record, raising=False)


def _read(accounts: rights._Accounts, who: str, path: str) -> Any:
    """Read one address of the API as one account.

    Args:
        accounts: The play's accounts.
        who: The account.
        path: The address under ``/api/v1``.

    Returns:
        The answer's body.
    """
    page, _ = accounts.page(who, "/")
    answer = page.request.get(f"{accounts.server.origin}/api/v1{path}")
    assert answer.status == 200, answer.text()
    return answer.json()


def test_a_show_followed_under_its_tvdb_id_alone_is_said_followed(
    accounts: rights._Accounts, test_config: Config
) -> None:
    """Joined by the ids a store holds, else by title, year and kind when unique; a doubt is never a yes."""
    follows = (
        (5001, "Another Name", None),
        (5002, "Invented Orchard", 2002),
        (5003, "Invented Yearless", None),
        (5004, "Invented Apart", 2005),
        (5005, "Invented Twins", 2005),
        (5015, "Invented Twins", 2005),
        (5006, "Invented Echo", 2006),
        (5008, "Invented Elsewhere", 2008),
    )
    with closing(build_acquire_store(test_config.acquire)) as acquire:
        for tvdb_id, title, year in follows:
            acquire.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=tvdb_id), title=title, added_at=1, year=year))
        # The deck's provider names both ids: of the first follow, and of the last under another TMDB id.
        acquire.suggestions.replace_deck(
            [
                SuggestionRow(
                    provider="trakt",
                    provider_id=slug,
                    kind="show",
                    title=slug,
                    year=2001,
                    rating=None,
                    poster=None,
                    reason="similar_to_owned",
                    seed_key="tmdb:1",
                    refreshed_at=1,
                    external_ids={"tmdb": tmdb_id, "tvdb": tvdb_id},
                )
                for slug, tmdb_id, tvdb_id in (("one", "7001", "5001"), ("other", "9999", "5008"))
            ]
        )
    rows = _read(accounts, "admin", "/people/1/titles")["items"]
    followed = {int(row["ids"]["tmdb"]) for row in rows if row["state"] == "followed"}
    assert len(rows) == len(_LISTED), rows
    assert followed == {7001, 7002}


def test_the_sources_are_listed_to_who_reads_the_configuration(accounts: rights._Accounts) -> None:
    """The member is told there is no source; the Admin, which ones and what each lacks."""
    member = _read(accounts, "member", "/acquisition/suggestions")["unavailable"]
    assert member == {"reason": "no_source", "sources": []}
    admin = _read(accounts, "admin", "/acquisition/suggestions")["unavailable"]
    assert admin["reason"] == "no_source" and all(one["secret"] for one in admin["sources"]) and admin["sources"]


def test_a_card_the_deck_does_not_serve_its_reader_is_no_card_to_it(accounts: rights._Accounts) -> None:
    """A hand-made refusal of it answers as for no card; a card shown is still refused."""
    page, _ = accounts.page("member", "/")

    def refuse(number: int) -> tuple[int, str]:
        """Refuse the card of a TMDB number, as the interface does."""
        answer = page.request.post(
            f"{accounts.server.origin}/api/v1/acquisition/suggestions/movie:tmdb:{number}/rejection",
            headers={"Origin": accounts.server.origin, "Idempotency-Key": f"refuse-{number}"},
        )
        return answer.status, answer.json().get("code", "")

    assert refuse(902) == refuse(123456) == (404, "suggestion.not_found")
    assert refuse(900) == (200, "")


def test_a_namesake_is_not_joined_where_the_stores_hold_another_id(
    accounts: rights._Accounts, test_config: Config
) -> None:
    """A TVDB id a store holds beside the listed title, or on a held show of its name and year, says they may be two."""
    assert test_config.indexer.db_path is not None
    # The server's own index, migrated and holding its disks already: rows are added to it, none of its setup again.
    index = FixtureIndex.__new__(FixtureIndex)
    index.conn = sqlite3.connect(test_config.indexer.db_path, isolation_level=None)
    index._created = 1_800_000_000
    # The listed title is held and the library names another TVDB id for it.
    index.episodes(index.item("Invented Shelf", kind="show", year=2010, tmdb="7010", tvdb="6010"), 1, [1])
    # A held show of the listed title's name and year, known by a TVDB id of its own.
    index.episodes(index.item("Invented Double", kind="show", year=2013, tvdb="6013"), 1, [1])
    index.conn.close()
    follows = ((5010, "Invented Shelf", 2010), (5011, "Invented Card", 2011), (5012, "Invented Asked", 2012))
    with closing(build_acquire_store(test_config.acquire)) as acquire:
        for tvdb_id, title, year in (*follows, (5013, "Invented Double", 2013)):
            acquire.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=tvdb_id), title=title, added_at=1, year=year))
        # Another row, one season asked once, holds both ids of the third.
        asked = acquire.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=7012, tvdb_id=6012), title="Elsewhere", added_at=1)
        )
        with closing(sqlite3.connect(test_config.acquire.db_path)) as conn, conn:
            conn.execute("UPDATE followed_series SET scope = 'request' WHERE id = ?", (asked,))
        acquire.suggestions.replace_deck(
            [
                SuggestionRow(
                    provider="trakt",
                    provider_id="card",
                    kind="show",
                    title="card",
                    year=2011,
                    rating=None,
                    poster=None,
                    reason="similar_to_owned",
                    seed_key="tmdb:1",
                    refreshed_at=1,
                    external_ids={"tmdb": "7011", "tvdb": "6011"},
                )
            ]
        )
    rows = _read(accounts, "admin", "/people/1/titles")["items"]
    assert {int(row["ids"]["tmdb"]) for row in rows if row["followed"]} == set()
