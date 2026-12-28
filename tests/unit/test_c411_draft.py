"""C411's drafts: what the publisher sends, and what each of C411's answers means.

No request leaves the machine: ``responses`` serves every answer. C411 documents the five calls of
``/api/user/drafts`` and neither the names of their body nor their answers
(``docs/reference/c411-api.md`` « Drafts »), so the body is built from the *upload's* documented names and the
answers are read as loosely as the upload's are (a 2xx is a draft kept, a 4xx a refusal). What C411 kept is the
read-back's to say, on the real site. The keys are planted values.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
import requests
import responses
import structlog

from personalscraper.api.tracker._publish import (
    Draft,
    DraftKeeper,
    NotSent,
    Refused,
    RulesUnread,
    Unanswered,
)
from personalscraper.api.tracker.c411_publish import C411Publisher
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.conf import ids as CID
from personalscraper.core.event_bus import EventBus
from tests.unit.test_c411_publisher import (
    BASE,
    DESCRIPTION,
    ENV,
    FILM,
    NFO,
    OPTIONS,
    PASSKEY,
    REPORT,
    TORRENT,
    UPLOAD_KEY,
    _kind,
    _parts,
    _publication,
    _serve_options,
    _value,
    _watched,
)

DRAFTS_URL = f"{BASE}/api/user/drafts"
ONE_URL = f"{BASE}/api/user/drafts/abc123"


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


def _writes(http: responses.RequestsMock) -> list[Any]:
    return [call for call in http.calls if call.request.method != "GET"]


def _body(request: Any) -> dict[str, Any]:
    assert request.headers["Content-Type"].startswith("application/json")
    return json.loads(request.body)  # type: ignore[no-any-return]


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# -- The capability ------------------------------------------------------------


def test_c411_keeps_drafts_up_to_fifteen() -> None:
    """The publisher is a ``DraftKeeper``: what turns the sheet's ``drafts`` on."""
    publisher = _publisher()

    assert isinstance(publisher, DraftKeeper)
    assert publisher.max_drafts == 15


def test_the_page_of_a_draft_is_on_the_site() -> None:
    """The address is C411's own, and one with no id has the same page (R13: none of a single draft is documented)."""
    publisher = _publisher()

    assert publisher.draft_url(None).startswith(BASE)
    assert publisher.draft_url("abc123").startswith(BASE)
    assert UPLOAD_KEY not in publisher.draft_url("abc123")


# -- The list --------------------------------------------------------------------


def test_the_list_is_read_with_the_key_in_a_header(http: responses.RequestsMock) -> None:
    """One GET, the key in ``Authorization``, never in the address."""
    http.get(DRAFTS_URL, json={"success": True, "data": [{"id": 7, "title": "One"}, {"id": "b2", "title": "Two"}]})

    assert _publisher().drafts() == (Draft("7", "One"), Draft("b2", "Two"))

    request = http.calls[0].request
    assert request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert UPLOAD_KEY not in request.url
    assert len(http.calls) == 1


def test_an_empty_list_is_empty(http: responses.RequestsMock) -> None:
    """The one answer that says there is none."""
    http.get(DRAFTS_URL, json={"success": True, "data": [], "count": 0})

    assert _publisher().drafts() == ()


@pytest.mark.parametrize(
    "answer",
    [
        {"json": {"success": True}},
        {"json": {"data": "none"}},
        {"json": {"data": None}},
        {"json": [1, 2]},
        {"json": {"data": [{"title": "No id"}]}},
        {"json": {"data": [{"id": 1}]}},
        {"json": {"data": [{"id": 1, "title": ""}]}},
        {"json": {"data": [{"id": {"x": 1}, "title": "Id of a kind nobody knows"}]}},
        {"json": {"data": ["Title"]}},
        {"body": "<html>done</html>"},
        {"status": 204, "body": ""},
        {"status": 500, "body": "boom"},
        {"status": 401, "json": {"message": "invalid key"}},
        {"status": 403, "json": {"message": "no drafts scope"}},
        {"status": 302, "headers": {"Location": f"{BASE}/login"}},
        {"body": requests.ReadTimeout("read timed out")},
    ],
    ids=[
        "no-data",
        "data-text",
        "data-null",
        "list-at-root",
        "no-title-key",
        "no-id-key",
        "empty-title",
        "odd-id",
        "bare-title",
        "html",
        "204",
        "500",
        "401",
        "403",
        "302",
        "timeout",
    ],
)
def test_a_list_that_is_not_understood_is_unread_never_empty(
    http: responses.RequestsMock, answer: dict[str, Any]
) -> None:
    """An unread list proves nothing: it raises, it never says « no draft »."""
    http.get(DRAFTS_URL, **answer)

    with pytest.raises(Exception):  # noqa: B017, PT011 — the contract names none: « the list proves nothing »
        _publisher().drafts()

    assert len(http.calls) == 1


def test_a_list_asks_nothing_without_the_key(http: responses.RequestsMock) -> None:
    """No upload key: the list is unread, and nothing leaves."""
    publisher = _publisher({"C411_PASSKEY": PASSKEY})

    with pytest.raises(Exception):  # noqa: B017, PT011 — any exception: the list proves nothing
        publisher.drafts()

    assert len(http.calls) == 0


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_leaves_the_tracker_s_standing_alone_on_a_read(http: responses.RequestsMock, status: int) -> None:
    """Nothing is written of the tracker's health, and the next read still leaves."""
    http.get(DRAFTS_URL, status=status, json={"message": "no drafts scope"})
    publisher, store, opened = _watched()

    for _ in range(6):
        with pytest.raises(Exception):  # noqa: B017, PT011
            publisher.drafts()

    assert len(http.calls) == 6
    assert store.method_calls == []
    assert opened == []


# -- The saving: the body --------------------------------------------------------


def test_the_body_is_the_documented_upload_names_for_a_film(http: responses.RequestsMock) -> None:
    """The upload's fields and the names C411's own upload page sends for the files, base64 in JSON."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"success": True, "data": {"id": 31, "title": FILM}})

    draft = _publisher().save_draft(_publication())

    assert draft == Draft("31", FILM)
    assert [call.request.method for call in http.calls] == ["GET", "POST"]
    request = http.calls[1].request
    assert request.url == DRAFTS_URL
    assert request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert UPLOAD_KEY not in request.url
    assert _body(request) == {
        "title": FILM,
        "description": DESCRIPTION,
        "categoryId": 1,
        "subcategoryId": 6,
        "options": {"1": [4], "2": 413},
        "name": FILM,
        "torrentFileName": f"{FILM}.torrent",
        "torrentFileData": _b64(TORRENT),
        "nfoFileName": f"{FILM}.nfo",
        "nfoFileData": _b64(NFO),
    }


def test_the_body_is_the_documented_upload_names_for_a_season(http: responses.RequestsMock) -> None:
    """A season adds the season and the episode « saison complète »."""
    title = "Some.Show.S02.VOSTFR.2160p.WEB-DL.H265-GRP"
    _serve_options(http, 7)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(
        _publication(title, category=CID.TV_SHOWS, language="VOSTFR", source="WEB-DL", resolution="2160p", season=2)
    )

    body = _body(http.calls[1].request)
    assert body["subcategoryId"] == 7
    assert body["options"] == {"1": [8], "2": 26, "7": 122, "6": 96}


def test_a_draft_body_never_carries_a_custom_poster_url(http: responses.RequestsMock) -> None:
    """The page's draft body has no such field: the poster travels in the description only."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(replace(_publication(), poster_url="https://image.tmdb.org/t/p/w500/abc123.jpg"))

    assert "customPosterUrl" not in _body(http.calls[1].request)


def test_a_language_c411_has_no_value_for_is_left_out_not_defaulted(http: responses.RequestsMock) -> None:
    """« VO » has none: the option is absent, the others stay (T-11)."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(_publication(language="VO"))

    assert _body(http.calls[1].request)["options"] == {"2": 413}


def test_a_quality_c411_has_no_value_for_is_left_out_not_defaulted(http: responses.RequestsMock) -> None:
    """An HDTV source has none: the option is absent."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(_publication(source="HDTV"))

    assert _body(http.calls[1].request)["options"] == {"1": [4]}


def test_no_option_known_leaves_the_options_out(http: responses.RequestsMock) -> None:
    """Neither a language nor a quality: no ``options`` key at all."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(_publication(language="VO", source="HDTV"))

    assert "options" not in _body(http.calls[1].request)


def test_a_category_c411_has_no_value_for_is_left_out_and_no_option_is_asked(http: responses.RequestsMock) -> None:
    """No category, no sub-category, and no options (they are the sub-category's)."""
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(_publication(category="no-such-category"))

    assert [call.request.method for call in http.calls] == ["POST"]
    body = _body(http.calls[0].request)
    assert {"categoryId", "subcategoryId", "options"}.isdisjoint(body)
    assert body["title"] == FILM


def test_the_mediainfo_report_is_kept_as_its_text(http: responses.RequestsMock) -> None:
    """The draft keeps the report under the page's ``mediainfo``, as text; the NFO named after the title sent."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(replace(_publication(), mediainfo=REPORT))

    body = _body(http.calls[1].request)
    assert body["mediainfo"] == REPORT
    assert (body["nfoFileName"], body["nfoFileData"]) == (f"{FILM}.nfo", _b64(NFO))


def test_a_series_is_drafted_with_c411_s_series_template(http: responses.RequestsMock) -> None:
    """The page picks the first template of « Films & Vidéos », the film's, unless the draft names one."""
    _serve_options(http, 7, json=REAL_SERIES_OPTIONS)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(
        _publication(LUPIN, category=CID.TV_SHOWS, language="FRENCH", source="WEB", resolution="1080p", season=4)
    )

    assert _body(http.calls[1].request)["templateId"] == 2469


def test_a_film_leaves_the_template_to_the_site(http: responses.RequestsMock) -> None:
    """The site's own choice (the person's favourite, else its film template) is not overridden."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(_publication())

    assert "templateId" not in _body(http.calls[1].request)


def test_an_empty_description_and_an_empty_nfo_are_left_out(http: responses.RequestsMock) -> None:
    """« An empty field is left out »: what the sheet does not have is not sent as empty."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})
    publication = _publication()
    bare = type(publication)(**{**publication.__dict__, "description": "", "nfo": b""})

    _publisher().save_draft(bare)

    assert {"description", "nfoFileName", "nfoFileData", "mediainfo"}.isdisjoint(_body(http.calls[1].request))


def test_a_draft_needs_the_torrent(http: responses.RequestsMock) -> None:
    """The sheet's torrent is built before the saving: without it nothing is sent."""
    with pytest.raises(ValueError, match="torrent"):
        _publisher().save_draft(_publication(torrent=None))

    assert len(http.calls) == 0


@pytest.mark.parametrize(
    "title", ["Some.Film.2024.MULTi.1080p.BluRay.x265-k0RE", "Some.Film.2024.MULTi.1080p.BluRay.x265-TFA"]
)
def test_a_banned_team_is_never_saved(http: responses.RequestsMock, title: str) -> None:
    """A draft is not a way round C411's rules: nothing is sent."""
    with pytest.raises(NotSent):
        _publisher().save_draft(_publication(title))

    assert len(http.calls) == 0


@pytest.mark.parametrize("missing", ["C411_UPLOAD_API_KEY", "C411_PASSKEY"])
def test_no_key_nothing_is_saved(http: responses.RequestsMock, missing: str) -> None:
    """Without the key, or the passkey the torrent's announce needs, nothing leaves."""
    publisher = _publisher({name: value for name, value in ENV.items() if name != missing})

    with pytest.raises(NotSent):
        publisher.save_draft(_publication())

    assert len(http.calls) == 0


def test_options_unread_send_nothing(http: responses.RequestsMock) -> None:
    """The ids are the endpoint's: when it is not read, no draft is sent with a guess."""
    _serve_options(http, 6, status=500, body="boom")

    with pytest.raises(RulesUnread):
        _publisher().save_draft(_publication())

    assert _writes(http) == []


# -- The saving: what C411's own catalogue says -----------------------------------

_LANGUAGE_VALUES = [
    _value(1, "Anglais", "anglais"),
    _value(2, "Fran\u00e7ais (VFF/TrueFrench)", "francais-vff-truefrench"),
    _value(3, "Muet", "muet"),
    _value(4, "Multi (Fran\u00e7ais inclus)", "multi-francais-inclus"),
    _value(422, "Multi VF2 (FR + QC inclus)", "multi-vf2"),
    _value(5, "Multi (Qu\u00e9becois inclus)", "multi-quebecois-inclus"),
    _value(6, "Qu\u00e9becois (VFQ/French)", "quebecois-vfq-french"),
    _value(7, "VFSTFR", "vfstfr"),
    _value(8, "VOSTFR", "vostfr"),
]
_GENRES = [_value(39, "Action", "action"), _value(95, "Western", "western")]
_TYPES = [_value(35, "2D", "2d"), _value(38, "3D", "3d")]
#: What ``GET /api/categories/{id}/options`` answered on 2026-12-09 for a film (6): no « Qualit\u00e9 » type.
REAL_FILM_OPTIONS: dict[str, Any] = {
    "data": [
        _kind(1, "Langue", "langue", True, _LANGUAGE_VALUES) | {"isRequired": True},
        _kind(5, "Genre", "genre", True, _GENRES) | {"isRequired": False},
        _kind(4, "Type", "type", False, _TYPES) | {"isRequired": False},
    ]
}
#: The same for a series (7): the season and the episode as well.
REAL_SERIES_OPTIONS: dict[str, Any] = {
    "data": [
        _kind(
            6,
            "Episode",
            "episode",
            False,
            [_value(96, "Saison compl\u00e8te", "saison-complete"), _value(97, "\u00c9pisode 01", "episode-01")],
        ),
        _kind(
            7,
            "Saison",
            "saison",
            False,
            [
                _value(123, "Saison 03", "saison-03"),
                _value(124, "Saison 04", "saison-04"),
                _value(125, "Saison 05", "saison-05"),
            ],
        ),
        *REAL_FILM_OPTIONS["data"],
    ]
}
LUPIN = "Lupin.2021.S04.FRENCH.1080p.WEB.H265-SUPPLY"


def test_a_season_is_drafted_with_the_ids_c411_s_catalogue_gives(http: responses.RequestsMock) -> None:
    """The real language slugs; no « Qualit\u00e9 » type there, so no quality option, and nothing defaulted."""
    _serve_options(http, 7, json=REAL_SERIES_OPTIONS)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(
        _publication(LUPIN, category=CID.TV_SHOWS, language="FRENCH", source="WEB", resolution="1080p", season=4)
    )

    assert _body(http.calls[1].request)["options"] == {"1": [2], "7": 124, "6": 96}


@pytest.mark.parametrize(
    ("language", "title", "ids"),
    [
        ("MULTI", "Great.Film.2024.MULTi.1080p.WEB.H265-GRP", [4]),
        ("MULTI", "Great.Film.2024.MULTi.VFQ.1080p.WEB.H265-GRP", [5]),
        ("MULTI", "Great.Film.2024.MULTi.VF2.1080p.WEB.H265-GRP", [422]),
        ("VFF", "Great.Film.2024.VFF.1080p.WEB.H265-GRP", [2]),
        ("VFQ", "Great.Film.2024.VFQ.1080p.WEB.H265-GRP", [6]),
        ("VOSTFR", "Great.Film.2024.VOSTFR.1080p.WEB.H265-GRP", [8]),
    ],
)
def test_every_language_is_the_catalogue_s_slug(
    http: responses.RequestsMock, language: str, title: str, ids: list[int]
) -> None:
    """The slugs of the real catalogue, as the read gave them."""
    _serve_options(http, 6, json=REAL_FILM_OPTIONS)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(_publication(title, language=language, source="WEB"))

    assert _body(http.calls[1].request)["options"] == {"1": ids}


def test_a_value_the_catalogue_lacks_is_left_out_and_the_rest_stays(http: responses.RequestsMock) -> None:
    """Season 6 is not there: that option is absent, never another value."""
    _serve_options(http, 7, json=REAL_SERIES_OPTIONS)
    http.post(DRAFTS_URL, json={"data": {"id": 5}})

    _publisher().save_draft(
        _publication(LUPIN, category=CID.TV_SHOWS, language="FRENCH", source="WEB", resolution="1080p", season=6)
    )

    assert _body(http.calls[1].request)["options"] == {"1": [2], "6": 96}


def test_a_publication_still_needs_the_options_the_catalogue_holds(http: responses.RequestsMock) -> None:
    """A type C411 offers and a value it lacks: unread, nothing sent."""
    without_language = {"data": [kind for kind in REAL_FILM_OPTIONS["data"] if kind["slug"] != "langue"]}
    _serve_options(http, 6, json=without_language)

    with pytest.raises(RulesUnread):
        _publisher().send(_publication(language="MULTI", source="WEB"))

    assert _writes(http) == []


def test_an_upload_follows_the_catalogue_that_has_no_quality_type(http: responses.RequestsMock) -> None:
    """C411 dropped « Qualit\u00e9 »: the upload is neither unread nor sent with a type that is gone."""
    _serve_options(http, 6, json=REAL_FILM_OPTIONS)
    _serve_options(http, 6, json=REAL_FILM_OPTIONS)
    http.post(f"{BASE}/api/torrents", json={"success": True, "data": {"id": 7}})
    publication = _publication(language="MULTI", source="WEB")

    assert _publisher().check(publication) == ()
    _publisher().send(publication)

    sent = [call for call in http.calls if call.request.method == "POST"]
    assert json.loads(_parts(sent[0].request)[0]["options"]) == {"1": [4]}


@pytest.mark.parametrize(
    ("title", "source", "resolution"),
    [
        ("F.2024.MULTi.VFF.1080p.WEBRip.AC3.x264-G", "WEBRip", "1080p"),
        ("F.2024.MULTi.VFF.1080p.BluRay.AC3.x264-G", "BluRay", "1080p"),
        ("F.2024.MULTi.VFF.720p.WEB.AC3.H264-G", "WEB", "720p"),
    ],
)
def test_a_quality_no_value_holds_blocks_while_the_catalogue_offers_the_type(
    http: responses.RequestsMock, title: str, source: str, resolution: str
) -> None:
    """The catalogue has a « Qualit\u00e9 » type and no value for this source: nothing is sent."""
    _serve_options(http, 6)
    _serve_options(http, 6)
    publication = _publication(title, source=source, resolution=resolution)
    publisher = _publisher()

    assert publisher.check(publication) == ("quality_unknown",)
    with pytest.raises(NotSent):
        publisher.send(publication)
    assert _writes(http) == []


@pytest.mark.parametrize(
    ("title", "source", "resolution"),
    [
        ("F.2024.MULTi.VFF.1080p.WEBRip.AC3.x264-G", "WEBRip", "1080p"),
        ("F.2024.MULTi.VFF.720p.WEB.AC3.H264-G", "WEB", "720p"),
    ],
)
def test_no_quality_type_in_the_catalogue_means_no_quality_to_know(
    http: responses.RequestsMock, title: str, source: str, resolution: str
) -> None:
    """C411 dropped the type: a source it had no value for no longer blocks, the other options go."""
    _serve_options(http, 6, json=REAL_FILM_OPTIONS)
    _serve_options(http, 6, json=REAL_FILM_OPTIONS)
    http.post(f"{BASE}/api/torrents", json={"success": True, "data": {"id": 7}})
    publication = _publication(title, source=source, resolution=resolution)

    assert _publisher().check(publication) == ()
    _publisher().send(publication)

    sent = [call for call in http.calls if call.request.method == "POST"]
    assert json.loads(_parts(sent[0].request)[0]["options"]) == {"1": [4]}


# -- The saving: the answers -----------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "draft_id"),
    [
        ({"status": 200, "json": {"data": {"id": 31}}}, "31"),
        ({"status": 201, "json": {"success": True, "data": {"id": "a1b2"}}}, "a1b2"),
        ({"status": 201, "json": {"id": 44, "title": FILM}}, "44"),
        ({"status": 200, "json": {"success": True}}, None),
        ({"status": 200, "json": {"data": None}}, None),
        ({"status": 200, "json": [1, 2]}, None),
        ({"status": 200, "body": "<html>done</html>"}, None),
        ({"status": 204, "body": ""}, None),
    ],
)
def test_a_2xx_is_a_draft_kept_with_its_id_when_the_answer_gives_one(
    http: responses.RequestsMock, answer: dict[str, Any], draft_id: str | None
) -> None:
    """The status says it was kept; the list gives the id when the answer does not (the engine's work)."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, **answer)

    assert _publisher().save_draft(_publication()) == Draft(draft_id, FILM)


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        ({"status": 400, "json": {"message": "title too short"}}, "title too short"),
        (
            {"status": 409, "json": {"statusMessage": "A draft with this title exists"}},
            "A draft with this title exists",
        ),
        ({"status": 422, "json": {"error": "invalid_options"}}, "invalid_options"),
        ({"status": 400, "body": "<html><body><h1>Bad request</h1></body></html>"}, "Bad request"),
        (
            {"status": 403, "json": {"message": f"key {UPLOAD_KEY} of {BASE}/announce/{PASSKEY} {PASSKEY} refused"}},
            "key of refused",
        ),
    ],
)
def test_a_4xx_is_refused_with_its_words(http: responses.RequestsMock, answer: dict[str, Any], words: str) -> None:
    """The tracker's own words, cleaned of URLs and secrets; one POST."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, **answer)

    with pytest.raises(Refused) as raised:
        _publisher().save_draft(_publication())

    assert raised.value.words == words
    assert len(_writes(http)) == 1


def test_the_sixteenth_draft_is_refused_with_the_site_s_words(http: responses.RequestsMock) -> None:
    """C411 holds fifteen at most: the sixteenth is its refusal, read as one, not a crash."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, status=400, json={"message": "Maximum of 15 drafts reached"})

    with pytest.raises(Refused) as raised:
        _publisher().save_draft(_publication())

    assert raised.value.words == "Maximum of 15 drafts reached"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_leaves_the_tracker_s_standing_alone_on_a_saving(
    http: responses.RequestsMock, status: int
) -> None:
    """Nothing is written of the tracker's health, and the next request still leaves."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, status=status, json={"message": "no drafts scope"})
    publisher, store, opened = _watched()

    for _ in range(6):
        with pytest.raises(Refused):
            publisher.save_draft(_publication())

    assert len(_writes(http)) == 6
    assert store.method_calls == []
    assert opened == []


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
def test_no_usable_answer_is_unanswered_and_saved_once(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """The draft may be kept: one request, never another."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, **answer)

    with pytest.raises(Unanswered):
        _publisher().save_draft(_publication())

    assert len(_writes(http)) == 1


# -- The deletion ----------------------------------------------------------------


@pytest.mark.parametrize("status", [200, 204])
def test_a_deletion_is_one_delete_by_the_id(http: responses.RequestsMock, status: int) -> None:
    """The id in the path, the key in the header, nothing else."""
    http.delete(ONE_URL, status=status, body="" if status == 204 else json.dumps({"success": True}))

    assert _publisher().delete_draft("abc123") is True

    request = http.calls[0].request
    assert (request.method, request.url) == ("DELETE", ONE_URL)
    assert request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert len(http.calls) == 1


def test_a_draft_that_is_not_there_is_false(http: responses.RequestsMock) -> None:
    """« False: there is no such draft »."""
    http.delete(ONE_URL, status=404, json={"message": "Draft not found"})

    assert _publisher().delete_draft("abc123") is False


@pytest.mark.parametrize("status", [400, 401, 403, 409])
def test_a_deletion_the_tracker_will_not_do_is_refused(http: responses.RequestsMock, status: int) -> None:
    """Its words, cleaned."""
    http.delete(ONE_URL, status=status, json={"message": "not yours"})

    with pytest.raises(Refused) as raised:
        _publisher().delete_draft("abc123")

    assert raised.value.words == "not yours"


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "boom"},
        {"status": 302, "headers": {"Location": f"{BASE}/login"}},
        {"body": requests.ReadTimeout("read timed out")},
    ],
    ids=["500", "302", "timeout"],
)
def test_a_deletion_with_no_usable_answer_is_unanswered_and_sent_once(
    http: responses.RequestsMock, answer: dict[str, Any]
) -> None:
    """It may be done: one request."""
    http.delete(ONE_URL, **answer)

    with pytest.raises(Unanswered):
        _publisher().delete_draft("abc123")

    assert len(http.calls) == 1


@pytest.mark.parametrize("draft_id", ["", "../torrents", "a/b", "a?b=1", "a b", "x" * 65, "ab\n"])
def test_an_id_that_is_not_one_path_segment_reaches_no_other_path(http: responses.RequestsMock, draft_id: str) -> None:
    """Nothing leaves: the id is written into a path, and only into this one."""
    with pytest.raises(ValueError, match="draft id"):
        _publisher().delete_draft(draft_id)
    with pytest.raises(ValueError, match="draft id"):
        _publisher().change_draft(draft_id, {"description": "A description that is long enough."})

    assert len(http.calls) == 0


# -- The change ------------------------------------------------------------------


def test_a_change_is_one_patch_of_the_named_fields(http: responses.RequestsMock) -> None:
    """Only what is named is sent, under the upload's own names."""
    http.patch(ONE_URL, json={"success": True})

    assert _publisher().change_draft("abc123", {"description": "A new description, long enough."}) is True

    request = http.calls[0].request
    assert (request.method, request.url) == ("PATCH", ONE_URL)
    assert _body(request) == {"description": "A new description, long enough."}
    assert len(http.calls) == 1


def test_a_change_may_replace_the_torrent_under_the_upload_page_s_names(http: responses.RequestsMock) -> None:
    """The renamed release: its title and its rebuilt ``.torrent`` in one PATCH, the data plain base64."""
    http.patch(ONE_URL, json={"success": True})
    name = "Lupin.2021.S04.VFF.1080p.WEB.EAC3.5.1.H265-SUPPLY"

    changed = _publisher().change_draft("abc123", {"title": name}, torrent=(f"{name}.torrent", TORRENT))

    assert changed is True
    assert _body(http.calls[0].request) == {
        "title": name,
        "torrentFileName": f"{name}.torrent",
        "torrentFileData": base64.b64encode(TORRENT).decode("ascii"),
    }
    assert len(http.calls) == 1


def test_a_change_may_rename_the_nfo_and_carry_the_report(http: responses.RequestsMock) -> None:
    """The renamed release's NFO under its new name, the MediaInfo report and the series template, one PATCH."""
    http.patch(ONE_URL, json={"success": True})
    name = "Lupin.2021.S04.VFF.1080p.WEB.EAC3.5.1.H265-SUPPLY"

    changed = _publisher().change_draft("abc123", {"mediainfo": REPORT}, nfo=(f"{name}.nfo", NFO), template_id=2469)

    assert changed is True
    assert _body(http.calls[0].request) == {
        "mediainfo": REPORT,
        "nfoFileName": f"{name}.nfo",
        "nfoFileData": _b64(NFO),
        "templateId": 2469,
    }
    assert len(http.calls) == 1


def test_a_change_with_nothing_to_change_sends_nothing(http: responses.RequestsMock) -> None:
    """No field and no torrent: nothing leaves."""
    with pytest.raises(ValueError, match="none given"):
        _publisher().change_draft("abc123", {})
    assert len(http.calls) == 0


def test_a_change_of_a_field_nobody_documented_is_not_sent(http: responses.RequestsMock) -> None:
    """The names are the upload's text names: no other is tried."""
    with pytest.raises(ValueError, match="field"):
        _publisher().change_draft("abc123", {"status": "published"})

    assert len(http.calls) == 0


def test_a_change_of_a_draft_that_is_gone_is_false(http: responses.RequestsMock) -> None:
    """« False: there is no such draft »."""
    http.patch(ONE_URL, status=404, json={"message": "Draft not found"})

    assert _publisher().change_draft("abc123", {"description": "A description that is long enough."}) is False


def test_a_change_refused_has_the_site_s_words_and_one_with_no_answer_is_unanswered(
    http: responses.RequestsMock,
) -> None:
    """As the saving's."""
    http.patch(ONE_URL, status=422, json={"message": "description too short"})
    with pytest.raises(Refused) as refused:
        _publisher().change_draft("abc123", {"description": "short"})
    assert refused.value.words == "description too short"

    http.patch(ONE_URL, status=500, body="boom")
    with pytest.raises(Unanswered):
        _publisher().change_draft("abc123", {"description": "A description that is long enough."})


# -- The secrets -----------------------------------------------------------------

#: The account's own passkey, as the ``.torrent`` the site hands back would carry it.
SENTINEL = PASSKEY
_TAINTED = {"id": 9, "title": FILM, "torrent": f"d8:announce40:{BASE}/announce/{SENTINEL}e", "note": SENTINEL}


def _calls_that_answer(http: responses.RequestsMock, answer: dict[str, Any]) -> list[Any]:
    """Every call of the keeper, each answered with ``answer``; the exceptions are returned, not raised."""
    http.get(f"{BASE}/api/categories/6/options", json=OPTIONS)
    for method in (http.GET, http.POST, http.DELETE, http.PATCH):
        http.add(method, DRAFTS_URL, **answer)
        http.add(method, ONE_URL, **answer)
    publisher = _publisher()
    raised: list[Any] = []
    for call in (
        publisher.drafts,
        lambda: publisher.save_draft(_publication()),
        lambda: publisher.delete_draft("abc123"),
        lambda: publisher.change_draft("abc123", {"description": "A description that is long enough."}),
    ):
        try:
            raised.append(call())
        except Exception as exc:  # noqa: BLE001 — the point is what each says
            raised.append(exc)
    return raised


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 200, "json": {"data": [_TAINTED], "x": _TAINTED}},
        {"status": 201, "json": {"data": _TAINTED}},
        {"status": 400, "json": {"message": f"bad {SENTINEL}", "data": _TAINTED}},
        {"status": 403, "body": f"<html>{SENTINEL}</html>"},
        {"status": 500, "body": f"boom {SENTINEL}"},
        {"status": 200, "body": f"not json {SENTINEL}"},
    ],
    ids=["list", "created", "refused-json", "refused-html", "5xx", "not-json"],
)
def test_a_passkey_in_an_answer_reaches_no_log_and_no_exception(
    http: responses.RequestsMock, answer: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The answer may hold the ``.torrent``, so a passkey: nothing says it, whatever the call and the status."""
    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as logs:
        outcomes = _calls_that_answer(http, answer)

    answered = "".join(f"{type(one).__name__}: {one!r} {one}" for one in outcomes)
    said = json.dumps(logs, default=str) + caplog.text + answered
    assert SENTINEL not in said
    for one in outcomes:
        if isinstance(one, Exception):
            assert SENTINEL not in repr(one.__dict__) + repr(one.__cause__) + repr(one.__context__)


def test_the_keys_reach_no_log_nor_the_repr(http: responses.RequestsMock, caplog: pytest.LogCaptureFixture) -> None:
    """Neither the key nor the passkey is written by a saving."""
    _serve_options(http, 6)
    http.post(DRAFTS_URL, json={"data": {"id": 3}})

    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as logs:
        publisher = _publisher()
        publisher.save_draft(_publication())

    said = json.dumps(logs, default=str) + caplog.text + repr(publisher)
    assert UPLOAD_KEY not in said
    assert PASSKEY not in said
