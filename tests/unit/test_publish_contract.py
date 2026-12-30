"""The publisher's contract (``api/tracker/_publish.py``).

What a tracker wrote is shown on the operator's row: :func:`clean_words` makes it plain, short text
that carries no URL and no secret.
"""

from __future__ import annotations

import dataclasses
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.tracker._publish import (
    DraftKeeper,
    NotSent,
    Publication,
    PublicationRules,
    Published,
    Refused,
    TorrentPublisher,
    Unanswered,
    clean_words,
)
from personalscraper.api.tracker.c411_publish import C411Publisher
from personalscraper.api.tracker.digitalcore_publish import DigitalCorePublisher
from personalscraper.api.tracker.draupnirr_publish import DraupnirrPublisher
from personalscraper.api.tracker.v3x_publish import V3xPublisher
from personalscraper.api.transport import _http
from personalscraper.api.transport._http import FormAnswer
from personalscraper.core.event_bus import EventBus

KEY = "SENTINEL-upload-key-4f1c9a"
PASSKEY = "PLANTED0123456789abcdef0123456789abcdef"


def test_an_html_page_becomes_at_most_300_characters_of_text() -> None:
    """A gateway's page is read as words: no tag, no script, no style."""
    page = (
        "<!DOCTYPE html><html><head><title>502 Bad Gateway</title>"
        "<style>body { color: red; }</style><script>alert('x')</script></head>"
        "<body><!-- upstream: 10.0.0.1 --><h1>Bad&nbsp;Gateway</h1>\n<p>" + "word " * 200 + "</p></body></html>"
    )

    words = clean_words(page, ())

    assert words.startswith("502 Bad Gateway Bad Gateway word word")
    assert len(words) <= 300
    for leftover in ("<", ">", "color", "alert", "upstream", "10.0.0.1", "\n", "  "):
        assert leftover not in words


def test_two_blocks_stay_two_words() -> None:
    """A heading and its paragraph are not glued together; an inline tag glues nothing apart."""
    page = "<h1>Duplicate</h1><p>Already<br/>here, <b>re</b>fused</p><ul><li>one</li><li>two</li></ul>"

    assert clean_words(page, ()) == "Duplicate Already here, refused one two"


def test_a_page_cut_in_the_middle_of_a_tag_or_a_script_leaves_no_markup() -> None:
    """An unterminated element is dropped to the end."""
    assert clean_words('refused <a href="x', ()) == "refused"
    assert clean_words("refused <script>var k = 1;", ()) == "refused"


def test_escaped_markup_is_markup_too() -> None:
    """Entities are decoded before the tags are dropped."""
    assert clean_words("&lt;b&gt;Duplicate&lt;/b&gt; &amp; refused", ()) == "Duplicate & refused"


def test_a_plain_sentence_is_kept_as_it_is() -> None:
    """A less-than sign alone is not a tag."""
    assert clean_words("The size is < 10 MB: refused (duplicate).", ()) == "The size is < 10 MB: refused (duplicate)."


def test_control_and_invisible_characters_are_dropped() -> None:
    """Terminal escapes, null bytes and direction overrides do not reach the row."""
    assert clean_words("du\x00pli\x07ca\u202ete\u200b\r\n\tfound\x1b[31m", ()) == "duplicate found[31m"


@pytest.mark.parametrize(
    "url",
    [
        f"https://tracker.example/announce/{PASSKEY}",
        "http://tracker.example/rules?apikey=unknown",
        "udp://tracker.example:80/announce",
        f"magnet:?xt=urn:btih:{PASSKEY}",
        "www.tracker.example/help",
        "HTTPS://TRACKER.EXAMPLE/A",
    ],
)
def test_every_url_is_removed(url: str) -> None:
    """Known secret or not: a URL has no place in the words."""
    assert clean_words(f"see {url} first", ()) == "see first"


@pytest.mark.parametrize(
    "text",
    [
        f"key {KEY} refused",
        f"key {KEY.upper()} refused",
        f"key {KEY[:8]}<b></b>{KEY[8:]} refused",
        f"key {KEY[:8]}\u200b{KEY[8:]} refused",
        f"key {KEY.replace('-', '&#45;')} refused",
    ],
)
def test_a_known_secret_is_removed_however_it_is_written(text: str) -> None:
    """Split by a tag or an invisible character, or written as entities."""
    assert clean_words(text, [KEY]) == "key refused"


def test_every_secret_is_removed_and_an_empty_one_removes_nothing() -> None:
    """A secret contained in another does not leave the rest of it behind."""
    assert clean_words(f"{PASSKEY} and {PASSKEY}-suffix", ["", PASSKEY, f"{PASSKEY}-suffix"]) == "and"


def test_a_secret_across_the_300th_character_leaves_no_piece_of_itself() -> None:
    """Secrets go before the cut, never after."""
    words = clean_words("a" * 290 + " " + KEY, [KEY])

    assert words == "a" * 290


def test_a_refusal_carries_its_words() -> None:
    """The words are the exception's text and its ``words``."""
    refused = Refused("duplicate_content")

    assert refused.words == "duplicate_content"
    assert str(refused) == "duplicate_content"


def test_the_two_silences_are_the_transports_own() -> None:
    """A publisher lets them through: one pair of classes, not two."""
    assert NotSent is _http.NotSent
    assert Unanswered is _http.Unanswered


def test_the_torrent_never_shows_in_a_publications_repr() -> None:
    """Its announce URL carries the passkey: a logged publication must not."""
    publication = Publication(
        title="Some.Release.2020.1080p.WEB-DL-GRP",
        category="movies",
        language="MULTI",
        source="WEB-DL",
        resolution="1080p",
        nfo=b"nfo",
        description="A description of twenty characters.",
        files=(("Some.Release.mkv", 1),),
    )
    assert publication.torrent is None, "the sheet is checked before the torrent is built"

    built = dataclasses.replace(publication, torrent=f"https://tracker.example/{PASSKEY}".encode())

    assert PASSKEY not in repr(built)


def test_a_publisher_is_recognised_by_what_it_does() -> None:
    """The capability is structural, like the tracker clients' others."""

    class _Publisher:
        rules = PublicationRules(
            source_tag="T",
            piece_sizes=((None, 16 * 1024 * 1024),),
            max_torrent_bytes=10_000_000,
            max_nfo_bytes=3_000_000,
            seeds_first=True,
        )

        def announce_url(self) -> str:
            return "https://tracker.example/announce"

        def check(self, publication: Publication) -> tuple[str, ...]:
            return ()

        def send(self, publication: Publication) -> Published:
            return Published()

        def fetch(self, published: Published) -> bytes:
            return b""

    assert isinstance(_Publisher(), TorrentPublisher)
    assert not isinstance(object(), TorrentPublisher)
    assert Published() == Published(site_id=None, info_hash=None)


def test_c411_keeps_drafts() -> None:
    """C411's drafts are written since P19: its publisher is both a publisher and a draft keeper."""
    publisher = C411Publisher(upload_key=None, passkey=None, event_bus=EventBus())

    assert isinstance(publisher, TorrentPublisher)
    assert isinstance(publisher, DraftKeeper)


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ('{"error": "the name is taken"}', "the name is taken"),
        ('{"message": "the name is taken"}', "the name is taken"),
        ('"the name is taken"', "the name is taken"),
        ("<p>the name is taken</p>", "the name is taken"),
        ('{"error": "key s3cret refused"}', "key refused"),
    ],
)
def test_every_tracker_s_refusal_is_told_in_its_words(body: str, said: str) -> None:
    """A 4xx says that nothing is online, in the site's own words and without a key; a 5xx proves nothing."""
    publishers = (
        C411Publisher(upload_key="s3cret", passkey="pass", event_bus=EventBus()),
        DigitalCorePublisher(api_key="s3cret", passkey="pass", event_bus=EventBus()),
        DraupnirrPublisher(api_key="s3cret", event_bus=EventBus()),
        V3xPublisher(upload_key="s3cret", passkey="pass", event_bus=EventBus()),
    )
    for publisher in publishers:
        for status, error in ((422, Refused), (503, Unanswered)):
            site = MagicMock()
            site.post_form_once.return_value = FormAnswer(status=status, body=body)
            with (
                patch.object(publisher, "_transport", site),
                patch.object(publisher, "_issues", return_value=()),
                patch.multiple(publisher, **{one: _anything for one in _PARTS if hasattr(publisher, one)}),
                pytest.raises(error) as refused,
            ):
                publisher.send(_SENT)
            if isinstance(refused.value, Refused):
                assert refused.value.words == said


#: What each publisher makes of the sheet before sending it: no part of what is tested here.
_PARTS = ("_options", "_category_id", "_film_id", "_nfo", "_medium_link", "_fields", "_files")
_SENT = Publication(
    title="Quiet.Quay.2024.1080p-GRP",
    category="movies",
    language="VFF",
    source="WEB-DL",
    resolution="1080p",
    nfo=b"",
    description="",
    files=(),
    torrent=b"torrent",
)


def _anything(*_args: object, **_kwargs: object) -> dict[str, str]:
    """Stand for a part of the sheet."""
    return {}
