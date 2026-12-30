"""A provider's text enters without the characters nobody sees.

WHAT IT PAYS FOR. TMDB serves one title behind a left-to-right mark: the film's folder took it, and the library filed
the film after Z (production's data, 2026-12-30).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.api.metadata.omdb import OMDbAdapter
from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.api.metadata.trakt import TraktClient
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.api.transport._auth import NoAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import TransportPolicy
from personalscraper.core.event_bus import EventBus
from personalscraper.core.visible_text import visible


def _answer(*, visible_text: bool) -> object:
    """What a transport hands on of one answer holding invisible characters."""
    policy = TransportPolicy(provider_name="t", base_url="https://t.example", auth=NoAuth(), visible_text=visible_text)
    transport = HttpTransport(policy, event_bus=EventBus())
    response = MagicMock(ok=True, status_code=200)
    response.json.return_value = {"title": "\u200eLe Titre", "genres": [{"name": "Dra\ufeffme"}], "id": 7, "date": None}
    transport._session.request = MagicMock(return_value=response)  # type: ignore[method-assign]
    return transport.get("/one")


def test_every_text_of_an_answer_is_cleaned_where_its_policy_asks() -> None:
    """The texts at any depth lose them, the rest is untouched; a tracker's answer is left as it came."""
    assert _answer(visible_text=True) == {"title": "Le Titre", "genres": [{"name": "Drame"}], "id": 7, "date": None}
    assert _answer(visible_text=False)["title"] == "\u200eLe Titre"  # type: ignore[index]


@pytest.mark.parametrize("client", [TMDBClient, TVDBClient, TraktClient, OMDbAdapter])
def test_every_metadata_provider_asks_it(client: type) -> None:
    """The four providers whose titles name folders, cards and episodes."""
    assert client.policy("key").visible_text is True


def test_a_joiner_is_kept() -> None:
    """The two joiners shape what is read, in Persian or in an emoji."""
    assert (
        visible("\u200b\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645\u2060")
        == "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"
    )
