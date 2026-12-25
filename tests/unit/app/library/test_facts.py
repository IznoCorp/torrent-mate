"""Provider facts mapped onto the contract's closed tokens."""

from __future__ import annotations

import pytest

from personalscraper.api.metadata._base import ArtworkItem, MediaDetails
from personalscraper.api.metadata.tvdb import ProviderTitleUnreadableError
from personalscraper.app.library.facts import (
    GenreId,
    MediaStatus,
    fetch_details,
    genres_of,
    hero_of,
    https_url,
    status_of,
    trailer_key_of,
)
from tests._tvdb_titles import REPAIRED_OVERVIEW, UNREADABLE_ID, UNREADABLE_TITLE, scripted_tvdb_client


def test_tmdb_genres_are_read_by_id() -> None:
    """TMDB's localised names are ignored; its ids name the tokens, unknown ids are dropped."""
    details = MediaDetails(provider="tmdb", provider_id="1", genres=["Drame", "Soap"], genre_ids=[18, 10766, 10765])

    assert genres_of(details) == (GenreId.DRAMA, GenreId.SCI_FI_FANTASY)


def test_tvdb_genres_are_read_by_name() -> None:
    """TVDB's names, English or French, accents and case ignored; duplicates kept once."""
    details = MediaDetails(
        provider="tvdb", provider_id="1", genres=["Science Fiction", "Com\u00e9die", "Comedy", "Soap"]
    )

    assert genres_of(details) == (GenreId.SCIENCE_FICTION, GenreId.COMEDY)


def test_statuses() -> None:
    """TMDB's and TVDB's status names map to the tokens; an unknown one says nothing."""

    def status(raw: str | None) -> MediaStatus | None:
        return status_of(MediaDetails(provider="tmdb", provider_id="1", series_status=raw))

    assert status("Returning Series") is MediaStatus.CONTINUING
    assert status("Continuing") is MediaStatus.CONTINUING
    assert status("Ended") is MediaStatus.ENDED
    assert status("Canceled") is MediaStatus.CANCELED
    assert status("Upcoming") is MediaStatus.PLANNED
    assert status("In Production") is MediaStatus.IN_PRODUCTION
    assert status("Pilot") is None
    assert status(None) is None


def test_trailer_key() -> None:
    """The YouTube key is read out of the trailer URL."""

    def key(url: str | None) -> str | None:
        return trailer_key_of(MediaDetails(provider="tmdb", provider_id="1", trailer_url=url))

    assert key("https://www.youtube.com/watch?v=0xbBLJ1WGwQ") == "0xbBLJ1WGwQ"
    assert key("https://youtu.be/0xbBLJ1WGwQ") == "0xbBLJ1WGwQ"
    assert key("https://vimeo.com/1") is None
    assert key(None) is None


def test_hero_falls_back_to_the_top_level_backdrop() -> None:
    """The first backdrop image, else the provider's top-level backdrop."""
    with_image = MediaDetails(
        provider="tmdb",
        provider_id="1",
        images=[ArtworkItem(type="backdrop", url="https://a/b.jpg")],
        primary_backdrop_url="https://a/top.jpg",
    )
    without = MediaDetails(provider="tmdb", provider_id="1", primary_backdrop_url="https://a/top.jpg")

    assert hero_of(with_image) == "https://a/b.jpg"
    assert hero_of(without) == "https://a/top.jpg"
    assert hero_of(MediaDetails(provider="tmdb", provider_id="1")) is None


def test_a_plain_http_address_is_served_over_https() -> None:
    """Only the scheme changes; an https address, another scheme, an empty one and ``None`` are left alone."""
    assert https_url("http://image.tmdb.org/t/p/w342/a.jpg") == "https://image.tmdb.org/t/p/w342/a.jpg"
    assert https_url("HTTP://artworks.thetvdb.com/b.jpg") == "https://artworks.thetvdb.com/b.jpg"
    assert https_url("https://image.tmdb.org/a.jpg") == "https://image.tmdb.org/a.jpg"
    assert https_url("/api/v1/media/tmdb/1/poster") == "/api/v1/media/tmdb/1/poster"
    assert https_url("") == ""
    assert https_url(None) is None


@pytest.mark.parametrize("kind", ["show", None])
def test_a_sheet_reads_a_title_served_corrupted_as_served(kind: str | None) -> None:
    """A sheet is shown, never filed: TVDB is asked in the ``AS_SERVED`` mode, never answered as down (503).

    A real ``TVDBClient`` over a scripted transport serves the show's title corrupted with no clean translation;
    the strict getter, asked afterwards, still refuses it.

    # mutant: the ``AS_SERVED`` mode dropped around the call of ``fetch_details`` (``provider.unavailable``).
    """
    client = scripted_tvdb_client()

    details, answered = fetch_details(client, "tvdb", str(UNREADABLE_ID), kind)  # type: ignore[arg-type]

    assert (details.title, details.overview, answered) == (UNREADABLE_TITLE, REPAIRED_OVERVIEW, "show")
    with pytest.raises(ProviderTitleUnreadableError):
        client.get_tv(UNREADABLE_ID)
