"""v3x's publisher: the rules, the request, what each answer means, and the question by hash.

No request leaves the machine: ``responses`` serves every answer. The bodies are the shapes the wiki states
(``docs/reference/v3x-api.md``, « Upload »); no upload was ever captured, and the sub-category tree is made up
(its ids are, the names are the three the wiki gives). The keys are planted values.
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
from personalscraper.api.tracker.v3x_publish import V3X_RULES, V3xPublisher
from personalscraper.api.transport._rate import RateLimiter
from personalscraper.conf import ids as CID
from personalscraper.core.event_bus import EventBus

BASE = "https://api.v3x.club"
UPLOAD_URL = f"{BASE}/api/torrents"
TREE_URL = f"{BASE}/api/categories"
UPLOAD_KEY = "PLANTEDv3xupload2222222cccc"
PASSKEY = "PLANTEDv3xpass3333333dddd"
ENV = {"V3X_UPLOAD_API_KEY": UPLOAD_KEY, "V3X_PASSKEY": PASSKEY}

TORRENT = b"d4:infod6:lengthi1eee"
REPORT = "General\nComplete name : Great.Film.mkv\n\nVideo\nFormat : HEVC\n\nAudio\nFormat : E-AC-3\n"
OWN_NFO = b"The release's own NFO, an ASCII banner and no technical report.\n"
NFO_WITH_REPORT = ("Banner\n\n" + REPORT).encode()
DESCRIPTION = "[center]Great Film (2024)[/center] A film about a film."
FILM = "Great.Film.2024.MULTi.VFF.1080p.BluRay.HDLight.DTS.5.1.x265-GRP"
SHOW = "Some.Show.S02E03.FRENCH.1080p.WEB.H264-GRP"
HASH = "0123456789abcdef0123456789abcdef01234567"


def _name(category: str) -> str:
    """Return the sub-category name the publisher looks a library category up by: the tracker's own."""
    words = V3xPublisher(upload_key=None, passkey=None, event_bus=EventBus()).category_words(category)
    assert words is not None
    return words


#: The tree as the wiki describes it (``{categories: [{id, name, slug, subcategories}]}``); the ids are made up.
TREE: dict[str, Any] = {
    "categories": [
        {
            "id": 1,
            "name": "Video",
            "slug": "video",
            "subcategories": [
                {"id": 12, "name": _name(CID.MOVIES), "slug": "film"},
                {"id": 13, "name": _name(CID.TV_SHOWS), "slug": "series"},
                {"id": 14, "name": _name(CID.MOVIES_DOCUMENTARY), "slug": "documentary"},
            ],
        },
        {
            "id": 2,
            "name": "Audio",
            "slug": "audio",
            "subcategories": [{"id": 21, "name": "Music", "slug": "music"}],
        },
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


def _publisher(env: dict[str, str] | None = None) -> V3xPublisher:
    return V3xPublisher.from_env(ENV if env is None else env, event_bus=EventBus())


def _publication(
    title: str = FILM,
    *,
    category: str = CID.MOVIES,
    nfo: bytes = NFO_WITH_REPORT,
    mediainfo: str = "",
    tmdb_id: int | None = 603,
    imdb_id: str | None = None,
    torrent: bytes | None = TORRENT,
    season: int | None = None,
    episode: int | None = None,
) -> Publication:
    return Publication(
        title=title,
        category=category,
        language="MULTI",
        source="BluRay",
        resolution="1080p",
        nfo=nfo,
        description=DESCRIPTION,
        files=((f"{title}.mkv", 1),),
        season=season,
        episode=episode,
        torrent=torrent,
        mediainfo=mediainfo,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
    )


def _serve_tree(http: responses.RequestsMock, **answer: Any) -> None:
    http.get(TREE_URL, **(answer or {"json": TREE}))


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


def test_it_offers_the_contract_and_the_question_by_hash_and_no_more() -> None:
    """A publisher, asked by hash; no drafts (their answers are unread), and no renaming (names are kept)."""
    publisher = _publisher()

    assert isinstance(publisher, TorrentPublisher)
    assert isinstance(publisher, HashAsker)
    assert not isinstance(publisher, DraftKeeper)
    assert not isinstance(publisher, ReleaseNamer)


def test_the_rules_are_v3x_s() -> None:
    """The tag, the torrent's bound (32 MiB), no seeding before the submission."""
    rules = _publisher().rules

    assert rules is V3X_RULES
    assert rules.source_tag == "V3X"
    assert rules.max_torrent_bytes == 32 * 1024**2
    assert rules.seeds_first is False
    assert rules.description_language == "fr"
    assert rules.piece_sizes[-1][0] is None


def test_the_announce_url_carries_the_passkey_and_the_secrets_stay_out_of_the_repr() -> None:
    """The announce host of the wiki, passkey included."""
    publisher = _publisher()

    assert publisher.announce_url() == f"https://announce.v3x.club/announce/{PASSKEY}"
    assert PASSKEY not in repr(publisher)
    assert UPLOAD_KEY not in repr(publisher)


def test_without_a_passkey_there_is_no_announce_url() -> None:
    """No URL is made up."""
    with pytest.raises(ValueError, match="V3X_PASSKEY"):
        _publisher({}).announce_url()


# -- The request ----------------------------------------------------------------


def test_a_film_leaves_with_the_documented_fields(http: responses.RequestsMock) -> None:
    """Bearer only, the id read from the tree, the rights declared, the TMDB link, the NFO as text."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-1", "status": "active", "infoHash": HASH.upper()})

    published = _publisher().send(_publication())

    assert published == Published(site_id="abc-1", info_hash=HASH)
    assert [call.request.method for call in http.calls] == ["GET", "POST"]
    for call in http.calls:
        assert call.request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
        assert UPLOAD_KEY not in call.request.url
    fields, files = _parts(http.calls[1].request)
    assert fields == {
        "categoryId": "12",
        "rightsDeclared": "true",
        "tmdbUrl": "https://www.themoviedb.org/movie/603",
        "nfo": NFO_WITH_REPORT.decode(),
        "description": DESCRIPTION,
        "descriptionFormat": "standard",
    }
    assert files == {"file": (f"{FILM}.torrent", TORRENT)}


def test_a_series_leaves_with_its_own_sub_category_and_link(http: responses.RequestsMock) -> None:
    """The series sub-category, and TMDB's ``tv`` address."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-2"})

    _publisher().send(_publication(SHOW, category=CID.TV_SHOWS, season=2, episode=3, tmdb_id=2316))

    fields, _files = _parts(http.calls[1].request)
    assert (fields["categoryId"], fields["tmdbUrl"]) == ("13", "https://www.themoviedb.org/tv/2316")


def test_without_tmdb_the_imdb_link_is_given(http: responses.RequestsMock) -> None:
    """The site takes a TMDB or an IMDb link."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-3"})

    _publisher().send(_publication(tmdb_id=None, imdb_id="tt0133093"))

    fields, _files = _parts(http.calls[1].request)
    assert fields["tmdbUrl"] == "https://www.imdb.com/title/tt0133093/"
    assert "noTmdb" not in fields


def test_a_medium_with_neither_id_is_an_issue_the_person_settles(http: responses.RequestsMock) -> None:
    """The wiki asks a link for every film and series: none is made up, and ``noTmdb`` is never sent."""
    publisher = _publisher()
    unlinked = _publication(tmdb_id=None, imdb_id=None)

    assert publisher.check(replace(unlinked, torrent=None), read_rules=False) == ("medium_unidentified",)
    assert publisher.check(replace(unlinked, torrent=None)) == ("medium_unidentified",)
    with pytest.raises(NotSent):
        publisher.send(unlinked)
    assert len(http.calls) == 0


def test_the_report_is_added_to_an_nfo_that_holds_none(http: responses.RequestsMock) -> None:
    """A video's NFO needs a real MediaInfo dump: the release's own banner gets the main video's report after it."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-5"})

    _publisher().send(_publication(nfo=OWN_NFO, mediainfo=REPORT))

    fields, _files = _parts(http.calls[1].request)
    assert fields["nfo"] == OWN_NFO.decode() + "\n" + REPORT


def test_an_nfo_that_holds_the_report_is_not_given_a_second(http: responses.RequestsMock) -> None:
    """It is sent as it is."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-6"})

    _publisher().send(_publication(nfo=NFO_WITH_REPORT, mediainfo=REPORT))

    fields, _files = _parts(http.calls[1].request)
    assert fields["nfo"] == NFO_WITH_REPORT.decode()


def test_with_no_nfo_the_report_is_the_nfo(http: responses.RequestsMock) -> None:
    """The sheet makes the report the NFO when the release has none; either way the site gets one."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-7"})

    _publisher().send(_publication(nfo=b"", mediainfo=REPORT))

    fields, _files = _parts(http.calls[1].request)
    assert fields["nfo"] == REPORT


def test_an_nfo_in_a_legacy_code_page_is_still_text(http: responses.RequestsMock) -> None:
    """A scene NFO is often CP437, not UTF-8: it is read as CP437, never dropped nor made a crash."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-8"})
    banner = "██ release ██\n".encode("cp437")

    _publisher().send(_publication(nfo=banner, mediainfo=REPORT))

    fields, _files = _parts(http.calls[1].request)
    assert fields["nfo"].startswith("██ release ██")


def test_no_poster_and_no_language_leave(http: responses.RequestsMock) -> None:
    """An untrusted image host refuses the whole upload, and the language's values are unread: neither is sent."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "abc-9"})

    _publisher().send(replace(_publication(), poster_url="https://image.tmdb.org/t/p/w500/abc.jpg"))

    fields, _files = _parts(http.calls[1].request)
    assert not {"posterUrl", "backdropUrl", "language", "releaseName", "anonymous", "teamRelease"} & set(fields)


@pytest.mark.parametrize(
    ("category", "sub_category"),
    [
        (CID.MOVIES, "12"),
        (CID.MOVIES_ANIMATION, "12"),
        (CID.MOVIES_DOCUMENTARY, "14"),
        (CID.TV_SHOWS, "13"),
        (CID.TV_SHOWS_ANIMATION, "13"),
        (CID.ANIME, "13"),
    ],
)
def test_each_category_the_wiki_names_has_its_sub_category(
    http: responses.RequestsMock, category: str, sub_category: str
) -> None:
    """Only what the wiki's sentences say: a film, a series, a documentary."""
    _serve_tree(http)
    http.post(UPLOAD_URL, status=201, json={"id": "x"})

    _publisher().send(_publication(category=category))

    assert _parts(http.calls[1].request)[0]["categoryId"] == sub_category


@pytest.mark.parametrize(
    "category", [CID.TV_SHOWS_DOCUMENTARY, CID.TV_PROGRAMS, CID.STANDUP, CID.THEATER, CID.AUDIOBOOKS, ""]
)
def test_a_category_the_wiki_does_not_name_is_said_without_asking_the_site(
    http: responses.RequestsMock, category: str
) -> None:
    """No sub-category is guessed: ``category_unknown``, nothing asked and nothing sent."""
    publisher = _publisher()

    assert publisher.check(_publication(category=category, torrent=None)) == ("category_unknown",)
    with pytest.raises(NotSent):
        publisher.send(_publication(category=category))
    assert len(http.calls) == 0


def test_a_category_is_said_in_the_site_s_own_words() -> None:
    """The sheet shows the sub-category the publication would go to, or none; animation goes with its parent."""
    publisher = _publisher()
    film, series, documentary = (_name(CID.MOVIES), _name(CID.TV_SHOWS), _name(CID.MOVIES_DOCUMENTARY))

    assert len({film, series, documentary}) == 3
    assert publisher.category_words(CID.MOVIES_ANIMATION) == film
    assert publisher.category_words(CID.ANIME) == publisher.category_words(CID.TV_SHOWS_ANIMATION) == series
    assert publisher.category_words(CID.THEATER) is None
    assert publisher.category_words("") is None


def test_a_check_asks_the_tree_and_a_clean_sheet_has_no_issue(http: responses.RequestsMock) -> None:
    """The tree is read once, with the key in the header."""
    _serve_tree(http)

    assert _publisher().check(_publication(torrent=None)) == ()
    assert len(http.calls) == 1
    assert http.calls[0].request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"


def test_a_check_of_a_blocked_sheet_asks_nothing(http: responses.RequestsMock) -> None:
    """``read_rules=False``."""
    assert _publisher().check(_publication(torrent=None), read_rules=False) == ()
    assert len(http.calls) == 0


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "body": "<html>Server error</html>"},
        {"status": 401, "json": {"error": "unauthenticated"}},
        {"status": 200, "body": "<html>maintenance</html>"},
        {"status": 200, "json": {"categories": []}},
        {"status": 200, "json": {"categories": "none"}},
        {"status": 200, "json": {"nothing": 1}},
        {"status": 200, "json": {"categories": [{"name": "Films", "subcategories": [{"id": 1, "name": "Film"}] * 2}]}},
        {"status": 200, "json": {"categories": [{"subcategories": [{"id": "twelve", "name": "Film"}]}]}},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("refused")},
    ],
    ids=[
        "500",
        "401",
        "not-json",
        "empty",
        "not-a-list",
        "no-tree",
        "name-twice",
        "id-not-a-number",
        "timeout",
        "none",
    ],
)
def test_a_tree_unread_sends_nothing(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """``rules_unread``: no id is guessed, and nothing leaves."""
    _serve_tree(http, **answer)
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
        (
            {"status": 201, "json": {"id": "u-1", "status": "pending_review", "infoHash": HASH, "uploadBonus": 5}},
            Published("u-1", HASH),
        ),
        ({"status": 201, "json": {"id": "u-2", "status": "active", "infoHash": "not a hash"}}, Published("u-2")),
        ({"status": 200, "json": {"id": "u-3", "status": "pending_review", "resubmitted": True}}, Published("u-3")),
        (
            {"status": 200, "json": {"id": "u-4", "enriched": True, "updated": ["poster"], "ignored": []}},
            Published("u-4"),
        ),
        ({"status": 200, "json": {"success": True}}, Published()),
        ({"status": 201, "json": {"id": 77}}, Published("77")),
        ({"status": 200, "json": {"id": True}}, Published()),
        ({"status": 200, "json": [1, 2]}, Published()),
        ({"status": 200, "body": "<html>done</html>"}, Published()),
        ({"status": 204, "body": ""}, Published()),
    ],
)
def test_a_2xx_is_accepted_understood_or_not(
    http: responses.RequestsMock, answer: dict[str, Any], published: Published
) -> None:
    """The status says it was taken; an unknown body gives no site id, never a refusal."""
    _serve_tree(http)
    http.post(UPLOAD_URL, **answer)

    assert _publisher().send(_publication()) == published


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        ({"status": 409, "json": {"error": "duplicate", "id": "u-9", "infoHash": HASH}}, "duplicate"),
        (
            {"status": 409, "json": {"error": "duplicate_content", "id": "u-9", "name": "Great.Film.2024"}},
            "duplicate_content: Great.Film.2024",
        ),
        ({"status": 429, "json": {"error": "review_quota"}}, "review_quota"),
        ({"status": 403, "json": {"error": "upload_blocked"}}, "upload_blocked"),
        ({"status": 413, "json": {"error": "file_too_large"}}, "file_too_large"),
        ({"status": 401, "json": {"error": "unauthenticated"}}, "unauthenticated"),
        ({"status": 400, "json": {"error": "mediainfo_required"}}, "mediainfo_required"),
        ({"status": 400, "json": {"error": "rights_not_declared"}}, "rights_not_declared"),
        (
            {"status": 400, "json": {"error": "ddl_source", "mark": "Wawacity", "where": "name"}},
            "ddl_source: Wawacity name",
        ),
        (
            {"status": 400, "json": {"error": "nfo_wrong_file", "file": "Other.Film.mkv"}},
            "nfo_wrong_file: Other.Film.mkv",
        ),
        (
            {"status": 400, "json": {"error": "image_host_untrusted", "field": "posterUrl"}},
            "image_host_untrusted: posterUrl",
        ),
        ({"status": 400, "json": {"message": "Bad title"}}, "Bad title"),
        ({"status": 400, "body": "<html><body><h1>Bad request</h1></body></html>"}, "Bad request"),
        ({"status": 400, "json": {"errors": ["title"]}}, '{"errors": ["title"]}'),
        (
            {"status": 403, "json": {"error": f"key {UPLOAD_KEY} of {BASE}/announce/{PASSKEY} {PASSKEY} refused"}},
            "key of refused",
        ),
    ],
)
def test_a_4xx_is_refused_with_its_words_a_duplicate_and_a_quota_included(
    http: responses.RequestsMock, answer: dict[str, Any], words: str
) -> None:
    """The tracker's own code and the details it gave, cleaned of URLs and secrets; sent once."""
    _serve_tree(http)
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
        {"status": 302, "headers": {"Location": "https://v3x.club/login"}},
        {"body": requests.ReadTimeout("read timed out")},
        {"body": requests.ConnectionError("connection reset by peer")},
    ],
    ids=["500", "502", "302", "timeout", "reset"],
)
def test_no_usable_answer_is_unanswered_and_sent_once(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """The publication may be online: one request, never another."""
    _serve_tree(http)
    http.post(UPLOAD_URL, **answer)

    with pytest.raises(Unanswered):
        _publisher().send(_publication())

    assert len(_posts(http)) == 1


# -- The keys ---------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["V3X_UPLOAD_API_KEY", "V3X_PASSKEY"])
def test_no_upload_key_says_so_and_asks_nothing(http: responses.RequestsMock, missing: str) -> None:
    """Without the key, or the passkey the announce URL needs, nothing leaves."""
    publisher = _publisher({name: value for name, value in ENV.items() if name != missing})

    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)
    with pytest.raises(NotSent):
        publisher.send(_publication())
    assert len(http.calls) == 0


def test_the_search_key_alone_publishes_nothing(http: responses.RequestsMock) -> None:
    """``V3X_API_KEY`` (the ``torznab`` scope) is not the upload key."""
    publisher = _publisher({"V3X_API_KEY": "PLANTEDv3xsearch4444eeee"})

    assert publisher.check(_publication(torrent=None)) == ("upload_key_missing",)
    assert len(http.calls) == 0


# -- The question by hash ---------------------------------------------------------


def _exists_url(info_hash: str = HASH) -> str:
    return f"{BASE}/api/torrents/exists?infohash={info_hash}"


@pytest.mark.parametrize(
    ("answer", "found"),
    [
        (
            {"exists": True, "id": "u-1", "name": "Great.Film", "slug": "great-film", "status": "active"},
            Published("u-1", HASH),
        ),
        ({"exists": True, "id": 5, "status": "pending_review"}, Published("5", HASH)),
        ({"exists": False}, None),
        ({"exists": True, "id": "u-2", "status": "rejected"}, None),
        ({"exists": True, "id": "u-3"}, None),
    ],
    ids=["active", "pending-review", "absent", "another-status", "no-status"],
)
def test_it_is_there_when_the_site_lists_it(
    http: responses.RequestsMock, answer: dict[str, Any], found: Published | None
) -> None:
    """Only a listed sheet, active or awaiting review, is « there »; the question carries the key as a header."""
    http.get(_exists_url(), json=answer)

    assert _publisher().ask_by_hash(HASH.upper()) == found

    request = http.calls[0].request
    assert request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert UPLOAD_KEY not in request.url


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 200, "json": ["exists"]},
        {"status": 200, "json": {"found": True}},
        {"status": 200, "json": {"exists": "yes", "id": "u-1", "status": "active"}},
        {"status": 200, "body": "<html>maintenance</html>"},
    ],
    ids=["list", "no-exists", "not-a-boolean", "not-json"],
)
def test_an_answer_not_understood_proves_nothing(http: responses.RequestsMock, answer: dict[str, Any]) -> None:
    """It raises, and what raises is read as « no information » by the engine."""
    http.get(_exists_url(), **answer)

    with pytest.raises(Exception):  # noqa: B017, PT011 — whichever way an unreadable answer is said
        _publisher().ask_by_hash(HASH)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_an_error_proves_nothing(http: responses.RequestsMock, status: int) -> None:
    """A refused key or a busy site is no answer to « is it there »."""
    http.get(_exists_url(), status=status, json={"error": "nope"})

    with pytest.raises(ApiError):
        _publisher().ask_by_hash(HASH)


def test_a_question_without_a_key_asks_nothing(http: responses.RequestsMock) -> None:
    """Nothing to ask with."""
    with pytest.raises(NotSent):
        _publisher({}).ask_by_hash(HASH)
    assert len(http.calls) == 0


@pytest.mark.parametrize("bad", ["", "abc", HASH[:-1], HASH + "0", "z" * 40, f"{HASH}&x=1", "../" + HASH[3:]])
def test_only_a_hash_is_asked(http: responses.RequestsMock, bad: str) -> None:
    """A value that is not 40 hexadecimal digits is never put in a URL."""
    with pytest.raises(ValueError, match="info-hash"):
        _publisher().ask_by_hash(bad)
    assert len(http.calls) == 0


# -- The site's own torrent -------------------------------------------------------


def test_the_site_s_torrent_is_downloaded_with_the_key_in_a_header(http: responses.RequestsMock) -> None:
    """``GET /torrents/<id>/download``, Bearer, the bytes as they come."""
    http.get(f"{BASE}/torrents/u-1/download", body=TORRENT, content_type="application/x-bittorrent")

    assert _publisher().fetch(Published(site_id="u-1", info_hash=HASH)) == TORRENT

    request = http.calls[0].request
    assert request.headers["Authorization"] == f"Bearer {UPLOAD_KEY}"
    assert UPLOAD_KEY not in request.url


@pytest.mark.parametrize("site_id", [None, "", "../../x", "a/b", "a?b=c", "a b"])
def test_a_download_needs_an_id_that_is_one_path_segment(http: responses.RequestsMock, site_id: str | None) -> None:
    """No id, or one that could reach another path: nothing is requested."""
    with pytest.raises(ValueError, match="site"):
        _publisher().fetch(Published(site_id=site_id))
    assert len(http.calls) == 0


def test_a_download_the_site_refuses_raises(http: responses.RequestsMock) -> None:
    """The upload key may lack the scope: the engine reads any raise as « not taken »."""
    http.get(f"{BASE}/torrents/u-1/download", status=403, json={"error": "forbidden"})

    with pytest.raises(ApiError):
        _publisher().fetch(Published(site_id="u-1"))


# -- Where it is built ----------------------------------------------------------


def test_the_supervisor_builds_it_beside_c411s() -> None:
    """The sheet the person reads and the worker's are made by the same table."""
    from personalscraper.app.supervisor.cross_seed_execution import publishers_of  # noqa: PLC0415 — heavy import

    built = publishers_of(EventBus())

    assert set(built) == {"c411", "v3x", "digitalcore", "draupnirr"}
    assert isinstance(built["v3x"], V3xPublisher)
