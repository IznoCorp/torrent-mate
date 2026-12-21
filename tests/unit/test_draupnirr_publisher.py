"""draupnirr's publisher: the rules, the request, what each answer means, the question by hash and the site's torrent.

No request leaves the machine: ``responses`` serves every answer. The shapes are the ones the site's wiki gives
(``docs/reference/draupnirr-api.md``, « Upload »); no upload was ever captured, so a body beyond the fields the
wiki names is made up. The keys are planted values.
"""

from __future__ import annotations

from collections.abc import Iterator
from email.parser import BytesParser
from email.policy import default as email_policy
from typing import Any

import pytest
import requests
import responses
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError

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
    TorrentPublisher,
    Unanswered,
)
from personalscraper.api.tracker.draupnirr_publish import DRAUPNIRR_RULES, DraupnirrPublisher
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.conf import ids as CID
from personalscraper.core.event_bus import EventBus

BASE = "https://draupnirr.xyz"
UPLOAD_URL = f"{BASE}/api/upload"
KEY = "PLANTEDdrp0passkey1111aaaa"
ENV = {"DRAUPNIRR_API_KEY": KEY}

TORRENT = b"d4:infod6:lengthi1eee"
REPORT = "General\nComplete name : Great.Film.mkv\n\nVideo\nFormat : HEVC\n\nAudio\nFormat : E-AC-3\n"
OWN_NFO = b"The release's own NFO, an ASCII banner.\n"
DESCRIPTION = "[center][h2]Great Film (2024)[/h2][/center] A film about a film."
POSTER = "https://image.tmdb.org/t/p/w500/abc.jpg"
FILM = "Great.Film.2024.MULTi.1080p.BluRay.x265-GRP"
SHOW = "Some.Show.S02E03.MULTi.1080p.WEB-DL.H264-GRP"
HASH = "ab" * 20
SQID = "Xk3Qm9"


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the publisher's request spacing: nothing here reaches a tracker."""
    monkeypatch.setattr(RateLimiter, "acquire", lambda self: None)


@pytest.fixture
def http() -> Iterator[responses.RequestsMock]:
    """Serve the answers; a request nothing serves fails the test."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        yield mock


def _publisher(env: dict[str, str] | None = None) -> DraupnirrPublisher:
    return DraupnirrPublisher.from_env(ENV if env is None else env, event_bus=EventBus())


def _publication(
    title: str = FILM,
    *,
    category: str = CID.MOVIES,
    language: str = "MULTI",
    source: str = "BluRay",
    nfo: bytes = OWN_NFO,
    mediainfo: str = REPORT,
    poster_url: str | None = POSTER,
    tmdb_id: int | None = 603,
    torrent: bytes | None = TORRENT,
    season: int | None = None,
    episode: int | None = None,
    files: tuple[tuple[str, int], ...] | None = None,
) -> Publication:
    return Publication(
        title=title,
        category=category,
        language=language,
        source=source,
        resolution="1080p",
        nfo=nfo,
        description=DESCRIPTION,
        files=files if files is not None else ((f"{title}.mkv", 1),),
        season=season,
        episode=episode,
        torrent=torrent,
        mediainfo=mediainfo,
        poster_url=poster_url,
        tmdb_id=tmdb_id,
        imdb_id="tt0133093",
    )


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


def _sent(
    http: responses.RequestsMock, publication: Publication
) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    """Send a publication the site takes, and return what left."""
    http.post(UPLOAD_URL, status=201, json={"id": SQID, "infohash": HASH, "status": "approved"})
    _publisher().send(publication)
    return _parts(http.calls[0].request)


# -- The contract and the rules -------------------------------------------------


def test_it_offers_the_contract_the_question_by_hash_and_the_category_words_and_no_more() -> None:
    """Publish only: no draft is documented, and the site's bot writes every name."""
    publisher = _publisher()

    assert isinstance(publisher, TorrentPublisher)
    assert isinstance(publisher, CategoryNamer)
    assert isinstance(publisher, HashAsker)
    assert not isinstance(publisher, DraftKeeper)
    assert not isinstance(publisher, ReleaseNamer)


def test_the_rules_are_draupnirr_s() -> None:
    """Its own tag, the wiki's two bounds, a French description, no seeding before the submission."""
    rules = _publisher().rules

    assert rules is DRAUPNIRR_RULES
    assert rules.source_tag == "DRAUPNIRR"
    assert rules.description_language == "fr"
    assert rules.seeds_first is False
    assert rules.max_torrent_bytes == 10_000_000
    assert rules.max_nfo_bytes == 512_000
    assert rules.piece_sizes[-1][0] is None


def test_the_announce_url_is_the_one_the_wiki_gives_and_the_key_stays_out_of_the_repr() -> None:
    """The passkey is the one secret: the announce URL carries it, and no repr does."""
    publisher = _publisher()

    assert publisher.announce_url() == f"https://draupnirr.xyz/announce/{KEY}"
    assert KEY not in repr(publisher)


def test_without_a_key_there_is_no_announce_url() -> None:
    """No URL is made up."""
    with pytest.raises(ValueError, match="DRAUPNIRR_API_KEY"):
        _publisher({}).announce_url()


def test_a_device_token_is_no_announce_key() -> None:
    """A ``drp_`` token opens the API and never the announce: a torrent made with it could not be seeded."""
    publisher = _publisher({"DRAUPNIRR_API_KEY": "drp_plantedtoken"})

    with pytest.raises(ValueError, match="announce"):
        publisher.announce_url()
    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)


# -- The request ----------------------------------------------------------------


def test_a_film_leaves_with_the_fields_the_wiki_names(http: responses.RequestsMock) -> None:
    """The key as a header, the category's slug, the BBCode, the report, the NFO as a file, the work's TMDB id."""
    published = None
    http.post(UPLOAD_URL, status=201, json={"id": SQID, "infohash": HASH.upper(), "status": "approved"})

    published = _publisher().send(_publication())

    assert published == Published(site_id=SQID, info_hash=HASH)
    assert [call.request.method for call in http.calls] == ["POST"]
    request = http.calls[0].request
    assert request.headers["X-Api-Key"] == KEY
    assert KEY not in request.url
    fields, files = _parts(request)
    assert fields == {
        "category": "films-film",
        "description": DESCRIPTION,
        "description_format": "bbcode",
        "mediainfo": REPORT,
        "meta[tmdb_id]": "603",
        "meta[tmdb_type]": "movie",
        "meta[poster_url]": POSTER,
        "meta[facets][source]": "Bluray",
        "meta[facets][group]": "GRP",
    }
    assert files == {"torrent": (f"{FILM}.torrent", TORRENT), "nfo": ("release.nfo", OWN_NFO)}


def test_nothing_the_wiki_does_not_name_is_sent(http: responses.RequestsMock) -> None:
    """No anonymity field exists, and the work's title, the year and the tags are never made up."""
    fields, _files = _sent(http, _publication())

    names = set(fields)
    assert not {"anonymous", "anonymousUpload", "apikey"} & names
    assert not {"meta[work_title]", "meta[year]", "meta[tags][]", "meta[isbn]", "meta[virustotal]"} & names
    assert not {name for name in names if name.startswith("meta[tmdb_collection") or name.startswith("meta[tmdb_pack")}


def test_a_series_episode_is_marked_and_typed_tv(http: responses.RequestsMock) -> None:
    """The episode marker is the one thing no probe guesses of a series: ``S02E03``."""
    fields, _files = _sent(
        http, _publication(SHOW, category=CID.TV_SHOWS, source="WEB-DL", season=2, episode=3, tmdb_id=1396)
    )

    assert fields["category"] == "series"
    assert fields["meta[tmdb_type]"] == "tv"
    assert fields["meta[tmdb_id]"] == "1396"
    assert fields["meta[episode]"] == "S02E03"
    assert fields["meta[facets][source]"] == "WEB.DL"


def test_a_whole_season_is_marked_without_an_episode(http: responses.RequestsMock) -> None:
    """``S02``, as the wiki writes a complete season."""
    fields, _files = _sent(
        http, _publication("Some.Show.S02.MULTi.1080p.WEB.H264-GRP", category=CID.ANIME, season=2, episode=None)
    )

    assert fields["meta[episode]"] == "S02"


@pytest.mark.parametrize(
    ("category", "slug"),
    [
        (CID.MOVIES, "films-film"),
        (CID.MOVIES_ANIMATION, "films"),
        (CID.MOVIES_DOCUMENTARY, "films"),
        (CID.STANDUP, "films"),
        (CID.THEATER, "films"),
        (CID.TV_SHOWS, "series"),
        (CID.TV_SHOWS_ANIMATION, "series"),
        (CID.TV_SHOWS_DOCUMENTARY, "series"),
        (CID.ANIME, "series"),
    ],
)
def test_the_category_is_the_slug_the_wiki_states_for_the_kind(
    http: responses.RequestsMock, category: str, slug: str
) -> None:
    """``films-film`` for a plain film, the family's slug for the other kinds."""
    series = category in CID.TV_CATEGORY_IDS
    fields, _files = _sent(
        http, _publication(category=category, season=1 if series else None, episode=1 if series else None)
    )

    assert fields["category"] == slug


@pytest.mark.parametrize(
    ("category", "words"),
    [(CID.MOVIES, "films-film"), (CID.TV_SHOWS, "series"), (CID.ANIME, "series"), (CID.AUDIOBOOKS, None), ("", None)],
)
def test_a_category_is_said_as_the_slug_it_is_sent_as(category: str, words: str | None) -> None:
    """The sheet the person reads says where it goes; a kind the site has no slug for is none."""
    assert _publisher().category_words(category) == words


@pytest.mark.parametrize(
    ("source", "title", "expected"),
    [
        ("BluRay", FILM, "Bluray"),
        ("WEB-DL", FILM, "WEB.DL"),
        ("WEBRip", FILM, "WEBRip"),
        ("WEB", FILM, "WEB"),
        ("HDTV", FILM, "HDTV"),
        ("BDRip", FILM, "BDRip"),
        ("DVDRip", FILM, "DVDRip"),
        ("UHD BluRay", FILM, "UHD.Bluray"),
        ("BluRay", "Great.Film.2024.MULTi.1080p.BluRay.REMUX.AVC-GRP", "Bluray.Remux"),
        ("Streaming", FILM, None),
        ("", FILM, None),
    ],
)
def test_the_source_is_sent_only_when_it_is_a_word_of_the_closed_vocabulary(
    http: responses.RequestsMock, source: str, title: str, expected: str | None
) -> None:
    """A value outside the list is refused, not copied: a source that is not one of the wiki's words is left out."""
    fields, _files = _sent(http, _publication(title, source=source))

    assert fields.get("meta[facets][source]") == expected


@pytest.mark.parametrize(
    ("title", "group"),
    [(FILM, "GRP"), ("Great.Film.2024.MULTi.1080p.WEB.x265-Some-Team", "Team"), ("Great.Film.2024.MULTi.1080p", None)],
)
def test_the_group_is_the_name_s_suffix_when_it_has_one(
    http: responses.RequestsMock, title: str, group: str | None
) -> None:
    """The team the name ends with, nothing when it ends with none."""
    fields, _files = _sent(http, _publication(title))

    assert fields.get("meta[facets][group]") == group


def test_a_poster_a_report_and_an_nfo_are_left_out_when_there_is_none(http: responses.RequestsMock) -> None:
    """An empty field is not sent: the NFO is optional on a film, and Ratatosk writes one."""
    fields, files = _sent(http, _publication(nfo=b"", mediainfo="", poster_url=None))

    assert not {"mediainfo", "meta[poster_url]"} & set(fields)
    assert set(files) == {"torrent"}


def test_an_nfo_that_is_the_report_is_not_given_twice(http: responses.RequestsMock) -> None:
    """The sheet makes the report the NFO when the release has none: it goes in its own field only."""
    fields, files = _sent(http, _publication(nfo=REPORT.encode()))

    assert fields["mediainfo"] == REPORT
    assert set(files) == {"torrent"}


def test_an_nfo_over_the_bound_is_not_sent(http: responses.RequestsMock) -> None:
    """512 KB at most: a larger one would be refused, and the film does not need it."""
    _fields, files = _sent(http, _publication(nfo=b"x" * (DRAUPNIRR_RULES.max_nfo_bytes + 1)))

    assert set(files) == {"torrent"}


# -- What stops a publication before the site is asked ---------------------------


@pytest.mark.parametrize(
    ("kwargs", "issue"),
    [
        ({"title": "Great.Film.2024.MULTi.2160p.COMPLETE.UHD.Bluray.H265-GRP"}, "category_unknown"),
        ({"title": "Great.Film.2024.BDMV-GRP"}, "category_unknown"),
        ({"files": (("Great.Film/BDMV/STREAM/00001.m2ts", 1),)}, "category_unknown"),
        ({"files": (("Great.Film.iso", 1),)}, "category_unknown"),
        ({"title": "Great.Film.2024.VO.1080p.BluRay.x265-GRP", "language": "VO"}, "category_unknown"),
        ({"category": CID.AUDIOBOOKS}, "category_unknown"),
        ({"category": "custom_category"}, "category_unknown"),
        ({"tmdb_id": None}, "medium_unidentified"),
        ({"category": CID.TV_SHOWS, "title": SHOW, "season": None, "episode": None}, "kind_unsupported"),
        ({"category": CID.TV_PROGRAMS, "title": "Show.2024.03.15.FRENCH.1080p.HDTV.x264-GRP"}, "kind_unsupported"),
    ],
    ids=[
        "complete-disc",
        "bdmv-name",
        "bdmv-folder",
        "iso-file",
        "vo",
        "audiobook",
        "custom",
        "no-tmdb",
        "series-no-season",
        "tv-programme",
    ],
)
def test_what_the_wiki_sends_elsewhere_or_asks_more_of_is_said_and_nothing_is_asked(
    http: responses.RequestsMock, kwargs: dict[str, Any], issue: str
) -> None:
    """A disc image, a VO release, an unknown kind, no TMDB association, no season: an issue, no request."""
    publisher = _publisher()

    assert publisher.check(_publication(**kwargs)) == (issue,)
    with pytest.raises(NotSent):
        publisher.send(_publication(**kwargs))
    assert len(http.calls) == 0


@pytest.mark.parametrize(
    "title",
    [
        "Some.Show.S01.COMPLETE.MULTi.1080p.WEB.DL.x264-GRP",
        "Some.Show.COMPLETE.MULTi.1080p.WEB.DL.x264-GRP",
        "Some.Show.S01.MULTi.1080p.BluRay.COMPLETE.x264-GRP",
    ],
    ids=["season-pack", "finished-series", "complete-after-the-source"],
)
def test_a_finished_series_pack_is_not_a_disc(title: str) -> None:
    """The wiki's ``COMPLETE`` is a series marker too: only its three disc sources make a disc."""
    publication = _publication(title, category=CID.TV_SHOWS, source="WEB-DL", season=1, episode=None)

    assert _publisher().check(publication) == ()


@pytest.mark.parametrize(
    "title",
    [
        "Some.Show.S01.MULTi.1080p.COMPLETE.Bluray.AVC-GRP",
        "Some.Show.S01.MULTi.2160p.COMPLETE.UHD.Bluray.HEVC-GRP",
        "Some.Show.S01.MULTi.COMPLETE.DVD.MPEG2-GRP",
        "Great.Film.2024.MULTi.1080p.COMPLETE.BLURAY.AVC-GRP",
    ],
    ids=["series-bluray", "series-uhd", "series-dvd", "film-upper-case"],
)
def test_the_wiki_s_three_complete_disc_sources_are_still_a_disc(title: str) -> None:
    """``COMPLETE.Bluray``, ``COMPLETE.UHD.Bluray`` and ``COMPLETE.DVD`` are discs, a series' included."""
    series = title.startswith("Some.Show")
    publication = _publication(
        title, category=CID.TV_SHOWS if series else CID.MOVIES, season=1 if series else None, episode=None
    )

    assert _publisher().check(publication) == ("category_unknown",)


def test_a_clean_sheet_has_no_issue_and_a_check_asks_nothing(http: responses.RequestsMock) -> None:
    """Every rule here is the publisher's own: the site is not read to check a sheet."""
    assert _publisher().check(_publication(torrent=None)) == ()
    assert _publisher().check(_publication(torrent=None), read_rules=False) == ()
    assert len(http.calls) == 0


def test_a_sending_needs_the_torrent(http: responses.RequestsMock) -> None:
    """A publication whose torrent is not built is a caller's mistake."""
    with pytest.raises(ValueError, match="torrent"):
        _publisher().send(_publication(torrent=None))
    assert len(http.calls) == 0


@pytest.mark.parametrize("env", [{}, {"DRAUPNIRR_API_KEY": ""}, {"DRAUPNIRR_API_KEY": "drp_plantedtoken"}])
def test_no_usable_key_says_so_and_asks_nothing(http: responses.RequestsMock, env: dict[str, str]) -> None:
    """Without the passkey, or with a device token, nothing leaves."""
    publisher = _publisher(env)

    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)
    with pytest.raises(NotSent):
        publisher.send(_publication())
    assert len(http.calls) == 0


# -- What each answer means ------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "published"),
    [
        (
            {"status": 201, "json": {"id": SQID, "infohash": HASH, "status": "approved", "awaiting_validation": True}},
            Published(SQID, HASH),
        ),
        ({"status": 201, "json": {"id": SQID, "infohash": HASH.upper(), "status": "pending"}}, Published(SQID, HASH)),
        ({"status": 200, "json": {"id": SQID, "infohash": HASH}}, Published(SQID, HASH)),
        ({"status": 201, "json": {"id": SQID, "infohash": "not-a-hash"}}, Published(SQID)),
        ({"status": 201, "json": {"id": SQID}}, Published(SQID)),
        ({"status": 201, "json": {"id": 12, "infohash": HASH}}, Published(None, HASH)),
        ({"status": 201, "json": {"id": "../x", "infohash": HASH}}, Published(None, HASH)),
        ({"status": 201, "json": {"id": True}}, Published()),
        ({"status": 201, "json": {"ok": True}}, Published()),
        ({"status": 201, "json": [1, 2]}, Published()),
        ({"status": 201, "body": "<html>done</html>"}, Published()),
        ({"status": 204, "body": ""}, Published()),
    ],
)
def test_a_2xx_is_accepted_understood_or_not(
    http: responses.RequestsMock, answer: dict[str, Any], published: Published
) -> None:
    """The status says it was taken; the id is an opaque sqid, never a number; what is not understood is no refusal."""
    http.post(UPLOAD_URL, **answer)

    assert _publisher().send(_publication()) == published


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        ({"status": 401, "json": {"error": "invalid api key"}}, "invalid api key"),
        ({"status": 403, "json": {"error": "uploads disabled"}}, "uploads disabled"),
        ({"status": 422, "json": {"error": "torrent is not private"}}, "torrent is not private"),
        ({"status": 422, "json": {"error": "duplicate infohash"}}, "duplicate infohash"),
        (
            {"status": 422, "json": {"error": "\N{CHIPMUNK} Ratatosk refused: exe"}},
            "\N{CHIPMUNK} Ratatosk refused: exe",
        ),
        ({"status": 429, "body": "Too many uploads"}, "Too many uploads"),
        ({"status": 422, "json": {"message": "Missing torrent"}}, "Missing torrent"),
        ({"status": 400, "body": "<html><body><h1>Bad request</h1></body></html>"}, "Bad request"),
        ({"status": 422, "json": {"errors": ["file"]}}, '{"errors": ["file"]}'),
        ({"status": 422, "json": {"error": f"key {KEY} of {BASE}/x/{KEY} {KEY} refused"}}, "key of refused"),
    ],
)
def test_a_4xx_is_refused_with_its_words_a_duplicate_included(
    http: responses.RequestsMock, answer: dict[str, Any], words: str
) -> None:
    """The site's own words (its ``error``), cleaned of URLs and secrets; sent once."""
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Refused) as raised:
        _publisher().send(_publication())

    assert raised.value.words == words
    assert len(_posts(http)) == 1


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "boom"},
        {"status": 502, "body": "<html>Bad Gateway</html>"},
        {"status": 302, "headers": {"Location": "https://draupnirr.xyz/login"}},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("connection reset by peer")},
    ],
    ids=["500", "502", "302", "timeout", "reset"],
)
def test_no_usable_answer_is_unanswered_and_sent_once(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """The publication may be online: one request, never another."""
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Unanswered):
        _publisher().send(_publication())

    assert len(_posts(http)) == 1


def _never_connected() -> requests.ConnectionError:
    """Return what ``requests`` raises when the connection to the host timed out before it was made."""
    reason = ConnectTimeoutError(None, "connection timed out")
    return requests.ConnectionError(MaxRetryError(None, UPLOAD_URL, reason=reason))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "failure",
    [requests.ConnectTimeout("connect timed out"), _never_connected()],
    ids=["connect-timeout", "wrapped-connect-timeout"],
)
def test_a_connection_never_made_is_not_sent_and_asked_once(http: responses.RequestsMock, failure: Exception) -> None:
    """DESIGN § 2.6: nothing left, so the gesture may be made again; an unanswered one never is."""
    http.post(UPLOAD_URL, body=failure)

    with pytest.raises(NotSent):
        _publisher().send(_publication())

    assert len(_posts(http)) == 1


def test_a_refusal_s_words_are_cut_at_300_characters(http: responses.RequestsMock) -> None:
    """What the site writes is stored and shown: never more than 300 characters of it."""
    http.post(UPLOAD_URL, status=422, json={"error": "word " * 100})

    with pytest.raises(Refused) as raised:
        _publisher().send(_publication())

    assert 0 < len(raised.value.words) <= 300


def test_an_nfo_in_the_dos_code_page_is_sent_as_it_is(http: responses.RequestsMock) -> None:
    """Scene banners are drawn in cp437, which is no UTF-8: the NFO's bytes leave untouched."""
    banner = b"\xdb\xdb\xb2\xb1\xb0 RELEASE \xb0\xb1\xb2\xdb\xdb\n"

    _fields, files = _sent(http, _publication(nfo=banner))

    assert files["nfo"] == ("release.nfo", banner)


# -- The question by hash ----------------------------------------------------------


def _hash_url(info_hash: str = HASH) -> str:
    return f"{BASE}/api/torrents/{info_hash}"


@pytest.mark.parametrize(
    ("answer", "found"),
    [
        (
            {"id": SQID, "infohash": HASH, "name": "Great.Film", "status": "approved", "file_count": 1},
            Published(SQID, HASH),
        ),
        ({"id": SQID, "status": "pending"}, Published(SQID, HASH)),
    ],
    ids=["approved", "pending"],
)
def test_a_release_the_site_lists_is_there(
    http: responses.RequestsMock, answer: dict[str, Any], found: Published
) -> None:
    """A 200 with a status a person can see: it is there; the key travels in the header, in no URL."""
    http.get(_hash_url(), json=answer)

    assert _publisher().ask_by_hash(HASH.upper()) == found

    request = http.calls[0].request
    assert request.headers["X-Api-Key"] == KEY
    assert KEY not in request.url


def test_the_hash_given_back_is_the_one_asked_not_the_site_s(http: responses.RequestsMock) -> None:
    """The site's answer names the sheet; the hash is ours, so another one in the answer changes nothing."""
    http.get(_hash_url(), json={"id": SQID, "infohash": "cd" * 20, "status": "approved"})

    assert _publisher().ask_by_hash(HASH) == Published(SQID, HASH)


def test_a_404_is_the_site_saying_it_has_none(http: responses.RequestsMock) -> None:
    """« unknown to the catalogue » is the wiki's own words for it: no exception, the site simply has none."""
    http.get(_hash_url(), status=404, json={"error": "not found"})

    assert _publisher().ask_by_hash(HASH) is None


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 200, "json": ["id"]},
        {"status": 200, "json": {"status": "approved"}},
        {"status": 200, "json": {"id": 5, "status": "approved"}},
        {"status": 200, "json": {"id": SQID}},
        {"status": 200, "json": {"id": SQID, "status": "rejected"}},
        {"status": 200, "body": "<html>login</html>"},
    ],
    ids=["list", "no-id", "numeric-id", "no-status", "unknown-status", "not-json"],
)
def test_an_answer_not_understood_proves_nothing(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """A 200 whose shape is not the wiki's is no « it is there » and no « it is not »."""
    http.get(_hash_url(), **answer)

    with pytest.raises(ValueError, match="hash"):
        _publisher().ask_by_hash(HASH)


@pytest.mark.parametrize("status", [401, 403, 422, 429, 500])
def test_a_refusal_or_a_failure_raises(http: responses.RequestsMock, status: int) -> None:
    """Anything but a 200 and a 404 is an exception: it says nothing of the publication."""
    http.get(_hash_url(), status=status, json={"error": "nope"})

    with pytest.raises(ApiError):
        _publisher().ask_by_hash(HASH)


@pytest.mark.parametrize("bad", ["", "xyz", "ab" * 19, "ab" * 21, "../x", f"{HASH}/download"])
def test_only_an_info_hash_is_asked(http: responses.RequestsMock, bad: str) -> None:
    """Nothing but 40 hexadecimal digits reaches the path."""
    with pytest.raises(ValueError, match="info-hash"):
        _publisher().ask_by_hash(bad)
    assert len(http.calls) == 0


def test_a_question_without_a_key_asks_nothing(http: responses.RequestsMock) -> None:
    """Nothing to ask with."""
    with pytest.raises(NotSent):
        _publisher({}).ask_by_hash(HASH)
    assert len(http.calls) == 0


# -- The site's own torrent -------------------------------------------------------


def test_the_site_s_torrent_is_downloaded_with_the_key_in_a_header(http: responses.RequestsMock) -> None:
    """By the sqid of its answer; the key is the session's header, never in the URL."""
    http.get(f"{BASE}/api/torrents/{SQID}/download", body=TORRENT, content_type="application/x-bittorrent")

    assert _publisher().fetch(Published(site_id=SQID)) == TORRENT

    request = http.calls[0].request
    assert request.headers["X-Api-Key"] == KEY
    assert KEY not in request.url


def test_a_download_is_never_redirected_with_the_key_in_the_headers(http: responses.RequestsMock) -> None:
    """The passkey is the account's only secret: a 3xx is a failure, and nothing is asked of where it points."""
    elsewhere = "https://elsewhere.example/torrent"
    http.get(
        f"{BASE}/api/torrents/{SQID}/download", status=302, headers={"Location": elsewhere}, body="<html>moved</html>"
    )
    http.get(elsewhere, body=TORRENT)

    with pytest.raises(ApiError) as raised:
        _publisher().fetch(Published(site_id=SQID))

    assert raised.value.http_status == 302
    assert [call.request.url for call in http.calls] == [f"{BASE}/api/torrents/{SQID}/download"]


def test_a_download_over_the_torrent_bound_is_refused(http: responses.RequestsMock) -> None:
    """A torrent past 10 MB is no torrent of the site's: the stream is cut."""
    http.get(f"{BASE}/api/torrents/{SQID}/download", body=b"x" * (DRAUPNIRR_RULES.max_torrent_bytes + 1))

    with pytest.raises(ValueError, match="max_bytes"):
        _publisher().fetch(Published(site_id=SQID))


@pytest.mark.parametrize("site_id", ["", "../../x", "a/b", "a?b=c", "9 9", "a" * 65])
def test_a_download_needs_an_id_that_is_one_path_segment(http: responses.RequestsMock, site_id: str) -> None:
    """An id that could reach another path: nothing is requested."""
    with pytest.raises(ValueError, match="site"):
        _publisher().fetch(Published(site_id=site_id))
    assert len(http.calls) == 0


def test_an_answer_with_no_id_has_no_torrent_to_download(http: responses.RequestsMock) -> None:
    """The engine reads ``NotImplementedError`` as « no torrent of the site's »: ours is kept."""
    with pytest.raises(NotImplementedError):
        _publisher().fetch(Published(site_id=None))
    assert len(http.calls) == 0


@pytest.mark.parametrize("status", [403, 404])
def test_a_download_the_site_refuses_raises(http: responses.RequestsMock, status: int) -> None:
    """A quarantined release, a ratio under the floor: the engine reads any raise as « not taken »."""
    http.get(f"{BASE}/api/torrents/{SQID}/download", status=status, json={"error": "awaiting media verification"})

    with pytest.raises(ApiError):
        _publisher().fetch(Published(site_id=SQID))


def test_a_download_without_a_key_asks_nothing(http: responses.RequestsMock) -> None:
    """Nothing to ask with."""
    with pytest.raises(NotSent):
        _publisher({}).fetch(Published(site_id=SQID))
    assert len(http.calls) == 0


# -- Where it is built, and what is shipped off ------------------------------------


def test_the_supervisor_builds_it_beside_the_others() -> None:
    """The sheet the person reads and the worker's are made by the same table."""
    from personalscraper.app.supervisor.cross_seed_execution import publishers_of  # noqa: PLC0415 — heavy import

    built = publishers_of(EventBus())

    assert set(built) >= {"c411", "v3x", "digitalcore", "draupnirr"}
    assert isinstance(built["draupnirr"], DraupnirrPublisher)


def test_the_example_configuration_does_not_switch_uploads_on() -> None:
    """Inert as shipped: the tracker's block says ``accepts_uploads: false`` and ``enabled: false``."""
    from pathlib import Path  # noqa: PLC0415 — only this test reads the file

    import json5  # noqa: PLC0415 — idem

    example = json5.loads(Path("config.example/tracker.json5").read_text(encoding="utf-8"))
    block = example["tracker"]["providers"]["draupnirr"]

    assert block["accepts_uploads"] is False
    assert block["enabled"] is False
