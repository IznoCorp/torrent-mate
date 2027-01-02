"""A medium's trailer is asked in the sheet's language, then in English: a show with an English one alone has it."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.api.metadata.tmdb import TMDBClient


class _Transport:
    """Answers one body, and remembers the languages asked for the videos."""

    def __init__(self, videos: list[dict[str, Any]]) -> None:
        """Hold the videos."""
        self.videos = videos
        self.asked: list[object] = []

    def get(self, path: str, params: dict[str, object] | None = None) -> dict[str, Any]:
        """Answer the medium."""
        self.asked.append((params or {}).get("include_video_language"))
        return {"id": 9, "title": "F", "name": "F", "videos": {"results": list(self.videos)}}


def _trailer(key: str, language: str | None, name: str = "Trailer") -> dict[str, Any]:
    """One trailer, as TMDB lists it."""
    return {"type": "Trailer", "site": "YouTube", "key": key, "name": name, "iso_639_1": language}


@pytest.mark.parametrize("read", ["get_movie", "get_tv"])
@pytest.mark.parametrize(
    ("videos", "kept"),
    [
        ([_trailer("english", "en")], "english"),
        ([_trailer("english", "en"), _trailer("french", "fr"), _trailer("later", "fr")], "french"),
        ([_trailer("english", "en"), _trailer("subtitled", "en", "Trailer VOSTFR")], "subtitled"),
        ([_trailer("subtitled", "fr", "Bande-annonce VOST"), _trailer("dubbed", "fr", "Bande-annonce VF")], "dubbed"),
        ([_trailer("silent", None), _trailer("english", "en")], "english"),
    ],
    ids=[
        "english alone",
        "french first",
        "subtitled before english",
        "dubbed before subtitled",
        "a language before none",
    ],
)
def test_the_trailer_is_the_sheet_s_language_s_then_english(read: str, videos: list[dict[str, Any]], kept: str) -> None:
    """One call asks every language, and the sheet's own comes first."""
    transport = _Transport(videos)

    details = getattr(TMDBClient(transport), read)(9)  # type: ignore[arg-type]

    assert details.trailer_url == f"https://www.youtube.com/watch?v={kept}"
    assert transport.asked == ["fr,en,null"]


def test_the_other_trailers_follow_in_the_same_order() -> None:
    """A removed one is passed over for the next: dubbed, subtitled, then English."""
    videos = [_trailer("english", "en"), _trailer("subtitled", "fr", "Bande-annonce VOST"), _trailer("dubbed", "fr")]

    details = TMDBClient(_Transport(videos)).get_movie(9)  # type: ignore[arg-type]

    assert [details.trailer_url, *(one.url for one in details.next_trailers)] == [
        f"https://www.youtube.com/watch?v={key}" for key in ("dubbed", "subtitled", "english")
    ]
    assert [(one.name, one.language) for one in details.next_trailers] == [
        ("Bande-annonce VOST", "fr"),
        ("Trailer", "en"),
    ]
