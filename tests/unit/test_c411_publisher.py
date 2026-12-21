"""C411's publisher: the rules, the request, and what each answer means.

No request leaves the machine: ``responses`` serves every answer, and the bodies are the documented
ones (``docs/reference/c411-api.md``, « Options » and « Upload »), the success and refusal shapes
being those TorrentMaker reads. The keys are planted values.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
import responses

from personalscraper.api.torrent._create import piece_length_for
from personalscraper.api.tracker._publish import (
    AudioTrack,
    NotSent,
    Publication,
    Published,
    Refused,
    ReleaseNamer,
    RulesUnread,
    TorrentPublisher,
    Unanswered,
)
from personalscraper.api.tracker.c411 import C411Client
from personalscraper.api.tracker.c411_publish import _SUBCATEGORIES, C411Publisher
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.conf import ids as CID
from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.core.circuit import CircuitBreakerOpened
from personalscraper.core.event_bus import EventBus

BASE = "https://c411.org"
UPLOAD_URL = f"{BASE}/api/torrents"
UPLOAD_KEY = "PLANTEDc411upload2222222cccc"
PASSKEY = "PLANTEDc411pass3333333dddd"
ENV = {"C411_UPLOAD_API_KEY": UPLOAD_KEY, "C411_PASSKEY": PASSKEY}

TORRENT = b"d4:infod6:lengthi1eee"
NFO = b"General\nComplete name : Great.Film.mkv\n"
DESCRIPTION = "[center]Great Film (2024)[/center] A film about a film."

FILM = "Great.Film.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.5.1.x265-GRP"

_GIB = 1024**3
_MIB = 1024**2


def _value(identifier: int, value: str, slug: str) -> dict[str, Any]:
    return {"id": identifier, "value": value, "slug": slug, "sortOrder": identifier}


def _kind(identifier: int, name: str, slug: str, multiple: bool, values: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": identifier,
        "name": name,
        "slug": slug,
        "allowsMultiple": multiple,
        "isRequired": True,
        "sortOrder": identifier,
        "values": values,
    }


#: The documented option types and values; the slugs of seasons above 30 and episodes above 20 are
#: the documented ones, their ids are made up (the document says they are read from the endpoint).
OPTIONS: dict[str, Any] = {
    "data": [
        _kind(
            1,
            "Langue",
            "langue",
            True,
            [
                _value(1, "Anglais", "anglais"),
                _value(2, "Fran\u00e7ais (VFF/TrueFrench)", "francais-vff-truefrench"),
                _value(4, "Multi (Fran\u00e7ais inclus)", "multi-francais-inclus"),
                _value(5, "Multi (Qu\u00e9becois inclus)", "multi-quebecois-inclus"),
                _value(6, "Qu\u00e9becois (VFQ/French)", "quebecois-vfq-french"),
                _value(8, "VOSTFR", "vostfr"),
                _value(422, "Multi VF2 (FR + QC inclus)", "multi-vf2"),
            ],
        ),
        _kind(
            2,
            "Qualit\u00e9",
            "qualite",
            False,
            [
                _value(10, "BluRay 4K", "bluray-4k"),
                _value(11, "BluRay Full", "bluray-full"),
                _value(12, "BluRay Remux", "bluray-remux"),
                _value(24, "WEB-DL", "web-dl"),
                _value(25, "WEB-DL 1080", "web-dl-1080"),
                _value(26, "WEB-DL 4K", "web-dl-4k"),
                _value(413, "Bluray.HDLight 1080", "bluray-hdlight-1080"),
            ],
        ),
        _kind(
            7,
            "Saison",
            "saison",
            False,
            [
                _value(119, "Hors saison", "hors-saison"),
                _value(121, "Saison 01", "saison-01"),
                _value(122, "Saison 02", "saison-02"),
                _value(901, "Saison 31", "saison-31"),
            ],
        ),
        _kind(
            6,
            "\u00c9pisode",
            "episode",
            False,
            [
                _value(96, "Saison compl\u00e8te", "saison-complete"),
                _value(99, "\u00c9pisode 03", "episode-03"),
                _value(902, "\u00c9pisode 21", "episode-21"),
            ],
        ),
    ]
}


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the publisher's request spacing: nothing here reaches a tracker."""
    monkeypatch.setattr(RateLimiter, "acquire", lambda self: None)


@pytest.fixture
def http() -> Iterator[responses.RequestsMock]:
    """Serve the answers; a request nothing serves fails the test."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        yield mock


def _publisher(env: dict[str, str] | None = None) -> C411Publisher:
    return C411Publisher.from_env(ENV if env is None else env, event_bus=EventBus())


def _publication(
    title: str = FILM,
    *,
    category: str = CID.MOVIES,
    language: str = "MULTI",
    source: str = "BluRay",
    resolution: str | None = "1080p",
    season: int | None = None,
    episode: int | None = None,
    torrent: bytes | None = TORRENT,
) -> Publication:
    return Publication(
        title=title,
        category=category,
        language=language,
        source=source,
        resolution=resolution,
        nfo=NFO,
        description=DESCRIPTION,
        files=((f"{title}.mkv", 1),),
        season=season,
        episode=episode,
        torrent=torrent,
    )


def _serve_options(http: responses.RequestsMock, subcategory: int, **answer: Any) -> None:
    http.get(f"{BASE}/api/categories/{subcategory}/options", **(answer or {"json": OPTIONS}))


def _posts(http: responses.RequestsMock) -> list[Any]:
    return [call for call in http.calls if call.request.method == "POST"]


def _parts(request: Any) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    """Split a multipart request into its text fields and its files."""
    head = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
    message = BytesParser(policy=email_policy).parsebytes(head + request.body)
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    for part in message.iter_parts():
        name = str(part.get_param("name", header="content-disposition"))
        content = part.get_payload(decode=True)
        assert isinstance(content, bytes)
        filename = part.get_filename()
        if filename is None:
            fields[name] = content.decode("utf-8")
        else:
            files[name] = (filename, content)
    return fields, files


# -- The rules ---------------------------------------------------------------


def test_it_is_a_torrent_publisher() -> None:
    """The publisher offers the contract's five members."""
    assert isinstance(_publisher(), TorrentPublisher)


def test_the_rules_are_c411_s() -> None:
    """The source tag, the file limits and the seeding order."""
    rules = _publisher().rules

    assert rules.source_tag == "C411"
    assert rules.max_torrent_bytes == 10_000_000
    assert rules.max_nfo_bytes == 3_000_000
    assert rules.seeds_first is True
    assert rules.description_language == "fr"


@pytest.mark.parametrize(
    ("total", "piece"),
    [
        (_GIB - 1, _MIB),
        (_GIB, 2 * _MIB),
        (2 * _GIB, 4 * _MIB),
        (3 * _GIB - 1, 4 * _MIB),
        (3 * _GIB, 8 * _MIB),
        (8 * _GIB - 1, 8 * _MIB),
        (8 * _GIB, 16 * _MIB),
    ],
)
def test_the_piece_table_is_the_document_s(total: int, piece: int) -> None:
    """Under 1 GB 1 MB, under 2 GB 2 MB, under 3 GB 4 MB, under 8 GB 8 MB, else 16 MB."""
    assert piece_length_for(total, _publisher().rules.piece_sizes) == piece


def test_the_announce_url_carries_the_passkey() -> None:
    """The unsigned base URL, for a torrent made to be uploaded."""
    publisher = _publisher()

    assert publisher.announce_url() == f"{BASE}/announce/{PASSKEY}"
    assert PASSKEY not in repr(publisher)
    assert UPLOAD_KEY not in repr(publisher)


def test_the_site_s_own_torrent_is_not_fetched() -> None:
    """C411's answer gives no hash and no file is documented: nothing to fetch."""
    with pytest.raises(NotImplementedError):
        _publisher().fetch(Published(site_id="1"))


# -- The request --------------------------------------------------------------


@pytest.mark.parametrize(
    ("publication", "subcategory", "options"),
    [
        (_publication(), 6, {"1": [4], "2": 413}),
        (
            _publication(
                "Some.Show.S02E03.FRENCH.1080p.WEB.H264-GRP",
                category=CID.TV_SHOWS,
                language="FRENCH",
                source="WEB",
                season=2,
                episode=3,
            ),
            7,
            {"1": [2], "2": 25, "7": 122, "6": 99},
        ),
        (
            _publication(
                "Some.Show.S02.VOSTFR.2160p.WEB-DL.H265-GRP",
                category=CID.TV_SHOWS,
                language="VOSTFR",
                source="WEB-DL",
                resolution="2160p",
                season=2,
            ),
            7,
            {"1": [8], "2": 26, "7": 122, "6": 96},
        ),
        (
            _publication(
                "Some.Toon.S01.MULTi.VFQ.1080p.BluRay.REMUX.AVC-GRP",
                category=CID.TV_SHOWS_ANIMATION,
                season=1,
            ),
            2,
            {"1": [5], "2": 12, "7": 121, "6": 96},
        ),
    ],
    ids=["film", "episode", "season", "animated-series"],
)
def test_the_request_s_parts_are_the_documented_fields(
    http: responses.RequestsMock, publication: Publication, subcategory: int, options: dict[str, Any]
) -> None:
    """The two files and the five fields, the options read just before the sending."""
    _serve_options(http, subcategory)
    http.post(UPLOAD_URL, json={"data": {"id": 1234, "slug": "great-film"}})

    _publisher().send(publication)

    assert [call.request.method for call in http.calls] == ["GET", "POST"]
    request = http.calls[1].request
    assert request.url == UPLOAD_URL
    assert request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert http.calls[0].request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert UPLOAD_KEY not in http.calls[0].request.url
    fields, files = _parts(request)
    assert json.loads(fields.pop("options")) == options
    assert fields == {
        "title": publication.title,
        "description": DESCRIPTION,
        "categoryId": "1",
        "subcategoryId": str(subcategory),
    }
    assert files == {
        "torrent": (f"{publication.title}.torrent", TORRENT),
        "nfo": (f"{publication.title}.nfo", NFO),
    }


REPORT = "General\nComplete name : Great.Film.mkv\n\nVideo\nFormat : HEVC\n\nAudio\nFormat : E-AC-3\n"


def test_the_mediainfo_report_travels_as_the_upload_page_s_file(http: responses.RequestsMock) -> None:
    """C411's page sends the report as a ``mediainfo`` file of plain text, its origin the uploader."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, json={"data": {"id": 1234}})

    _publisher().send(replace(_publication(), mediainfo=REPORT))

    fields, files = _parts(http.calls[1].request)
    assert fields["mediainfoOrigin"] == "uploader"
    assert files["mediainfo"] == ("mediainfo.txt", REPORT.encode())
    assert files["nfo"] == (f"{FILM}.nfo", NFO)


def test_the_poster_travels_as_the_upload_page_s_custom_poster_url(http: responses.RequestsMock) -> None:
    """Without TMDB data the page asks a direct link to an image: its ``customPosterUrl`` field."""
    poster = "https://image.tmdb.org/t/p/w500/abc123.jpg"
    _serve_options(http, 6)
    http.post(UPLOAD_URL, json={"data": {"id": 1234}})

    _publisher().send(replace(_publication(), poster_url=poster))

    fields, _files = _parts(http.calls[1].request)
    assert fields["customPosterUrl"] == poster


def test_no_poster_sends_no_custom_poster_url(http: responses.RequestsMock) -> None:
    """The field is the page's answer to a missing cover: with no poster it is absent, never empty."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, json={"data": {"id": 1234}})

    _publisher().send(_publication())

    fields, _files = _parts(http.calls[1].request)
    assert "customPosterUrl" not in fields


def test_a_season_above_30_and_an_episode_above_20_take_the_id_the_options_give(
    http: responses.RequestsMock,
) -> None:
    """Their ids follow no rule: they are the ones the endpoint answers."""
    _serve_options(http, 7)
    http.post(UPLOAD_URL, json={})
    publication = _publication(
        "Some.Show.S31E21.FRENCH.1080p.WEB.H264-GRP",
        category=CID.TV_SHOWS,
        language="FRENCH",
        source="WEB",
        season=31,
        episode=21,
    )

    _publisher().send(publication)

    options = json.loads(_parts(_posts(http)[0].request)[0]["options"])
    assert (options["7"], options["6"]) == (901, 902)


@pytest.mark.parametrize(
    ("category", "subcategory"),
    [
        (CID.MOVIES, 6),
        (CID.MOVIES_ANIMATION, 1),
        (CID.MOVIES_DOCUMENTARY, 4),
        (CID.STANDUP, 8),
        (CID.THEATER, 8),
        (CID.TV_SHOWS, 7),
        (CID.TV_SHOWS_ANIMATION, 2),
        (CID.ANIME, 2),
        (CID.TV_SHOWS_DOCUMENTARY, 57),
        (CID.TV_PROGRAMS, 5),
    ],
)
def test_each_library_category_has_its_sub_category(
    http: responses.RequestsMock, category: str, subcategory: int
) -> None:
    """The options are asked of the sub-category the library's category maps to."""
    _serve_options(http, subcategory)

    assert _publisher().check(_publication(category=category, torrent=None)) == ()


@pytest.mark.parametrize(
    ("title", "language", "source", "resolution", "options"),
    [
        ("F.2024.TRUEFRENCH.2160p.UHD.BluRay.x265-G", "TRUEFRENCH", "UHD.BluRay", "2160p", {"1": [2], "2": 10}),
        ("F.2024.VFQ.1080p.BluRay.BDMV.AVC-G", "VFQ", "BluRay", "1080p", {"1": [6], "2": 11}),
        ("F.2024.MULTi.VF2.WEB.H264-G", "MULTI", "WEB", None, {"1": [422], "2": 24}),
        ("F.2024.MULTi.VFF.VFQ.4K.WEB.H265-G", "MULTI", "WEB", "4K", {"1": [422], "2": 26}),
        ("F.2024.MULTi.TRUEFRENCH.VFQ.1080p.WEB.H264-G", "MULTI", "WEB", "1080p", {"1": [422], "2": 25}),
        ("F.2024.MULTi.VFF.1080p.WEB.H264-G", "MULTI", "WEB", "1080p", {"1": [4], "2": 25}),
        ("F.2024.MULTi.VFQ.1080p.WEB.H264-G", "MULTI", "WEB", "1080p", {"1": [5], "2": 25}),
        ("F.2024.SUBFRENCH.1080p.WEBDL.H264-G", "SUBFRENCH", "WEBDL", "1080p", {"1": [8], "2": 25}),
    ],
)
def test_the_name_s_tags_become_the_options(
    http: responses.RequestsMock,
    title: str,
    language: str,
    source: str,
    resolution: str | None,
    options: dict[str, Any],
) -> None:
    """Language and quality are the name's, in C411's words."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, json={})

    _publisher().send(_publication(title, language=language, source=source, resolution=resolution))

    assert json.loads(_parts(_posts(http)[0].request)[0]["options"]) == options


# -- What stops it before the tracker is asked ---------------------------------


@pytest.mark.parametrize(
    ("publication", "issue"),
    [
        (_publication(category=CID.AUDIOBOOKS), "category_unknown"),
        (_publication(category="concerts_perso"), "category_unknown"),
        (_publication(language="VO"), "language_unknown"),
        (_publication(language=""), "language_unknown"),
        (_publication("F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-TFA"), "banned_team"),
        (_publication("F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-k0RE"), "banned_team"),
        (_publication("F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-Firesoul64"), "banned_team"),
        (_publication("F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-AMEN"), "banned_team"),
        (_publication("F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-BOUC"), "banned_team"),
        (_publication("F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-BOUBA"), "banned_team"),
    ],
)
def test_what_c411_does_not_take_is_said_without_asking_it(
    http: responses.RequestsMock, publication: Publication, issue: str
) -> None:
    """An issue the name or the category shows needs no request, and nothing is sent."""
    publisher = _publisher()

    assert publisher.check(publication) == (issue,)
    with pytest.raises(NotSent):
        publisher.send(publication)
    assert len(http.calls) == 0


@pytest.mark.parametrize(
    "title",
    [
        "Amen.2002.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-GRP",
        "F.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.x265-Tsundere-Raws",
    ],
)
def test_a_title_word_is_not_a_banned_team(http: responses.RequestsMock, title: str) -> None:
    """The team is what closes the name."""
    _serve_options(http, 6)

    assert _publisher().check(_publication(title)) == ()


#: The name C411 refused on 2026-12-10, « Erreur de nommage », for its two faults.
REFUSED = "Lupin.2021.S04.FRENCH.1080p.WEB.H265-SUPPLY"


def test_a_name_c411_refuses_is_said_without_asking_it(http: responses.RequestsMock) -> None:
    """``FRENCH`` and no audio codec: both said by the check, before any request."""
    publication = _publication(REFUSED, category=CID.TV_SHOWS, language="FRENCH", source="WEB", season=4)

    assert _publisher().check(publication) == ("language_unknown", "audio_codec_unknown")
    assert len(http.calls) == 0


def test_the_name_proposed_is_read_from_the_audio_tracks() -> None:
    """The release's own name with the precise tag and the codec of its files written in."""
    tracks = (
        AudioTrack(lang="fr-FR", title="French (France)", codec="A_EAC3", channels=6),
        AudioTrack(lang="fr-FR", title="French (France) AD", codec="A_EAC3", channels=6),
    )
    publication = replace(_publication(REFUSED, category=CID.TV_SHOWS, language="FRENCH", source="WEB"), audio=tracks)

    assert _publisher().release_name(publication) == "Lupin.2021.S04.VFF.1080p.WEB.EAC3.5.1.H265-SUPPLY"
    assert isinstance(_publisher(), ReleaseNamer)


def test_a_sending_needs_the_torrent(http: responses.RequestsMock) -> None:
    """A publication whose torrent is not built is a caller's mistake."""
    with pytest.raises(ValueError, match="torrent"):
        _publisher().send(_publication(torrent=None))
    assert len(http.calls) == 0


# -- The options unread -------------------------------------------------------


def _without(kind: str, slug: str | None = None) -> dict[str, Any]:
    """Return the options without a type, or without one value of it."""
    body = json.loads(json.dumps(OPTIONS))
    if slug is None:
        body["data"] = [entry for entry in body["data"] if entry["slug"] != kind]
    else:
        for entry in body["data"]:
            if entry["slug"] == kind:
                entry["values"] = [value for value in entry["values"] if value["slug"] != slug]
    return body


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "<html>Server error</html>"},
        {"status": 401, "json": {"message": "bad key"}},
        {"status": 403, "json": {"message": "missing scope"}},
        {"status": 200, "body": "<html>maintenance</html>"},
        {"status": 200, "json": {"message": "ok"}},
        {"status": 200, "json": {"data": []}},
        {"status": 200, "json": {"data": ["langue"]}},
        {"status": 200, "json": _without("langue", "multi-francais-inclus")},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("refused")},
    ],
    ids=[
        "500",
        "401",
        "403",
        "not-json",
        "no-data",
        "empty",
        "not-types",
        "no-language-value",
        "timeout",
        "no-connection",
    ],
)
def test_the_options_unread_send_nothing(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """``rules_unread``: no value is guessed and nothing leaves."""
    _serve_options(http, 6, **answer)
    publisher = _publisher()

    assert publisher.check(_publication(torrent=None)) == ("rules_unread",)
    with pytest.raises(RulesUnread) as raised:
        publisher.send(_publication())
    assert isinstance(raised.value, NotSent)
    assert _posts(http) == []
    # One request each time it was asked: a publisher retries nothing.
    assert len(http.calls) == 2


def test_a_season_the_options_do_not_list_sends_nothing(http: responses.RequestsMock) -> None:
    """No id is computed for a season the endpoint does not answer."""
    _serve_options(http, 7)
    publication = _publication("Some.Show.S07.FRENCH.1080p.WEB.H264-GRP", category=CID.TV_SHOWS, source="WEB", season=7)

    with pytest.raises(RulesUnread):
        _publisher().send(publication)
    assert _posts(http) == []


# -- What each answer means ----------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "published"),
    [
        ({"status": 200, "json": {"data": {"id": 1234, "slug": "great-film"}}}, Published(site_id="1234")),
        ({"status": 201, "json": {"data": {"id": "a1b2"}}}, Published(site_id="a1b2")),
        ({"status": 200, "json": {"success": True}}, Published()),
        ({"status": 200, "json": {"data": None}}, Published()),
        ({"status": 200, "json": [1, 2]}, Published()),
        ({"status": 200, "body": "<html>done</html>"}, Published()),
        ({"status": 204, "body": ""}, Published()),
    ],
)
def test_a_2xx_is_accepted_understood_or_not(
    http: responses.RequestsMock, answer: dict[str, Any], published: Published
) -> None:
    """The status says it was taken; an unknown body gives no site id."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, **answer)

    assert _publisher().send(_publication()) == published


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        ({"status": 409, "json": {"message": "A torrent with this hash exists"}}, "A torrent with this hash exists"),
        ({"status": 400, "json": {"statusMessage": "NFO is required"}}, "NFO is required"),
        ({"status": 422, "json": {"error": "duplicate_content"}}, "duplicate_content"),
        ({"status": 429, "json": {"message": "slow down"}}, "slow down"),
        ({"status": 400, "body": "<html><body><h1>Bad request</h1></body></html>"}, "Bad request"),
        ({"status": 400, "json": {"errors": ["title"]}}, '{"errors": ["title"]}'),
        (
            {"status": 403, "json": {"message": f"key {UPLOAD_KEY} of {BASE}/announce/{PASSKEY} {PASSKEY} refused"}},
            "key of refused",
        ),
    ],
)
def test_a_4xx_is_refused_with_its_words(http: responses.RequestsMock, answer: dict[str, Any], words: str) -> None:
    """The tracker's own words, cleaned of URLs and secrets."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Refused) as raised:
        _publisher().send(_publication())

    assert raised.value.words == words
    assert len(_posts(http)) == 1


def _watched() -> tuple[C411Publisher, MagicMock, list[CircuitBreakerOpened]]:
    """Return a publisher whose bus the real tracker health of ``c411`` listens to, over a fake store."""
    bus = EventBus()
    store = MagicMock()
    store.get.return_value = None
    TrackerHealth(store, lambda: 0.0, event_bus=bus, trackers={"c411"}).attach(bus)
    opened: list[CircuitBreakerOpened] = []
    bus.subscribe(CircuitBreakerOpened, opened.append)
    return C411Publisher.from_env(ENV, event_bus=bus), store, opened


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_leaves_the_tracker_s_standing_alone(http: responses.RequestsMock, status: int) -> None:
    """Nothing is written of the tracker's health, and the next request still leaves."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, status=status, json={"message": "no upload scope"})
    publisher, store, _opened = _watched()

    for _ in range(6):
        with pytest.raises(Refused):
            publisher.send(_publication())

    assert len(_posts(http)) == 6
    assert store.method_calls == []


def test_the_options_failing_leave_the_tracker_s_standing_alone(http: responses.RequestsMock) -> None:
    """The upload's own breaker opens; the tracker's health is not written for it."""
    _serve_options(http, 6, status=500, body="boom")
    publisher, store, opened = _watched()

    for _ in range(5):
        assert publisher.check(_publication(torrent=None)) == ("rules_unread",)

    assert len(opened) == 1
    assert store.method_calls == []


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "boom"},
        {"status": 502, "body": "<html>Bad Gateway</html>"},
        {"status": 302, "headers": {"Location": f"{BASE}/login"}},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("connection reset by peer")},
    ],
    ids=["500", "502", "302", "timeout", "reset"],
)
def test_no_usable_answer_is_unanswered_and_sent_once(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """The publication may be online: one request, never another."""
    _serve_options(http, 6)
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Unanswered):
        _publisher().send(_publication())

    assert len(_posts(http)) == 1


# -- The keys -----------------------------------------------------------------


@pytest.mark.parametrize("missing", ["C411_UPLOAD_API_KEY", "C411_PASSKEY"])
def test_no_upload_key_says_so_and_asks_nothing(http: responses.RequestsMock, missing: str) -> None:
    """Without the key, or the passkey the announce URL needs, nothing leaves."""
    publisher = _publisher({name: value for name, value in ENV.items() if name != missing})

    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)
    with pytest.raises(NotSent):
        publisher.send(_publication())
    assert len(http.calls) == 0


def test_the_search_client_works_without_the_upload_key(http: responses.RequestsMock) -> None:
    """The upload key gates nothing of the search."""
    sample = Path(__file__).resolve().parents[2] / "docs" / "reference" / "_samples" / "c411" / "search-inception.xml"
    http.get(f"{BASE}/api", body=sample.read_text(encoding="utf-8"), content_type="application/xml")
    env = {"C411_API_KEY": "PLANTEDc411search4444eeee"}

    client = C411Client.from_env(
        env=env,
        event_bus=EventBus(),
        required=["C411_API_KEY"],
        provider_cfg=TrackerProviderConfig(enabled=True),
    )

    assert _publisher(env).check(_publication(torrent=None)) == ("upload_key_missing",)
    assert len(client.search("Inception")) == 18


def test_without_a_passkey_there_is_no_announce_url() -> None:
    """No URL is made up."""
    with pytest.raises(ValueError, match="C411_PASSKEY"):
        _publisher({}).announce_url()


@pytest.mark.parametrize(
    ("category", "words"),
    [
        (CID.MOVIES, "Films & Vid\u00e9os / Film"),
        (CID.TV_SHOWS_DOCUMENTARY, "Films & Vid\u00e9os / S\u00e9rie Documentaire"),
        (CID.AUDIOBOOKS, None),
        ("", None),
    ],
)
def test_a_category_is_said_in_c411s_own_words(category: str, words: str | None) -> None:
    """The sheet shows the sub-category the publication would be sent as, or none."""
    assert _publisher().category_words(category) == words


def test_every_category_c411_takes_has_its_words() -> None:
    """A sub-category with no name would break the sheet of its media."""
    publisher = _publisher()

    assert all(publisher.category_words(category) for category in _SUBCATEGORIES)
