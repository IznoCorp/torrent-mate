"""A title and a synopsis read in one language, nothing overlaid, and a silence never read as none."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.api.metadata._tvdb_parsers import knows_language
from personalscraper.api.metadata._tvdb_texts import EpisodeText, ProviderText
from personalscraper.core._contracts import ApiError
from tests.unit.test_tvdb_text_repair import _answer, _client


def _refusal(status: int) -> ApiError:
    """What the transport raises.

    Args:
        status: The HTTP status.

    Returns:
        It.
    """
    return ApiError(provider="tvdb", http_status=status, message="no")


def test_a_series_is_read_in_the_language_asked() -> None:
    """The default language is the record's own, and no translation is laid over it."""
    transport = MagicMock()
    transport.get.side_effect = [
        _answer({"name": "Invented", "overview": "One\r\ntwo. "}),
        _answer({"name": "Inventée", "overview": None}),
    ]
    client = _client(transport)

    assert client.series_text(7, None) == ProviderText("Invented", "One\ntwo.")
    assert client.series_text(7, "fra") == ProviderText("Inventée", "")
    assert [call.args[0] for call in transport.get.call_args_list] == [
        "/series/7/extended",
        "/series/7/translations/fra",
    ]


def test_a_language_with_no_text_is_empty_and_an_outage_raises() -> None:
    """A 404 is an answer; anything else is not."""
    transport = MagicMock()
    transport.get.side_effect = _refusal(404)
    client = _client(transport)

    assert client.series_text(7, "fra") == ProviderText()
    assert client.episode_texts(7, "fra") == []
    with pytest.raises(ApiError):
        client.series_text(7, None)
    transport.get.side_effect = _refusal(500)
    with pytest.raises(ApiError):
        client.series_text(7, "fra")
    with pytest.raises(ApiError):
        client.episode_texts(7, "fra")


def test_the_episodes_carry_their_id_and_number() -> None:
    """One entry per episode placed in a season."""
    transport = MagicMock()
    transport.get.return_value = _answer(
        {"episodes": [{"id": 31, "seasonNumber": 2, "number": 4, "name": "Invented", "overview": "Words."}]}
    )

    assert _client(transport).episode_texts(7, None) == [EpisodeText("31", 2, 4, ProviderText("Invented", "Words."))]


@pytest.mark.parametrize(("code", "known"), [("fr-FR", True), ("de", True), ("fra", True), ("sv-SE", False)])
def test_a_language_read_as_english_by_default_is_not_known(code: str, known: bool) -> None:
    """The fault came from such a default."""
    assert knows_language(code) is known
