"""Rules of « Découvrir » for each account, played against the real server; the metadata provider is the double.

A follow known by its TVDB id alone is joined to the listed title, the recommendation sources are listed to who reads
the configuration, and a reader's deck holds the cards a page may serve it.
"""

from __future__ import annotations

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
