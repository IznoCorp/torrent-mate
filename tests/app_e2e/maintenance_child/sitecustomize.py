"""Read by every child of a maintenance play (the worker, its command) before its code.

It puts the tests' network guard on, as ``tests/_stay_home`` does for any child; takes the play's disk for a mounted
volume, which a temporary folder is not; and answers TMDB from a table, which holds one invented film.
"""

import json
import os
from urllib.parse import urlsplit

import requests
import stay_home_guard

if stay_home_guard.LEDGER in os.environ:
    stay_home_guard.install()

_DISK = os.environ.get("TM_E2E_MOUNTED")
_ismount = os.path.ismount


def _mounted(path):  # noqa: ANN001, ANN202 — os.path.ismount's own signature
    """Call the play's disk mounted."""
    return os.fspath(path) == _DISK or _ismount(path)


if _DISK:
    os.path.ismount = _mounted

#: The one film TMDB knows, by the id every seed gives it.
_FILM = {
    "id": 501,
    "title": "Amber Tide",
    "original_title": "Amber Tide",
    "original_language": "en",
    "release_date": "2011-03-04",
    "overview": "Invented.",
    "runtime": 90,
    "genres": [{"id": 18, "name": "Drama"}],
    "production_countries": [{"iso_3166_1": "US", "name": "United States of America"}],
    "origin_country": ["US"],
    "vote_average": 7.0,
    "vote_count": 10,
    "imdb_id": "tt0000501",
    "external_ids": {"imdb_id": "tt0000501"},
    "credits": {"cast": [], "crew": []},
    "images": {"posters": [], "backdrops": [], "logos": []},
    "videos": {"results": []},
    "keywords": {"keywords": []},
    "alternative_titles": {"titles": []},
    "translations": {"translations": []},
}

_send = requests.Session.request


def _answer(url, status, text, content_type="application/json"):  # noqa: ANN001, ANN202
    """An HTTP answer with a JSON body."""
    response = requests.Response()
    response.status_code = status
    response._content = text.encode()
    response.headers["Content-Type"] = content_type
    response.url = url
    return response


def _answered(session, method, url, *args, **kwargs):  # noqa: ANN001, ANN202 — requests' own signature
    """Answer a request to a provider or the client from the table."""
    parts = urlsplit(url)
    # The torrent client: a qBittorrent that holds nothing.
    if parts.path.startswith("/api/v2/"):
        session.cookies.set("SID", "invented")
        plain = {"/api/v2/auth/login": "Ok.", "/api/v2/app/version": "v5.0.0", "/api/v2/app/webapiVersion": "2.11.2"}
        if parts.path in plain:
            return _answer(url, 200, plain[parts.path], "text/plain")
        return _answer(url, 200, "[]")
    if parts.hostname == "api4.thetvdb.com":
        # TVDB knows nothing here: it opens its session, and answers nothing else.
        login = parts.path.endswith("/login")
        response = requests.Response()
        response.status_code = 200 if login else 404
        response._content = json.dumps({"status": "success", "data": {"token": "invented"}} if login else {}).encode()
        response.headers["Content-Type"] = "application/json"
        response.url = url
        return response
    if parts.hostname != "api.themoviedb.org":
        return _send(session, method, url, *args, **kwargs)
    path = parts.path.removeprefix("/3")
    if path == "/search/movie":
        body = {"page": 1, "total_pages": 1, "total_results": 1, "results": [_FILM]}
    elif path.startswith("/movie/501"):
        body = _FILM
    else:
        body = None
    response = requests.Response()
    response.status_code = 200 if body is not None else 404
    response._content = json.dumps(body if body is not None else {"status_code": 34}).encode()
    response.headers["Content-Type"] = "application/json"
    response.url = url
    return response


if _DISK:
    requests.Session.request = _answered
