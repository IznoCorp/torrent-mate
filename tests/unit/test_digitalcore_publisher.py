"""digitalcore's publisher: the rules, the request, what each answer means, and the site's own torrent.

No request leaves the machine: ``responses`` serves every answer. The bodies are the shapes the upload page's
front-end code gives (``docs/reference/digitalcore-api.md``, « Upload »); no upload was ever captured, so the film
data's shape is made up beyond the fields that page reads (``id``, ``internalId``, ``imdbid``). The keys are
planted values.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from email.parser import BytesParser
from email.policy import default as email_policy
from typing import Any

import pytest
import requests
import responses

from personalscraper.api._contracts import ApiError
from personalscraper.api.tracker._publish import (
    CategoryNamer,
    DraftKeeper,
    HashAsker,
    NotSent,
    Publication,
    Published,
    Refused,
    ReleaseNamer,
    RulesUnread,
    TorrentPublisher,
    Unanswered,
)
from personalscraper.api.tracker.digitalcore_publish import DIGITALCORE_RULES, DigitalCorePublisher
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.conf import ids as CID
from personalscraper.core.event_bus import EventBus

BASE = "https://digitalcore.club"
UPLOAD_URL = f"{BASE}/api/v1/torrents/upload"
API_KEY = "PLANTEDdcsearch1111111aaaa"
PASSKEY = "PLANTEDdcpass3333333dddd"
ENV = {"DIGITALCORE_API_KEY": API_KEY, "DIGITALCORE_PASSKEY": PASSKEY}

TORRENT = b"d4:infod6:lengthi1eee"
REPORT = "General\nComplete name : Great.Film.mkv\n\nVideo\nFormat : HEVC\n\nAudio\nFormat : E-AC-3\n"
OWN_NFO = b"The release's own NFO, an ASCII banner.\n"
DESCRIPTION = "[center][h2]Great Film (2024)[/h2][/center] A film about a film."
POSTER = "https://image.tmdb.org/t/p/w500/abc.jpg"
FILM = "Great.Film.2024.MULTi.1080p.BluRay.x265-GRP"
SHOW = "Some.Show.S02E03.MULTi.1080p.WEB.H264-GRP"
PACK = "Some.Show.S02.MULTi.1080p.WEB.H264-GRP"
IMDB = "tt0133093"
FILM_URL = f"{BASE}/api/v1/moviedata/imdb/{IMDB}"


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the publisher's request spacing: nothing here reaches a tracker."""
    monkeypatch.setattr(RateLimiter, "acquire", lambda self: None)


@pytest.fixture
def http() -> Iterator[responses.RequestsMock]:
    """Serve the answers; a request nothing serves fails the test."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        yield mock


def _publisher(env: dict[str, str] | None = None) -> DigitalCorePublisher:
    return DigitalCorePublisher.from_env(ENV if env is None else env, event_bus=EventBus())


def _publication(
    title: str = FILM,
    *,
    category: str = CID.MOVIES,
    resolution: str | None = "1080p",
    source: str = "BluRay",
    nfo: bytes = OWN_NFO,
    mediainfo: str = REPORT,
    poster_url: str | None = POSTER,
    imdb_id: str | None = IMDB,
    torrent: bytes | None = TORRENT,
    season: int | None = None,
    episode: int | None = None,
) -> Publication:
    return Publication(
        title=title,
        category=category,
        language="MULTI",
        source=source,
        resolution=resolution,
        nfo=nfo,
        description=DESCRIPTION,
        files=((f"{title}.mkv", 1),),
        season=season,
        episode=episode,
        torrent=torrent,
        mediainfo=mediainfo,
        poster_url=poster_url,
        tmdb_id=603,
        imdb_id=imdb_id,
    )


def _serve_film(http: responses.RequestsMock, **answer: Any) -> None:
    http.get(FILM_URL, **(answer or {"json": {"id": 4242, "internalId": 17, "imdbid": 99, "title": "Great Film"}}))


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


# -- The contract and the rules -------------------------------------------------


def test_it_offers_the_contract_and_the_category_words_and_no_more() -> None:
    """A publisher that publishes only: no draft is documented, no hash can be asked, names are kept."""
    publisher = _publisher()

    assert isinstance(publisher, TorrentPublisher)
    assert isinstance(publisher, CategoryNamer)
    assert not isinstance(publisher, HashAsker)
    assert not isinstance(publisher, DraftKeeper)
    assert not isinstance(publisher, ReleaseNamer)


def test_the_rules_are_digitalcore_s() -> None:
    """Its own tag, an English description, no seeding before the submission."""
    rules = _publisher().rules

    assert rules is DIGITALCORE_RULES
    assert rules.source_tag == "DIGITALCORE"
    assert rules.description_language == "en"
    assert rules.seeds_first is False
    assert rules.max_torrent_bytes == 10_000_000
    assert rules.piece_sizes[-1][0] is None


def test_the_announce_url_carries_the_passkey_and_the_secrets_stay_out_of_the_repr() -> None:
    """The tracker's host and route as its own profile page builds them, passkey included."""
    publisher = _publisher()

    assert publisher.announce_url() == f"https://tracker.digitalcore.club/announce/{PASSKEY}"
    assert PASSKEY not in repr(publisher)
    assert API_KEY not in repr(publisher)


def test_without_a_passkey_there_is_no_announce_url() -> None:
    """No URL is made up."""
    with pytest.raises(ValueError, match="DIGITALCORE_PASSKEY"):
        _publisher({"DIGITALCORE_API_KEY": API_KEY}).announce_url()


# -- The request ----------------------------------------------------------------


def test_a_film_leaves_with_the_fields_the_upload_page_sends(http: responses.RequestsMock) -> None:
    """The key as a header, the site's film id read first, never anonymous, the description and the NFO in one box."""
    _serve_film(http)
    http.post(UPLOAD_URL, status=200, json={"id": 981, "name": FILM})

    published = _publisher().send(_publication())

    assert published == Published(site_id="981")
    assert [call.request.method for call in http.calls] == ["GET", "POST"]
    for call in http.calls:
        assert call.request.headers["X-API-KEY"] == API_KEY
        assert API_KEY not in call.request.url
    fields, files = _parts(http.calls[1].request)
    assert fields == {
        "category": "6",
        "anonymousUpload": "false",
        "imdbId": "4242",
        "nfo": f"{DESCRIPTION}\n\n[nfo]{OWN_NFO.decode().strip()}[/nfo]",
        "mediainfo": REPORT,
        "firstpic": POSTER,
    }
    assert files == {"file": (f"{FILM}.torrent", TORRENT)}


def test_the_upload_is_never_anonymous_and_leaves_no_title_nor_language(http: responses.RequestsMock) -> None:
    """The page sends no title; its language tags are the site's own words and none is documented for ours."""
    _serve_film(http)
    http.post(UPLOAD_URL, status=200, json={"id": 1})

    _publisher().send(_publication())

    fields, _files = _parts(http.calls[1].request)
    assert fields["anonymousUpload"] == "false"
    assert not {"title", "language", "section", "frileech", "requestModQueue", "reqid"} & set(fields)


@pytest.mark.parametrize(
    ("answer", "sent"),
    [
        ({"id": 4242, "internalId": 17, "imdbid": 99}, "4242"),
        ({"internalId": 17, "imdbid": 99}, "17"),
        ({"id": "", "internalId": 0, "imdbid": 99}, IMDB),
        ({"imdbid": 99}, IMDB),
    ],
    ids=["id", "internal-id", "empty-ones", "imdbid-only"],
)
def test_the_film_id_is_read_as_the_upload_page_reads_it(
    http: responses.RequestsMock, answer: dict[str, Any], sent: str
) -> None:
    """``id``, else ``internalId``, else the ``tt`` itself: the three the page tries, in its order."""
    _serve_film(http, json=answer)
    http.post(UPLOAD_URL, status=200, json={"id": 1})

    _publisher().send(_publication())

    assert _parts(http.calls[1].request)[0]["imdbId"] == sent


def test_a_poster_a_report_and_an_nfo_are_left_out_when_there_is_none(http: responses.RequestsMock) -> None:
    """An empty field is not sent: the page's optional fields stay optional; the description is the box."""
    _serve_film(http)
    http.post(UPLOAD_URL, status=200, json={"id": 1})

    _publisher().send(_publication(nfo=b"", mediainfo="", poster_url=None))

    fields, _files = _parts(http.calls[1].request)
    assert fields["nfo"] == DESCRIPTION
    assert not {"mediainfo", "firstpic"} & set(fields)


def test_an_nfo_that_is_the_report_is_not_given_twice(http: responses.RequestsMock) -> None:
    """The sheet makes the report the NFO when the release has none: it goes in its own field only."""
    _serve_film(http)
    http.post(UPLOAD_URL, status=200, json={"id": 1})

    _publisher().send(_publication(nfo=REPORT.encode()))

    fields, _files = _parts(http.calls[1].request)
    assert fields["nfo"] == DESCRIPTION
    assert fields["mediainfo"] == REPORT


def test_an_nfo_in_a_legacy_code_page_is_still_text_and_cannot_close_its_own_tag(http: responses.RequestsMock) -> None:
    """A scene NFO is often CP437; a ``[/nfo]`` inside it does not end the block early."""
    _serve_film(http)
    http.post(UPLOAD_URL, status=200, json={"id": 1})
    banner = "██ release ██ [/NFO] [b]x[/b]\n".encode("cp437")

    _publisher().send(_publication(nfo=banner))

    nfo = _parts(http.calls[1].request)[0]["nfo"]
    assert "██ release ██" in nfo
    assert nfo.count("[/nfo]") == 1 and nfo.endswith("[/nfo]")


@pytest.mark.parametrize(
    ("category", "resolution", "source", "season", "episode", "expected"),
    [
        (CID.MOVIES, "2160p", "UHD BluRay", None, None, "4"),
        (CID.MOVIES, "1080p", "WEB-DL", None, None, "6"),
        (CID.MOVIES, "720p", "BluRay", None, None, "5"),
        (CID.MOVIES, "480p", "DVDRip", None, None, "2"),
        (CID.MOVIES, None, "DVDRip", None, None, "2"),
        (CID.MOVIES, "4k", "WEB-DL", None, None, "4"),
        (CID.MOVIES_ANIMATION, "1080p", "BluRay", None, None, "6"),
        (CID.MOVIES_DOCUMENTARY, "1080p", "BluRay", None, None, "6"),
        (CID.STANDUP, "1080p", "WEB-DL", None, None, "6"),
        (CID.THEATER, "720p", "WEB-DL", None, None, "5"),
        (CID.TV_SHOWS, "2160p", "WEB-DL", 2, 3, "13"),
        (CID.TV_SHOWS, "1080p", "WEB-DL", 2, 3, "9"),
        (CID.TV_SHOWS_ANIMATION, "720p", "HDTV", 1, 5, "8"),
        (CID.ANIME, "480p", "HDTV", 1, 5, "10"),
        (CID.TV_SHOWS_DOCUMENTARY, "1080p", "WEB-DL", 2, 3, "9"),
        (CID.TV_PROGRAMS, "1080p", "HDTV", 2, 3, "9"),
        (CID.TV_SHOWS, "1080p", "WEB-DL", 2, None, "12"),
        (CID.ANIME, "2160p", "WEB-DL", 1, None, "12"),
    ],
)
def test_the_category_follows_the_kind_the_line_count_and_whether_it_is_a_season(
    http: responses.RequestsMock,
    category: str,
    resolution: str | None,
    source: str,
    season: int | None,
    episode: int | None,
    expected: str,
) -> None:
    """Movies by line count, episodes by line count, a whole season in PACKS: as every row of the captures sits."""
    _serve_film(http)
    http.post(UPLOAD_URL, status=200, json={"id": 1})
    publication = _publication(category=category, resolution=resolution, source=source, season=season, episode=episode)

    _publisher().send(publication)

    assert _parts(http.calls[1].request)[0]["category"] == expected


@pytest.mark.parametrize(
    ("title", "category", "resolution", "source"),
    [
        ("Great.Film.2024.COMPLETE.UHD.BLURAY-GRP", CID.MOVIES, "2160p", "UHD BluRay"),
        ("Great.Film.2024.2160p.UHD.BluRay.REMUX.HEVC-GRP", CID.MOVIES, "2160p", "UHD BluRay"),
        ("Great.Film.2024.1080p.BluRay.REMUX.AVC-GRP", CID.MOVIES, "1080p", "BluRay"),
        ("Great.Film.2024.BDMV-GRP", CID.MOVIES, "1080p", "BluRay"),
        ("Great.Film.2024.PAL.DVDR-GRP", CID.MOVIES, None, "DVDR"),
        ("Great.Film.2024.MULTi.BluRay.x265-GRP", CID.MOVIES, None, "BluRay"),
        (FILM, CID.AUDIOBOOKS, "1080p", "BluRay"),
        (FILM, "", "1080p", "BluRay"),
        (FILM, "custom_category", "1080p", "BluRay"),
    ],
    ids=["complete", "remux-uhd", "remux", "bdmv", "dvdr", "no-line-count", "audiobook", "none", "custom"],
)
def test_a_release_whose_class_is_not_read_is_said_without_asking_the_site(
    http: responses.RequestsMock, title: str, category: str, resolution: str | None, source: str
) -> None:
    """Discs and remuxes sit in two classes in the capture; no class is guessed: ``category_unknown``, nothing sent."""
    publisher = _publisher()
    publication = _publication(title, category=category, resolution=resolution, source=source)

    assert publisher.check(replace(publication, torrent=None)) == ("category_unknown",)
    with pytest.raises(NotSent):
        publisher.send(publication)
    assert len(http.calls) == 0


@pytest.mark.parametrize(
    ("category", "words"),
    [(CID.MOVIES, "Movies"), (CID.STANDUP, "Movies"), (CID.TV_SHOWS, "TV"), (CID.ANIME, "TV"), (CID.AUDIOBOOKS, None)],
)
def test_a_category_is_said_as_the_group_of_the_site(category: str, words: str | None) -> None:
    """The class follows the line count, which the sheet does not pass here: the group is said."""
    assert _publisher().category_words(category) == words


@pytest.mark.parametrize("imdb_id", [None, "", "0133093", "tt", "tt12", "tt0133093x", "tt0133093/../x", " tt0133093"])
def test_a_medium_with_no_imdb_id_is_unidentified_and_nothing_is_asked(
    http: responses.RequestsMock, imdb_id: str | None
) -> None:
    """The site asks the IMDb link of a movie and a series: without a valid one nothing is sent, nothing asked."""
    publisher = _publisher()

    assert publisher.check(_publication(imdb_id=imdb_id, torrent=None)) == ("medium_unidentified",)
    with pytest.raises(NotSent):
        publisher.send(_publication(imdb_id=imdb_id))
    assert len(http.calls) == 0


def test_a_check_asks_the_film_once_and_a_clean_sheet_has_no_issue(http: responses.RequestsMock) -> None:
    """The lookup is the one read; the key is in a header."""
    _serve_film(http)

    assert _publisher().check(_publication(torrent=None)) == ()
    assert len(http.calls) == 1
    assert http.calls[0].request.headers["X-API-KEY"] == API_KEY


def test_a_check_of_a_blocked_sheet_asks_nothing(http: responses.RequestsMock) -> None:
    """``read_rules=False``."""
    assert _publisher().check(_publication(torrent=None), read_rules=False) == ()
    assert len(http.calls) == 0


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "<html>Server error</html>"},
        {"status": 401, "json": "Authentication Required: No valid API Key."},
        {"status": 404, "json": {"error": "not found"}},
        {"status": 200, "body": "<html>maintenance</html>"},
        {"status": 200, "json": {}},
        {"status": 200, "json": []},
        {"status": 200, "json": "none"},
        {"status": 200, "json": {"id": {"x": 1}, "internalId": [3], "imdbid": None}},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("refused")},
    ],
    ids=["500", "401", "404", "not-json", "empty", "list", "string", "no-usable-id", "timeout", "none"],
)
def test_a_film_the_site_does_not_give_sends_nothing(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """``rules_unread``: no id is guessed, and nothing leaves."""
    _serve_film(http, **answer)
    publisher = _publisher()

    assert publisher.check(_publication(torrent=None)) == ("rules_unread",)
    with pytest.raises(RulesUnread) as raised:
        publisher.send(_publication())
    assert isinstance(raised.value, NotSent)
    assert _posts(http) == []
    # One request each time it was asked: a publisher retries nothing.
    assert len(http.calls) == 2


def test_a_sending_needs_the_torrent(http: responses.RequestsMock) -> None:
    """A publication whose torrent is not built is a caller's mistake."""
    with pytest.raises(ValueError, match="torrent"):
        _publisher().send(_publication(torrent=None))
    assert len(http.calls) == 0


# -- What each answer means ------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "published"),
    [
        ({"status": 200, "json": {"id": 981, "name": FILM}}, Published("981")),
        ({"status": 201, "json": {"id": "981", "name": FILM, "extra": 1}}, Published("981")),
        ({"status": 200, "json": {"id": 0, "name": FILM}}, Published()),
        ({"status": 200, "json": {"id": "../x", "name": FILM}}, Published()),
        ({"status": 200, "json": {"id": True}}, Published()),
        ({"status": 200, "json": {"name": FILM}}, Published()),
        ({"status": 200, "json": {"success": True}}, Published()),
        ({"status": 200, "json": [1, 2]}, Published()),
        ({"status": 200, "json": "Torrent uploaded"}, Published()),
        ({"status": 200, "body": "<html>done</html>"}, Published()),
        ({"status": 204, "body": ""}, Published()),
    ],
)
def test_a_2xx_is_accepted_understood_or_not(
    http: responses.RequestsMock, answer: dict[str, Any], published: Published
) -> None:
    """The status says it was taken; a body that is not the site's object gives no id, never a refusal."""
    _serve_film(http)
    http.post(UPLOAD_URL, **answer)

    assert _publisher().send(_publication()) == published


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (
            {"status": 409, "json": {"error": "Duplicate", "torrent_id": 77, "torrent_name": "Great_Film_2024"}},
            "Duplicate: Great Film 2024 (torrent 77)",
        ),
        ({"status": 409, "json": {"error": "Duplicate"}}, "Duplicate"),
        ({"status": 401, "json": "Authentication Required: No valid API Key, Passkey, or Login Cookie found."}, None),
        ({"status": 403, "json": "You are banned from uploading."}, "You are banned from uploading."),
        ({"status": 400, "json": {"error": "Invalid category"}}, "Invalid category"),
        ({"status": 400, "json": {"message": "Bad torrent"}}, "Bad torrent"),
        ({"status": 422, "json": {"data": {"message": "Missing nfo"}}}, "Missing nfo"),
        ({"status": 429, "body": "Too many uploads"}, "Too many uploads"),
        ({"status": 400, "body": "<html><body><h1>Bad request</h1></body></html>"}, "Bad request"),
        ({"status": 400, "json": {"errors": ["file"]}}, '{"errors": ["file"]}'),
        (
            {"status": 403, "json": {"error": f"key {API_KEY} of {BASE}/x/{PASSKEY} {PASSKEY} refused"}},
            "key of refused",
        ),
    ],
)
def test_a_4xx_is_refused_with_its_words_a_duplicate_included(
    http: responses.RequestsMock, answer: dict[str, Any], words: str | None
) -> None:
    """The site's own words, cleaned of URLs and secrets; sent once. A 401's words are the site's string."""
    _serve_film(http)
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Refused) as raised:
        _publisher().send(_publication())

    assert raised.value.words == (words or "Authentication Required: No valid API Key, Passkey, or Login Cookie found.")
    assert len(_posts(http)) == 1


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "boom"},
        {"status": 502, "body": "<html>Bad Gateway</html>"},
        {"status": 302, "headers": {"Location": "https://digitalcore.club/login"}},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("connection reset by peer")},
    ],
    ids=["500", "502", "302", "timeout", "reset"],
)
def test_no_usable_answer_is_unanswered_and_sent_once(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """The publication may be online: one request, never another."""
    _serve_film(http)
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Unanswered):
        _publisher().send(_publication())

    assert len(_posts(http)) == 1


# -- The keys ---------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["DIGITALCORE_API_KEY", "DIGITALCORE_PASSKEY"])
def test_no_key_or_no_passkey_says_so_and_asks_nothing(http: responses.RequestsMock, missing: str) -> None:
    """Without the key, or the passkey the announce URL needs, nothing leaves."""
    publisher = _publisher({name: value for name, value in ENV.items() if name != missing})

    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)
    with pytest.raises(NotSent):
        publisher.send(_publication())
    assert len(http.calls) == 0


def test_a_blank_secret_is_a_missing_one(http: responses.RequestsMock) -> None:
    """The environment's empty string is no key."""
    publisher = _publisher({"DIGITALCORE_API_KEY": "", "DIGITALCORE_PASSKEY": ""})

    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)
    assert len(http.calls) == 0


# -- The site's own torrent -------------------------------------------------------


def test_the_site_s_torrent_is_downloaded_with_the_key_in_a_header(http: responses.RequestsMock) -> None:
    """The torrent the site rewrote, by the id of its answer; the key is the session's header, never in the URL."""
    http.get(f"{BASE}/api/v1/torrents/download/981", body=TORRENT, content_type="application/x-bittorrent")

    assert _publisher().fetch(Published(site_id="981")) == TORRENT

    request = http.calls[0].request
    assert request.headers["X-API-KEY"] == API_KEY
    assert API_KEY not in request.url


@pytest.mark.parametrize("site_id", ["", "../../x", "a/b", "a?b=c", "9 9", "abc", "-1", "9" * 13])
def test_a_download_needs_a_numeric_id(http: responses.RequestsMock, site_id: str) -> None:
    """An id that could reach another path: nothing is requested."""
    with pytest.raises(ValueError, match="site"):
        _publisher().fetch(Published(site_id=site_id))
    assert len(http.calls) == 0


def test_an_answer_with_no_id_has_no_torrent_to_download(http: responses.RequestsMock) -> None:
    """The engine reads ``NotImplementedError`` as « no torrent of the site's »: ours is kept."""
    with pytest.raises(NotImplementedError):
        _publisher().fetch(Published(site_id=None))
    assert len(http.calls) == 0


def test_a_download_the_site_refuses_raises(http: responses.RequestsMock) -> None:
    """The engine reads any raise as « not taken »."""
    http.get(f"{BASE}/api/v1/torrents/download/981", status=403, json={"error": "forbidden"})

    with pytest.raises(ApiError):
        _publisher().fetch(Published(site_id="981"))


def test_a_download_without_a_key_asks_nothing(http: responses.RequestsMock) -> None:
    """Nothing to ask with."""
    with pytest.raises(NotSent):
        _publisher({}).fetch(Published(site_id="981"))
    assert len(http.calls) == 0


# -- Where it is built, and what is shipped off ------------------------------------


def test_the_supervisor_builds_it_beside_the_others() -> None:
    """The sheet the person reads and the worker's are made by the same table."""
    from personalscraper.app.supervisor.cross_seed_execution import publishers_of  # noqa: PLC0415 — heavy import

    built = publishers_of(EventBus())

    assert set(built) >= {"c411", "v3x", "digitalcore"}
    assert isinstance(built["digitalcore"], DigitalCorePublisher)


def test_the_example_configuration_does_not_switch_uploads_on() -> None:
    """Inert as shipped: the tracker's block says ``accepts_uploads: false`` and ``enabled: false``."""
    from pathlib import Path  # noqa: PLC0415 — only this test reads the file

    import json5  # noqa: PLC0415 — idem

    example = json5.loads(Path("config.example/tracker.json5").read_text(encoding="utf-8"))
    block = example["tracker"]["providers"]["digitalcore"]

    assert block["accepts_uploads"] is False
    assert block["enabled"] is False
