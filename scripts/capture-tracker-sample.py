#!/usr/bin/env python3
"""Capture one tracker's answers as redacted fixtures — run by the operator, never by a session.

A tracker client's unit tests read recorded answers from ``docs/reference/_samples/<tracker>/``;
recording them is a live call with the operator's key, so he runs this script himself
(``docs/features/backend-bricks/trackers-t1/DESIGN.md`` § 5, T-3 = B) and a session
only ever reads the redacted files. No key enters an agent's context.

Per tracker it calls, with raw ``requests`` and the key from ``.env``:

- the capabilities document, where the tracker has one (Torznab ``t=caps``);
- one movie search and one TV search (the queries are arguments);
- one call with a deliberately INVALID key, to record the auth failure's shape;
- where the tracker publishes one, the account's statistics (``GET /api/me``; C411's
  ``GET /api/user/profile``), written to ``account-stats.json`` through an ALLOW-LIST of figures (see below).

**The account's own identifiers never reach a file.** The endpoint answers with the operator's
username, id, e-mail, invites and badges next to the figures a client needs. Only the key paths
listed per tracker (``AccountStatsSpec.kept``) are written, each by its kind — a figure (number,
boolean, null, numeric text) or a text; every other leaf becomes ``DROPPED``, the structure staying
visible. A deny-list misses what nobody thought of; an allow-list cannot (as ``plex-signin-probe.py``).
A key holding a dropped text is renamed ``DROPPED_KEY<n>``; a kept text holding one, as written or encoded,
refuses the whole set, as a surviving key does.
A tracker with no listed endpoint (digitalcore; tr4ker until the operator's O-1) has no
``account_stats`` spec: it is asked nothing. The figures an ``account-stats.json`` keeps are the
account's own: whether the file is committed is the operator's choice.

**Every key and passkey is redacted** before anything is written: each secret of
every tracker the code declares (``secret_envs``) is replaced wherever it appears,
raw or percent-encoded (bodies, recorded request paths). A link may also carry a
per-user secret this script was never told about, so, whatever its value: every
URL parameter whose name says « key », « pass », « token » (``apikey``,
``x-api-key``, ``torrent_pass``), its separators literal or percent-encoded
(``%3F``, ``%26``, ``%3D``); the whole announce of a magnet (``tr=``); and every
opaque path segment (16+ alphanumerics) of an announce or download URL
(``/dl/55/<passkey>/file.torrent``). A final scan, over the text and its decoded
forms, refuses the WHOLE set when a known secret survives: nothing is written,
and the refusal names no secret.

Usage (his hand only):
    python scripts/capture-tracker-sample.py <tracker> [--movie "Inception"] [--tv "The Office"]
        [--no-account-stats]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus, unquote, unquote_plus

import requests

SAMPLES_ROOT = Path(__file__).resolve().parents[1] / "docs" / "reference" / "_samples"
_TIMEOUT: tuple[float, float] = (5.0, 30.0)
#: Sent instead of the real key, once, to record the auth failure.
INVALID_KEY = "invalid-key-for-the-auth-capture"
REDACTED = "REDACTED"
#: Written instead of every leaf of an account answer that no allow-list entry keeps.
DROPPED = "DROPPED"
#: An allow-listed key path's kind: a number, a boolean, null or numeric text.
FIGURE = "figure"
#: An allow-listed key path's kind: a text (a user class, a date).
TEXT = "text"
#: A figure written as text (``"2.50"``).
_NUMERIC_TEXT = re.compile(r"-?\d+(?:\.\d+)?")
#: A dropped text shorter than this is too common to refuse a file over when it resurfaces.
_MIN_DROPPED_SCAN = 4
#: A query-parameter separator, literal, HTML-escaped or percent-encoded (``?``, ``&``, ``&amp;``, ``%3F``, ``%26``).
_SEP = r"(?:[?&;]|&amp;|%3F|%26)"
#: A URL query parameter whose NAME marks a secret (``apikey``, ``x-api-key``, ``torrent_pass``…), its ``=``
#: literal or encoded (``%3D``): its value goes, whatever it is.
_SECRET_PARAM = re.compile(
    rf"(?P<name>{_SEP}[A-Za-z_-]*(?:key|pass|token|auth|rss)[A-Za-z_-]*(?:=|%3D))(?P<value>(?:(?!%26)[^&\"'<>\s])+)",
    re.IGNORECASE,
)
#: A magnet's announce (``tr=``): its WHOLE value goes — it is a tracker URL, and its passkey hides in any shape.
_ANNOUNCE_PARAM = re.compile(rf"(?P<name>{_SEP}tr(?:=|%3D))(?P<value>[^&\"'<>\s]+)", re.IGNORECASE)
#: A URL, plain or percent-encoded (``https%3A%2F%2F…``).
_URL = re.compile(r"(?:https?|udp)(?::|%3A)(?://|%2F%2F)[^\s\"'<>]+", re.IGNORECASE)
#: What makes a URL an announce or a download link: where a tracker puts a passkey as a path segment.
_ANNOUNCE_OR_DOWNLOAD = re.compile(r"announce|/dl/|%2Fdl%2F|download|\.torrent|/rss", re.IGNORECASE)
#: What splits a URL into segments, literal or percent-encoded: ``/``, ``?``, ``&``, ``=``, ``:``.
_URL_SPLIT = re.compile(r"(%2F|%3F|%26|%3D|%3A|&amp;|[/?&=:;#])", re.IGNORECASE)
#: An opaque segment: 16+ alphanumerics, never a word, an id or a release name (those carry dots or dashes).
_OPAQUE_SEGMENT = re.compile(r"[A-Za-z0-9]{16,}")


def secret_envs() -> set[str]:
    """Names every tracker credential the code declares, and those of the trackers this script captures.

    Every tracker's, not only the captured one's: an answer may echo any key the operator holds
    (a cross-posted release, a shared announce), and redacting a value that never appears costs nothing.

    Returns:
        The environment variable names whose values are secrets.
    """
    from personalscraper.api._activation import PROVIDER_CREDS, PROVIDER_OPTIONAL_SECRETS
    from personalscraper.api.tracker._factory import _TRACKER_CLASSES

    declared = {name for tracker in _TRACKER_CLASSES for name in PROVIDER_CREDS.get(tracker, [])}
    declared |= {name for names in PROVIDER_OPTIONAL_SECRETS.values() for name in names}
    return declared | {name for t in TRACKERS.values() for name in (t.key_env, *t.extra_secret_envs)}


@dataclass(frozen=True)
class Call:
    """One request of a capture.

    Attributes:
        name: The fixture's file stem.
        path: The path on the tracker's base URL.
        params: Query parameters (the key is added by the auth, never here).
    """

    name: str
    path: str
    params: Mapping[str, Any]


KeyPath = tuple[str, ...]


@dataclass(frozen=True)
class AccountStatsSpec:
    """How one tracker publishes the account's statistics, and what of it may be written.

    Attributes:
        path: The path on the tracker's base URL (``/api/me``).
        auth_header: The header carrying the key (never a query parameter: no key in any URL).
        auth_prefix: What precedes the key in that header (``"Bearer "``, or empty).
        kept: The ALLOW-LIST: key path (list indices do not count) → ``FIGURE`` or ``TEXT``.
    """

    path: str
    auth_header: str
    auth_prefix: str
    kept: Mapping[KeyPath, str]


@dataclass(frozen=True)
class TrackerSpec:
    """How one tracker is asked.

    Attributes:
        base_url: The tracker's API origin.
        key_env: The ``.env`` variable holding the API key.
        auth: ``query`` (the key as a query parameter) or ``header``.
        auth_name: The query parameter or header name.
        extension: The fixtures' file extension (``xml`` / ``json``).
        calls: Builds the capture's calls from the movie and TV queries.
        extra_secret_envs: Other ``.env`` secrets of the tracker, redacted too (a passkey).
        account_stats: The account-statistics endpoint T-1 gave, or None (the seam: tr4ker gets
            one once the operator's O-1 answers; digitalcore has none).
    """

    base_url: str
    key_env: str
    auth: str
    auth_name: str
    extension: str
    calls: Callable[[str, str], list[Call]]
    extra_secret_envs: tuple[str, ...] = ()
    account_stats: AccountStatsSpec | None = None


def _torznab_calls(movie: str, tv: str) -> list[Call]:
    """Torznab: caps, a movie search, a TV search.

    Args:
        movie: The movie query.
        tv: The TV query.

    Returns:
        The calls.
    """
    return [
        Call("caps", "/torznab/api", {"t": "caps"}),
        Call("search-movie", "/torznab/api", {"t": "movie", "q": movie}),
        Call("search-tv", "/torznab/api", {"t": "tvsearch", "q": tv}),
    ]


def _c411_calls(movie: str, tv: str) -> list[Call]:
    """C411's Torznab, on ``/api``: caps, a movie search, a TV search.

    Args:
        movie: The movie query.
        tv: The TV query.

    Returns:
        The calls.
    """
    return [
        Call("caps", "/api", {"t": "caps"}),
        Call("search-movie", "/api", {"t": "movie", "q": movie}),
        Call("search-tv", "/api", {"t": "tvsearch", "q": tv}),
    ]


def _v3x_calls(movie: str, tv: str) -> list[Call]:
    """v3x.club's JSON indexer API: a movie and a TV search (no caps document is public).

    Args:
        movie: The movie query.
        tv: The TV query.

    Returns:
        The calls.
    """
    return [
        Call("search-movie", "/indexer/search", {"q": movie, "cat": "2000", "limit": 100}),
        Call("search-tv", "/indexer/search", {"q": tv, "cat": "5000", "limit": 100}),
    ]


def _digitalcore_calls(movie: str, tv: str) -> list[Call]:
    """digitalcore.club's API v1: a movie and a TV search.

    Args:
        movie: The movie query.
        tv: The TV query.

    Returns:
        The calls.
    """
    common = {
        "limit": 100,
        "index": 0,
        "page": "search",
        "section": "all",
        "sort": "d",
        "order": "desc",
        "dead": "false",
    }
    return [
        Call(
            "search-movie",
            "/api/v1/torrents",
            {**common, "searchText": movie, "categories[]": [1, 2, 3, 4, 5, 6, 7, 38]},
        ),
        Call(
            "search-tv",
            "/api/v1/torrents",
            {**common, "searchText": tv, "categories[]": [8, 9, 10, 11, 12, 13, 14, 15]},
        ),
    ]


#: What a client reads of draupnirr's ``/api/me`` (``docs/reference/draupnirr-api.md``). ``name``, ``invites``, ``badges[]``
#: and every id or e-mail are left out on purpose: they identify the account, no figure needs them.
_DRAUPNIRR_KEPT: Mapping[KeyPath, str] = {
    ("class",): TEXT,
    ("credits",): FIGURE,
    ("freeleech_until",): TEXT,
    ("uploaded",): FIGURE,
    ("downloaded",): FIGURE,
    ("bonus_upload",): FIGURE,
    ("ratio",): FIGURE,
    ("seedtime_seconds",): FIGURE,
    ("uploads_count",): FIGURE,
    ("hnr_count",): FIGURE,
}
#: What a client reads of v3x's ``/api/me`` (``docs/reference/v3x-api.md``); ``username`` and ``invitesLeft`` stay out.
_V3X_KEPT: Mapping[KeyPath, str] = {
    ("uploaded",): FIGURE,
    ("downloaded",): FIGURE,
    ("ratio",): FIGURE,
    ("buffer",): FIGURE,
    ("bonusPoints",): FIGURE,
    ("freeleechTokens",): FIGURE,
    ("seeding",): FIGURE,
    ("leeching",): FIGURE,
    ("hitAndRun",): FIGURE,
}
#: What of C411's ``/api/user/profile`` (``docs/reference/c411-api.md``) may be written: the volumes a client
#: reads and the download state beside them. Identity, level, class, team and Zen stay out.
_C411_KEPT: Mapping[KeyPath, str] = {
    **{
        ("transfer", direction, figure): FIGURE
        for direction in ("uploaded", "downloaded")
        for figure in ("actual", "credit", "total")
    },
    ("download", "allowed"): FIGURE,
    ("download", "blockedReason"): TEXT,
    ("freeleech", "active"): FIGURE,
    ("freeleech", "sources"): TEXT,
    ("silverLeech",): FIGURE,
}

TRACKERS: Mapping[str, TrackerSpec] = {
    "c411": TrackerSpec(
        "https://c411.org",
        "C411_API_KEY",
        "query",
        "apikey",
        "xml",
        _c411_calls,
        extra_secret_envs=("C411_PASSKEY",),
        account_stats=AccountStatsSpec("/api/user/profile", "Authorization", "Bearer ", _C411_KEPT),
    ),
    "draupnirr": TrackerSpec(
        "https://draupnirr.xyz",
        "DRAUPNIRR_API_KEY",
        "query",
        "apikey",
        "xml",
        _torznab_calls,
        account_stats=AccountStatsSpec("/api/me", "X-Api-Key", "", _DRAUPNIRR_KEPT),
    ),
    "v3x": TrackerSpec(
        "https://api.v3x.club",
        "V3X_API_KEY",
        "query",
        "apikey",
        "json",
        _v3x_calls,
        account_stats=AccountStatsSpec("/api/me", "Authorization", "Bearer ", _V3X_KEPT),
    ),
    "digitalcore": TrackerSpec(
        "https://digitalcore.club",
        "DIGITALCORE_API_KEY",
        "header",
        "X-API-KEY",
        "json",
        _digitalcore_calls,
        extra_secret_envs=("DIGITALCORE_PASSKEY",),
    ),
}


class CaptureError(Exception):
    """The capture cannot go on; its text never carries a key."""


class RedactionLeak(CaptureError):
    """A known secret survived redaction — nothing is written."""


def _forms(secret: str) -> set[str]:
    """Returns a secret as it may be written: raw, percent-encoded, form-encoded.

    Args:
        secret: The secret.

    Returns:
        Its distinct written forms.
    """
    return {secret, quote(secret, safe=""), quote_plus(secret, safe="")}


def _strip_opaque_segments(match: re.Match[str]) -> str:
    """Replaces the opaque path segments of an announce or download URL.

    Args:
        match: A URL.

    Returns:
        The URL, each opaque segment ``REDACTED`` when it is an announce or a download link — its
        query values too: an opaque value there is as likely a secret.
    """
    url = match.group(0)
    if not _ANNOUNCE_OR_DOWNLOAD.search(url):
        return url
    parts = _URL_SPLIT.split(url)
    return "".join(REDACTED if _OPAQUE_SEGMENT.fullmatch(part) else part for part in parts)


def redact(text: str, secrets: list[str]) -> str:
    """Removes every known secret, and every value a tracker URL hides a secret in.

    Args:
        text: A body or a recorded request path.
        secrets: The secrets read from the environment.

    Returns:
        The text without each known secret (raw or percent-encoded), each secret-named parameter's
        value (separators literal or encoded, names hyphenated or not), each magnet announce, and
        each opaque path segment of an announce or download URL.
    """
    forms = {form for s in secrets if s for form in _forms(s)}
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, REDACTED)
    text = _ANNOUNCE_PARAM.sub(lambda m: m.group("name") + REDACTED, text)
    text = _SECRET_PARAM.sub(lambda m: m.group("name") + REDACTED, text)
    return _URL.sub(_strip_opaque_segments, text)


def check(text: str, secrets: list[str], where: str = "a file") -> None:
    """Refuses a text in which a known secret remains, as written or once decoded.

    Args:
        text: A file's full text as it would be written.
        secrets: The secrets read from the environment.
        where: The file's name, for the message — so a refusal says which answer to look at.

    Raises:
        RedactionLeak: A secret survived (the secret itself is not in the message).
    """
    views = {text, unquote(text), unquote_plus(text), html.unescape(text), unquote(unquote(text))}
    if any(secret and secret in view for secret in secrets for view in views):
        raise RedactionLeak(f"a key survived redaction in {where}; nothing written")


def _views(text: str) -> set[str]:
    """Returns a text as written and once decoded, the forms ``check`` scans.

    Args:
        text: A key or a kept leaf.

    Returns:
        The raw, percent-decoded, form-decoded, HTML-unescaped and twice percent-decoded forms.
    """
    return {text, unquote(text), unquote_plus(text), html.unescape(text), unquote(unquote(text))}


def _dropped_resurfacing(node: Any, dropped: set[str], path: KeyPath = ()) -> str | None:
    """Finds where a dropped text reappears in a kept text leaf (keys went through ``_hide_keys``).

    A key or a text is scanned as written and once decoded, as ``check`` scans a secret. A number is never scanned: a dropped id's digits inside a kept figure (``10234`` in ``1023411``)
    are a coincidence, not an identifier — the substring scan of the whole text refused such files.

    Args:
        node: The reduced answer.
        dropped: The texts the allow-list walk dropped.
        path: The node's key path.

    Returns:
        The key path where one reappears, or None.
    """
    if isinstance(node, dict):
        for k, v in node.items():
            found = _dropped_resurfacing(v, dropped, (*path, str(k)))
            if found:
                return found
    elif isinstance(node, list):
        return next((f for f in (_dropped_resurfacing(v, dropped, path) for v in node) if f), None)
    elif isinstance(node, str) and node != DROPPED and not _NUMERIC_TEXT.fullmatch(node):
        if any(d in view for d in dropped for view in _views(node)):
            return "/" + "/".join(path)
    return None


def _hide_keys(node: Any, dropped: set[str], listed: set[KeyPath], path: KeyPath = ()) -> Any:
    """Renames each key holding a dropped text, as written or decoded, unless an allow-listed path runs through it.

    A key is not refused but hidden: a field name often holds a dropped word by chance (a role ``"user"`` in
    ``username``), and refusing the set over it made the capture impossible; an identifier used in a key
    (``plantedUserStats``, an invite code keying a map) is not written either way.

    Args:
        node: The reduced answer.
        dropped: The texts the allow-list walk dropped.
        listed: Every allow-listed key path and each of its prefixes — names this script wrote itself.
        path: The node's key path.

    Returns:
        The node, each such key ``DROPPED_KEY<n>``.
    """
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            child = (*path, str(k))
            name = str(k)
            if child not in listed and any(d in view for d in dropped for view in _views(name)):
                name = f"DROPPED_KEY{len(out)}"
            out[name] = _hide_keys(v, dropped, listed, child)
        return out
    if isinstance(node, list):
        return [_hide_keys(v, dropped, listed, path) for v in node]
    return node


def _request(session: requests.Session, spec: TrackerSpec, call: Call, key: str) -> requests.Response:
    """One GET with the key placed as the tracker expects it.

    Args:
        session: The HTTP session.
        spec: The tracker.
        call: What to ask.
        key: The key sent (the real one, or ``INVALID_KEY``).

    Returns:
        The response.

    Raises:
        CaptureError: No answer (the key-bearing exception is not chained).
    """
    params = dict(call.params)
    headers = {"Accept": "application/json" if spec.extension == "json" else "application/xml"}
    if spec.auth == "query":
        params[spec.auth_name] = key
    else:
        headers[spec.auth_name] = key
    return _send(session, spec.base_url + call.path, call.path, params, headers)


def _send(
    session: requests.Session, url: str, path: str, params: Mapping[str, Any], headers: Mapping[str, str]
) -> requests.Response:
    """One GET, redirects refused, whose failure names the exception type only.

    Args:
        session: The HTTP session.
        url: The absolute URL.
        path: The path, for the error message.
        params: Query parameters.
        headers: Request headers (they may carry the key).

    Returns:
        The response.

    Raises:
        CaptureError: No answer (the key-bearing exception is not chained).
    """
    try:
        return session.get(url, params=params, headers=headers, timeout=_TIMEOUT, allow_redirects=False)
    except Exception as exc:  # noqa: BLE001 — a key-bearing frame must not escape
        raise CaptureError(f"GET {path} failed: {type(exc).__name__}") from None


def keep_listed_figures(node: Any, kept: Mapping[KeyPath, str], dropped: set[str], path: KeyPath = ()) -> Any:
    """Returns a JSON node reduced to its allow-listed leaves, every other leaf ``DROPPED``.

    Args:
        node: A parsed JSON value.
        kept: The allow-list: key path (list indices do not count) → ``FIGURE`` or ``TEXT``.
        dropped: Collects each text this walk dropped, for the final scan.
        path: The node's key path from the body's root.

    Returns:
        The node, its structure intact: a ``FIGURE`` leaf kept when it is a number, a boolean, null
        or numeric text, a ``TEXT`` leaf kept when it is a string, null kept anywhere (it holds
        nothing), everything else ``DROPPED``.
    """
    if isinstance(node, dict):
        return {k: keep_listed_figures(v, kept, dropped, (*path, str(k))) for k, v in node.items()}
    if isinstance(node, list):
        return [keep_listed_figures(v, kept, dropped, path) for v in node]
    if node is None:
        return None
    kind = kept.get(path)
    if kind == FIGURE and (
        isinstance(node, (bool, int, float)) or (isinstance(node, str) and _NUMERIC_TEXT.fullmatch(node))
    ):
        return node
    if kind == TEXT and isinstance(node, str):
        return node
    if isinstance(node, str) and len(node) >= _MIN_DROPPED_SCAN:
        dropped.add(node)
    return DROPPED


def _account_stats(
    session: requests.Session, spec: TrackerSpec, key: str, secrets: list[str]
) -> tuple[str, requests.Response]:
    """Asks the account's statistics and returns them reduced to the allow-list, as the file's text.

    Args:
        session: The HTTP session.
        spec: The tracker, with an ``account_stats`` endpoint.
        key: The real key, sent in a header.
        secrets: Every secret to redact and scan for.

    Returns:
        The file's text (redacted, scanned) and the response, for the index.

    Raises:
        CaptureError: A status outside 2xx, or a body that is not a JSON object (its text is not echoed).
        RedactionLeak: A secret, or a dropped identifier, survived.
    """
    endpoint = spec.account_stats
    assert endpoint is not None
    headers = {"Accept": "application/json", endpoint.auth_header: endpoint.auth_prefix + key}
    response = _send(session, spec.base_url + endpoint.path, endpoint.path, {}, headers)
    if not 200 <= response.status_code < 300:
        raise CaptureError(f"GET {endpoint.path} answered {response.status_code}; no account statistics recorded")
    try:
        answer = json.loads(response.text)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise CaptureError(f"GET {endpoint.path} did not answer a JSON object; no account statistics recorded")
    dropped: set[str] = set()
    reduced = keep_listed_figures(answer, endpoint.kept, dropped)
    listed = {kept[:n] for kept in endpoint.kept for n in range(1, len(kept) + 1)}
    reduced = _hide_keys(reduced, dropped, listed)
    text = redact(json.dumps(reduced, indent=2, ensure_ascii=False) + "\n", secrets)
    check(text, secrets, "account-stats.json")
    where = _dropped_resurfacing(reduced, dropped)
    if where:
        raise RedactionLeak(f"a dropped account value reappears at {where} in account-stats.json; nothing written")
    return text, response


def capture(
    tracker: str,
    *,
    session: requests.Session,
    env: Mapping[str, str],
    out_dir: Path,
    movie: str,
    tv: str,
    say: Callable[[str], None] = print,
    account_stats: bool = False,
) -> list[Path]:
    """Captures one tracker's answers and writes them redacted.

    Args:
        tracker: A key of ``TRACKERS``.
        session: The HTTP session (a fake one in tests).
        env: Where the key and the extra secrets are read.
        out_dir: The tracker's fixtures directory.
        movie: The movie query.
        tv: The TV query.
        say: Progress output (never a key).
        account_stats: Also record the account's statistics, where the tracker publishes them. Off by
            default: the library call stays the search capture; the command line turns it on.

    Returns:
        The written paths.

    Raises:
        CaptureError: Unknown tracker, missing key, or no answer.
        RedactionLeak: A secret survived; nothing is written.
    """
    spec = TRACKERS.get(tracker)
    if spec is None:
        raise CaptureError(f"unknown tracker {tracker!r}; known: {', '.join(sorted(TRACKERS))}")
    key = env.get(spec.key_env, "")
    if not key:
        raise CaptureError(f"{spec.key_env} is not set")
    secrets = [key, *(env.get(name, "") for name in sorted(secret_envs()))]

    calls = spec.calls(movie, tv)
    answers: list[tuple[str, Call, requests.Response]] = [(c.name, c, _request(session, spec, c, key)) for c in calls]
    auth_call = calls[-1]
    answers.append(("error-auth", auth_call, _request(session, spec, auth_call, INVALID_KEY)))

    rendered: list[tuple[Path, str]] = []
    index: dict[str, Any] = {}
    for name, call, response in answers:
        file_name = f"{name}.{spec.extension}"
        body = redact(response.text, secrets)
        check(body, secrets, file_name)
        rendered.append((out_dir / file_name, body))
        index[file_name] = {
            "request": redact(f"GET {call.path}?" + "&".join(f"{k}={v}" for k, v in call.params.items()), secrets),
            "auth": f"{spec.auth} {spec.auth_name}",
            "status": response.status_code,
            "content_type": response.headers.get("Content-Type", ""),
        }
    endpoint = spec.account_stats
    if account_stats and endpoint is not None:
        stats_text, stats_response = _account_stats(session, spec, key, secrets)
        rendered.append((out_dir / "account-stats.json", stats_text))
        index["account-stats.json"] = {
            "request": f"GET {endpoint.path}",
            "auth": f"header {endpoint.auth_header}"
            + (f" ({endpoint.auth_prefix.strip()})" if endpoint.auth_prefix else ""),
            "status": stats_response.status_code,
            "content_type": stats_response.headers.get("Content-Type", ""),
        }
    index_text = json.dumps(index, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    check(index_text, secrets, "index.json")
    rendered.append((out_dir / "index.json", index_text))

    out_dir.mkdir(parents=True, exist_ok=True)
    for path, text in rendered:
        path.write_text(text, encoding="utf-8")
    say(f"recorded {len(rendered)} redacted files in {out_dir}")
    return [path for path, _ in rendered]


def main(argv: list[str] | None = None) -> int:
    """Parses the arguments and captures one tracker.

    Args:
        argv: The arguments (``sys.argv[1:]`` when None).

    Returns:
        The exit code.
    """
    global _TIMEOUT  # noqa: PLW0603 — one capture per process; a slow tracker needs a longer read
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tracker", choices=sorted(TRACKERS))
    parser.add_argument("--movie", default="Inception", help="the movie search's query")
    parser.add_argument("--tv", default="The Office", help="the TV search's query")
    parser.add_argument("--no-account-stats", action="store_true", help="skip the account statistics call")
    parser.add_argument("--timeout", type=float, default=_TIMEOUT[1], help="seconds to wait for each answer")
    parser.add_argument("--out", type=Path, default=None, help="fixtures directory (default: _samples/<tracker>)")
    args = parser.parse_args(argv)
    from dotenv import load_dotenv

    load_dotenv()
    _TIMEOUT = (_TIMEOUT[0], args.timeout)
    try:
        with requests.Session() as session:
            capture(
                args.tracker,
                session=session,
                env=os.environ,
                out_dir=args.out or SAMPLES_ROOT / args.tracker,
                movie=args.movie,
                tv=args.tv,
                account_stats=not args.no_account_stats,
            )
    except CaptureError as exc:
        print(f"capture failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
