"""Unit tests for ``scripts/capture-tracker-sample.py`` — the redaction of a tracker's key.

The script writes a tracker's live answers into the repository. Those answers echo the
operator's API key (Torznab enclosure links carry it), and draupnirr's API key IS its
announce key. Every test plants a recognisable key and passkey in a fake tracker's
answers and proves neither reaches a written file — and that an unknown per-user
secret in a link is stripped by its parameter's name.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import requests

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "capture-tracker-sample.py"


def _load() -> Any:
    """Imports the script as a module, despite its hyphenated filename.

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("capture_tracker_sample", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


capture = _load()

KEY = "PLANTEDkey0123456789abcdef"
PASSKEY = "PLANTEDpass9876543210fedcba"
UNKNOWN_SECRET = "unknownrsssecret55555"
# The keys of the trackers already wired (c411, tr4ker): an answer may echo any key the operator holds.
C411_KEY = "PLANTEDc411key00000000aaaa"
C411_PASSKEY = "PLANTEDc411pass1111111bbbb"
TR4KER_KEY = "PLANTEDtr4kerkey222222cccc"
TR4KER_PASSKEY = "PLANTEDtr4kerpass33333dddd"
WIRED_SECRETS = (C411_KEY, C411_PASSKEY, TR4KER_KEY, TR4KER_PASSKEY)


class _Response:
    """A minimal ``requests.Response`` stand-in."""

    def __init__(self, status: int, text: str, content_type: str) -> None:
        """Builds the answer.

        Args:
            status: HTTP status.
            text: The body.
            content_type: The ``Content-Type`` header.
        """
        self.status_code = status
        self.text = text
        self.headers = {"Content-Type": content_type}


class _FakeTracker:
    """Echoes the key and the passkey back in its answers, as real trackers do."""

    def __init__(self) -> None:
        """Builds the fake."""
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> _Response:
        """Records the call and answers with secrets embedded.

        Args:
            url: The absolute URL.
            **kwargs: ``params``, ``headers``, ``timeout``, ``allow_redirects``.

        Returns:
            The fake answer.
        """
        self.calls.append({"url": url, **kwargs})
        sent = (kwargs.get("params") or {}).get("apikey") or (kwargs.get("headers") or {}).get("X-API-KEY")
        if sent != KEY:
            if url.endswith("/torznab/api"):
                return _Response(200, '<error code="100" description="Invalid API Key"/>', "application/xml")
            return _Response(401, json.dumps({"error": "unauthorized"}), "application/json")
        if url.endswith("/torznab/api"):
            body = (
                f'<rss><channel><item><title>Inception</title><enclosure url="https://draupnirr.xyz/dl/1?apikey={KEY}'
                f'&amp;rsskey={UNKNOWN_SECRET}"/><comments>announce {KEY}</comments></item></channel></rss>'
            )
            return _Response(200, body, "application/xml")
        rows = [
            {
                "title": "Inception",
                "id": 1,
                "download": f"https://api.v3x.club/dl/1?apikey={KEY}",
                "announce": f"https://tracker.example/announce?passkey={PASSKEY}",
                "note": f"raw {PASSKEY} and {KEY}",
                "crossposted": f"also on c411 ({C411_KEY}, {C411_PASSKEY}) and tr4ker ({TR4KER_KEY}, {TR4KER_PASSKEY})",
            }
        ]
        return _Response(200, json.dumps({"results": rows}), "application/json")


def _env() -> dict[str, str]:
    """The planted environment.

    Returns:
        Every tracker's key, and digitalcore's passkey.
    """
    return {
        "DRAUPNIRR_API_KEY": KEY,
        "V3X_API_KEY": KEY,
        "DIGITALCORE_API_KEY": KEY,
        "DIGITALCORE_PASSKEY": PASSKEY,
        "C411_API_KEY": C411_KEY,
        "C411_PASSKEY": C411_PASSKEY,
        "TR4KER_API_KEY": TR4KER_KEY,
        "TR4KER_PASSKEY": TR4KER_PASSKEY,
    }


def _capture(tracker: str, tmp_path: Path, fake: _FakeTracker | None = None) -> dict[str, str]:
    """Runs one capture and reads the files back.

    Args:
        tracker: The tracker.
        tmp_path: Output root.
        fake: The fake session.

    Returns:
        File name → text.
    """
    out = tmp_path / tracker
    capture.capture(
        tracker,
        session=fake or _FakeTracker(),
        env=_env(),
        out_dir=out,
        movie="Inception",
        tv="The Office",
        say=lambda _: None,
    )
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(out.iterdir())}


@pytest.mark.parametrize("tracker", ["draupnirr", "v3x", "digitalcore"])
def test_no_key_or_passkey_reaches_a_written_file(tracker: str, tmp_path: Path) -> None:
    """The planted key, passkey and an unannounced link secret are absent from every file."""
    files = _capture(tracker, tmp_path)
    assert files
    for name, text in files.items():
        for secret in (KEY, PASSKEY, UNKNOWN_SECRET, *WIRED_SECRETS):
            assert secret not in text, f"a planted secret leaked into {tracker}/{name}"


def test_every_declared_tracker_credential_is_a_secret() -> None:
    """The keys of every tracker the code wires (c411, tr4ker included) are redacted, not only the new three."""
    envs = capture.secret_envs()
    assert {"C411_API_KEY", "C411_PASSKEY", "TR4KER_API_KEY", "TR4KER_PASSKEY"} <= envs
    assert {"DRAUPNIRR_API_KEY", "V3X_API_KEY", "DIGITALCORE_API_KEY", "DIGITALCORE_PASSKEY"} <= envs


#: A passkey nobody declared, in each URL shape a tracker answer carries it.
OPAQUE = "Zq8unknownPasskey4242Xy"


@pytest.mark.parametrize(
    "text",
    [
        # A magnet's announce, percent-encoded: no literal ``?``, ``&`` or ``=`` around the passkey.
        f"magnet:?xt=urn:btih:abc&dn=Inception&tr=https%3A%2F%2Fx%2Fannounce.php%3Fpasskey%3D{OPAQUE}",
        f"magnet:?xt=urn:btih:abc&amp;tr=udp%3A%2F%2Fx%3A80%2F{OPAQUE}%2Fannounce&amp;dn=x",
        # The passkey as a path segment of a download or announce URL.
        f'<enclosure url="https://x.example/dl/55/{OPAQUE}/file.torrent"/>',
        f"https://x.example/announce/{OPAQUE}",
        f"https://x.example/{OPAQUE}/announce",
        f"https%3A%2F%2Fx.example%2Fdl%2F55%2F{OPAQUE}%2Ffile.torrent",
        # A hyphenated parameter name.
        f"https://x.example/api?x-api-key={OPAQUE}&q=1",
        f"https://x.example/rss?id=1&amp;torrent-pass={OPAQUE}",
        # Percent-encoded separators outside a magnet.
        f"https://x.example/out?u=https%3A%2F%2Fy%2Fdl%3Fid%3D1%26passkey%3D{OPAQUE}",
    ],
)
def test_an_undeclared_passkey_goes_in_every_url_shape(text: str) -> None:
    """Encoded separators, a path segment, a hyphenated name: the passkey goes, though nobody declared it."""
    assert OPAQUE not in capture.redact(text, [])


def test_a_known_secret_goes_in_its_percent_encoded_form() -> None:
    """A declared key with reserved characters is redacted as written in a URL, and the scan sees it."""
    secret = "k3y/with+reserved=chars"
    encoded = "k3y%2Fwith%2Breserved%3Dchars"
    text = f"https://x.example/dl?id=1&ref={encoded}"
    assert encoded not in capture.redact(text, [secret])
    with pytest.raises(capture.RedactionLeak):
        capture.check(text, [secret])


def test_a_public_download_url_keeps_its_readable_segments() -> None:
    """Only opaque 16+ alphanumeric segments go: ids, words and the file name stay."""
    text = "https://x.example/dl/55/Inception.2010.1080p.torrent?id=1"
    assert capture.redact(text, []) == text


def test_draupnirr_records_caps_both_searches_and_the_auth_failure(tmp_path: Path) -> None:
    """Torznab: caps, movie, TV, and the HTTP-200 ``<error code="100"/>`` of a bad key."""
    files = _capture("draupnirr", tmp_path)
    assert set(files) == {"caps.xml", "search-movie.xml", "search-tv.xml", "error-auth.xml", "index.json"}
    assert 'code="100"' in files["error-auth.xml"]
    index = json.loads(files["index.json"])
    assert index["error-auth.xml"]["status"] == 200
    assert "apikey=REDACTED" in files["search-movie.xml"]
    assert "rsskey=REDACTED" in files["search-movie.xml"]


def test_json_trackers_record_both_searches_and_a_401(tmp_path: Path) -> None:
    """v3x: two searches and the bad key's 401, the index naming each request without its key."""
    files = _capture("v3x", tmp_path)
    assert set(files) == {"search-movie.json", "search-tv.json", "error-auth.json", "index.json"}
    index = json.loads(files["index.json"])
    assert index["error-auth.json"]["status"] == 401
    assert index["search-movie.json"]["request"].startswith("GET /indexer/search?")


def test_the_bad_key_call_never_sends_the_real_key(tmp_path: Path) -> None:
    """The auth failure is recorded with the invalid key; the real key goes out only on the real calls."""
    fake = _FakeTracker()
    _capture("draupnirr", tmp_path, fake)
    keys = [call["params"]["apikey"] for call in fake.calls]
    assert keys[-1] == capture.INVALID_KEY
    assert keys[:-1] == [KEY] * (len(keys) - 1)


def test_digitalcore_key_travels_in_the_header_only(tmp_path: Path) -> None:
    """Header auth: the key is never in a URL or the query."""
    fake = _FakeTracker()
    _capture("digitalcore", tmp_path, fake)
    for call in fake.calls:
        assert "X-API-KEY" in call["headers"]
        assert KEY not in call["url"] + json.dumps(call["params"])
        assert call["allow_redirects"] is False


def test_a_leak_writes_nothing_at_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When redaction is broken, the scan refuses the whole set, and its message names no secret."""
    monkeypatch.setattr(capture, "redact", lambda text, secrets: text)
    with pytest.raises(capture.RedactionLeak) as caught:
        _capture("v3x", tmp_path)
    assert not (tmp_path / "v3x").exists()
    assert KEY not in str(caught.value) and PASSKEY not in str(caught.value)


def test_a_failed_call_names_the_exception_type_only(tmp_path: Path) -> None:
    """A connection error whose text carries the key is re-raised without it, unchained."""

    class _Exploding(_FakeTracker):
        def get(self, url: str, **kwargs: Any) -> _Response:
            raise requests.ConnectionError(f"boom {kwargs['params'].get('apikey')}")

    with pytest.raises(capture.CaptureError) as caught:
        _capture("v3x", tmp_path, _Exploding())
    assert KEY not in str(caught.value) and "ConnectionError" in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_a_missing_key_stops_before_any_call(tmp_path: Path) -> None:
    """Without the key nothing is called and nothing is written."""
    fake = _FakeTracker()
    with pytest.raises(capture.CaptureError):
        capture.capture("v3x", session=fake, env={}, out_dir=tmp_path / "v3x", movie="m", tv="t", say=lambda _: None)
    assert fake.calls == [] and not (tmp_path / "v3x").exists()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://x/dl?apikey=abc&id=1", "https://x/dl?apikey=REDACTED&id=1"),
        ("https://x/a?passkey=zz", "https://x/a?passkey=REDACTED"),
        ('url="https://x/a?id=1&amp;torrent_pass=zz"', 'url="https://x/a?id=1&amp;torrent_pass=REDACTED"'),
        ("https://x/a?t=search&q=Inception", "https://x/a?t=search&q=Inception"),
    ],
)
def test_secret_named_parameters_lose_their_value(text: str, expected: str) -> None:
    """A parameter whose name says key / pass / token loses its value; the others are kept."""
    assert capture.redact(text, []) == expected


# --- The account statistics (``GET /api/me``): kept by an allow-list of figures -----------------------------------

USERNAME = "plantedUserName"
EMAIL = "planted.user@example.invalid"
ACCOUNT_ID = 4242424


class _FakeAccountTracker(_FakeTracker):
    """Adds the ``/api/me`` answer: the account's figures, and the identifiers a tracker publishes with them."""

    def __init__(self, status: int = 200, body: str | None = None) -> None:
        """Builds the fake.

        Args:
            status: The status of the ``/api/me`` answer.
            body: A fixed ``/api/me`` body (default: the tracker's planted account).
        """
        super().__init__()
        self.status = status
        self.body = body

    def get(self, url: str, **kwargs: Any) -> _Response:
        """Answers ``/api/me`` for the key sent as the tracker expects it; every other path as the base fake.

        Args:
            url: The absolute URL.
            **kwargs: ``params``, ``headers``, ``timeout``, ``allow_redirects``.

        Returns:
            The fake answer.
        """
        if not url.endswith("/api/me"):
            return super().get(url, **kwargs)
        self.calls.append({"url": url, **kwargs})
        headers = kwargs.get("headers") or {}
        if headers.get("Authorization") != f"Bearer {KEY}" and headers.get("X-Api-Key") != KEY:
            return _Response(401, json.dumps({"error": "unauthorized"}), "application/json")
        if self.body is not None:
            return _Response(self.status, self.body, "application/json")
        if "api.v3x.club" in url:
            account: dict[str, Any] = {
                "id": ACCOUNT_ID,
                "username": USERNAME,
                "email": EMAIL,
                "uploaded": 123456789012,
                "downloaded": 23456789012,
                "ratio": 5.26,
                "buffer": 100000000000,
                "bonusPoints": 1500,
                "freeleechTokens": 3,
                "invitesLeft": 2,
                "seeding": 40,
                "leeching": 1,
                "hitAndRun": 0,
                "apiKey": KEY,
                "note": f"your key is {KEY}",
                "aNewFieldTomorrow": "whatever",
            }
        else:
            account = {
                "id": ACCOUNT_ID,
                "name": USERNAME,
                "email": EMAIL,
                "class": "Member",
                "credits": 77,
                "invites": 5,
                "freeleech_until": None,
                "uploaded": 123456789012,
                "downloaded": 23456789012,
                "bonus_upload": 5000000000,
                "ratio": None,
                "seedtime_seconds": 987654,
                "uploads_count": 12,
                "hnr_count": 0,
                "badges": [{"slug": "early-adopter", "owner": USERNAME}],
                "passkey": KEY,
            }
        return _Response(200, json.dumps(account), "application/json")


def _capture_account(tracker: str, tmp_path: Path, fake: _FakeTracker | None = None) -> dict[str, str]:
    """Runs one capture with the account call on and reads the files back.

    Args:
        tracker: The tracker.
        tmp_path: Output root.
        fake: The fake session.

    Returns:
        File name → text.
    """
    out = tmp_path / tracker
    capture.capture(
        tracker,
        session=fake or _FakeAccountTracker(),
        env=_env(),
        out_dir=out,
        movie="Inception",
        tv="The Office",
        say=lambda _: None,
        account_stats=True,
    )
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(out.iterdir())}


def test_v3x_account_stats_keeps_only_the_allow_listed_figures(tmp_path: Path) -> None:
    """The username, e-mail, id, invites, the key and an unknown field are dropped; the figures stay as published."""
    files = _capture_account("v3x", tmp_path)
    assert json.loads(files["account-stats.json"]) == {
        "id": "DROPPED",
        "username": "DROPPED",
        "email": "DROPPED",
        "uploaded": 123456789012,
        "downloaded": 23456789012,
        "ratio": 5.26,
        "buffer": 100000000000,
        "bonusPoints": 1500,
        "freeleechTokens": 3,
        "invitesLeft": "DROPPED",
        "seeding": 40,
        "leeching": 1,
        "hitAndRun": 0,
        "apiKey": "DROPPED",
        "note": "DROPPED",
        "aNewFieldTomorrow": "DROPPED",
    }


def test_draupnirr_account_stats_keeps_a_null_ratio_and_drops_the_identifiers(tmp_path: Path) -> None:
    """``ratio: null`` (infinite) survives; the name, e-mail, id, invites and the badges' content go."""
    files = _capture_account("draupnirr", tmp_path)
    assert json.loads(files["account-stats.json"]) == {
        "id": "DROPPED",
        "name": "DROPPED",
        "email": "DROPPED",
        "class": "Member",
        "credits": 77,
        "invites": "DROPPED",
        "freeleech_until": None,
        "uploaded": 123456789012,
        "downloaded": 23456789012,
        "bonus_upload": 5000000000,
        "ratio": None,
        "seedtime_seconds": 987654,
        "uploads_count": 12,
        "hnr_count": 0,
        "badges": [{"slug": "DROPPED", "owner": "DROPPED"}],
        "passkey": "DROPPED",
    }


@pytest.mark.parametrize("tracker", ["v3x", "draupnirr"])
def test_no_identifier_or_key_reaches_any_written_file(tracker: str, tmp_path: Path) -> None:
    """The planted username, e-mail, account id and key are in none of the files, the index included."""
    files = _capture_account(tracker, tmp_path)
    assert "account-stats.json" in files
    for name, text in files.items():
        for planted in (USERNAME, EMAIL, str(ACCOUNT_ID), KEY, PASSKEY, *WIRED_SECRETS):
            assert planted not in text, f"{planted[:4]}… leaked into {tracker}/{name}"


def test_a_key_in_an_allow_listed_text_field_is_redacted(tmp_path: Path) -> None:
    """Even a kept text field loses a known secret it carries."""
    body = json.dumps({"class": f"VIP {KEY}", "uploaded": 1, "downloaded": 2, "ratio": 0.5})
    files = _capture_account("draupnirr", tmp_path, _FakeAccountTracker(body=body))
    assert KEY not in files["account-stats.json"]
    assert json.loads(files["account-stats.json"])["class"] == "VIP REDACTED"


@pytest.mark.parametrize(
    ("kept", "node", "expected"),
    [
        # A figure path keeps numbers, booleans, null and numeric text — nothing else.
        ({("n",): "figure"}, {"n": 5}, {"n": 5}),
        ({("n",): "figure"}, {"n": 1.5}, {"n": 1.5}),
        ({("n",): "figure"}, {"n": "2.50"}, {"n": "2.50"}),
        ({("n",): "figure"}, {"n": None}, {"n": None}),
        ({("n",): "figure"}, {"n": "somebody"}, {"n": "DROPPED"}),
        ({("n",): "figure"}, {"n": ["a", 3]}, {"n": ["DROPPED", 3]}),
        # A text path keeps text, not a figure's nested object.
        ({("t",): "text"}, {"t": "Member"}, {"t": "Member"}),
        ({("t",): "text"}, {"t": {"x": "y"}}, {"t": {"x": "DROPPED"}}),
        # A leaf at a path nobody listed goes, whatever it holds; a list's indices do not count.
        ({}, {"a": 1, "b": "x", "c": True}, {"a": "DROPPED", "b": "DROPPED", "c": "DROPPED"}),
        ({("l", "n"): "figure"}, {"l": [{"n": 1, "m": 2}]}, {"l": [{"n": 1, "m": "DROPPED"}]}),
    ],
)
def test_the_allow_list_walk(kept: dict[tuple[str, ...], str], node: Any, expected: Any) -> None:
    """Only the listed paths survive, each by its kind; the structure stays visible."""
    assert capture.keep_listed_figures(node, kept, set()) == expected


def test_a_dropped_text_is_collected_for_the_final_scan() -> None:
    """The dropped strings are returned so the scan can refuse a file where one resurfaces."""
    dropped: set[str] = set()
    capture.keep_listed_figures({"username": "bobby42", "n": 1}, {("n",): "figure"}, dropped)
    assert dropped == {"bobby42"}


def test_an_account_identifier_that_survives_refuses_the_whole_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key surviving redaction refuses every file — the searches included — and names no secret."""
    monkeypatch.setattr(capture, "redact", lambda text, secrets: text)
    body = json.dumps({"class": KEY, "uploaded": 1, "downloaded": 2, "ratio": 0.5})
    with pytest.raises(capture.RedactionLeak) as caught:
        _capture_account("draupnirr", tmp_path, _FakeAccountTracker(body=body))
    assert not (tmp_path / "draupnirr").exists()
    assert KEY not in str(caught.value)


def test_v3x_asks_with_a_bearer_header_and_no_key_in_the_url(tmp_path: Path) -> None:
    """``Authorization: Bearer <key>``; the key is in no URL or query of the account call."""
    fake = _FakeAccountTracker()
    _capture_account("v3x", tmp_path, fake)
    (call,) = [c for c in fake.calls if c["url"].endswith("/api/me")]
    assert call["url"] == "https://api.v3x.club/api/me"
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert not call.get("params") and call["allow_redirects"] is False


def test_draupnirr_asks_with_the_x_api_key_header_and_no_key_in_the_url(tmp_path: Path) -> None:
    """``X-Api-Key: <key>``; the key is in no URL or query of the account call."""
    fake = _FakeAccountTracker()
    _capture_account("draupnirr", tmp_path, fake)
    (call,) = [c for c in fake.calls if c["url"].endswith("/api/me")]
    assert call["url"] == "https://draupnirr.xyz/api/me"
    assert call["headers"]["X-Api-Key"] == KEY
    assert not call.get("params") and call["allow_redirects"] is False


def test_the_index_names_the_account_call_without_its_key(tmp_path: Path) -> None:
    """``index.json`` records the account call's request, auth, status and content type."""
    files = _capture_account("v3x", tmp_path)
    entry = json.loads(files["index.json"])["account-stats.json"]
    assert entry == {
        "request": "GET /api/me",
        "auth": "header Authorization (Bearer)",
        "status": 200,
        "content_type": "application/json",
    }


def test_a_tracker_without_an_endpoint_makes_no_account_call(tmp_path: Path) -> None:
    """The seam: digitalcore (and any tracker O-1 has not answered) is asked for no statistics."""
    fake = _FakeAccountTracker()
    files = _capture_account("digitalcore", tmp_path, fake)
    assert "account-stats.json" not in files
    assert not [c for c in fake.calls if c["url"].endswith("/api/me")]


def test_the_account_call_is_off_unless_asked(tmp_path: Path) -> None:
    """The library call stays the search capture; the command line turns the account call on."""
    fake = _FakeAccountTracker()
    files = _capture("v3x", tmp_path, fake)
    assert "account-stats.json" not in files
    assert not [c for c in fake.calls if c["url"].endswith("/api/me")]


@pytest.mark.parametrize(
    ("status", "body"),
    [(401, '{"error": "no"}'), (500, "oops"), (200, "<html>not json</html>"), (200, "[1, 2]")],
)
def test_an_account_answer_that_is_not_a_json_object_writes_nothing(tmp_path: Path, status: int, body: str) -> None:
    """A refusal, a server error or an answer that is no JSON object stops the capture before any write."""
    with pytest.raises(capture.CaptureError) as caught:
        _capture_account("v3x", tmp_path, _FakeAccountTracker(status=status, body=body))
    assert "/api/me" in str(caught.value) and body not in str(caught.value)
    assert not (tmp_path / "v3x").exists()


def test_the_command_line_asks_for_the_account_statistics(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``main`` turns the account call on by default, and ``--no-account-stats`` turns it off."""
    seen: list[bool] = []
    monkeypatch.setattr(capture, "capture", lambda *a, **k: seen.append(k["account_stats"]) or [])
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    assert capture.main(["v3x", "--out", str(tmp_path)]) == 0
    assert capture.main(["v3x", "--out", str(tmp_path), "--no-account-stats"]) == 0
    assert seen == [True, False]


def test_a_dropped_username_that_resurfaces_in_a_kept_field_refuses_the_whole_set(tmp_path: Path) -> None:
    """The username is dropped from its own field, but echoed in the kept ``class``: the scan refuses everything."""
    body = json.dumps({"name": USERNAME, "class": f"VIP {USERNAME}", "uploaded": 1, "downloaded": 2, "ratio": 0.5})
    with pytest.raises(capture.RedactionLeak) as caught:
        _capture_account("draupnirr", tmp_path, _FakeAccountTracker(body=body))
    assert not (tmp_path / "draupnirr").exists()
    assert USERNAME not in str(caught.value)


def test_a_dropped_id_s_digits_inside_a_kept_figure_are_not_a_leak(tmp_path: Path) -> None:
    """Regression: a dropped id ``"10234"`` inside the kept ``uploaded`` 1023411 refused the whole set."""
    body = json.dumps({"id": "10234", "uploaded": 1023411, "downloaded": 2, "ratio": 0.5})
    files = _capture_account("draupnirr", tmp_path, _FakeAccountTracker(body=body))
    stats = json.loads(files["account-stats.json"])
    assert stats["uploaded"] == 1023411 and stats["id"] == "DROPPED"


def test_a_resurfacing_dropped_text_names_its_field_but_not_its_value(tmp_path: Path) -> None:
    """The refusal says where to look — the kept ``class`` — so the operator can tell a leak from a coincidence."""
    body = json.dumps({"name": USERNAME, "class": f"VIP {USERNAME}", "uploaded": 1, "downloaded": 2, "ratio": 0.5})
    with pytest.raises(capture.RedactionLeak) as caught:
        _capture_account("draupnirr", tmp_path, _FakeAccountTracker(body=body))
    assert "/class" in str(caught.value) and USERNAME not in str(caught.value)


def test_a_surviving_key_names_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A refusal names the answer it came from, never the key."""
    monkeypatch.setattr(capture, "redact", lambda text, secrets: text)
    with pytest.raises(capture.RedactionLeak) as caught:
        _capture("v3x", tmp_path)
    assert "search-movie.json" in str(caught.value) and KEY not in str(caught.value)


def test_the_command_line_sets_the_read_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``--timeout`` lengthens the wait for a slow tracker (draupnirr's Torznab search timed out at 30 s)."""
    seen: list[tuple[float, float]] = []
    monkeypatch.setattr(capture, "capture", lambda *a, **k: seen.append(capture._TIMEOUT) or [])
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(capture, "_TIMEOUT", capture._TIMEOUT)
    assert capture.main(["draupnirr", "--out", str(tmp_path), "--timeout", "120"]) == 0
    assert seen == [(5.0, 120.0)]


@pytest.mark.parametrize("echo", ["VIP plantedUser%20Name", "VIP plantedUser+Name", "VIP plantedUser&amp;Name"])
def test_a_dropped_text_that_resurfaces_encoded_still_refuses(tmp_path: Path, echo: str) -> None:
    """Percent-encoded, form-encoded or HTML-escaped, a dropped text in a kept field refuses the set, value unnamed."""
    dropped = "plantedUser&Name" if "&amp;" in echo else "plantedUser Name"
    body = json.dumps({"name": dropped, "class": echo, "uploaded": 1, "downloaded": 2, "ratio": 0.5})
    with pytest.raises(capture.RedactionLeak) as caught:
        _capture_account("draupnirr", tmp_path, _FakeAccountTracker(body=body))
    assert not (tmp_path / "draupnirr").exists()
    assert "/class" in str(caught.value) and "plantedUser" not in str(caught.value)


def test_a_dropped_word_inside_a_field_name_is_not_a_leak(tmp_path: Path) -> None:
    """Regression: a dropped role ``"user"`` inside the key ``username`` refused v3x's whole set."""
    body = json.dumps({"username": "member", "memberSince": "2024", "role": "user", "uploaded": 1, "ratio": 0.5})
    files = _capture_account("v3x", tmp_path, _FakeAccountTracker(body=body))
    assert json.loads(files["account-stats.json"])["uploaded"] == 1


def test_an_id_used_as_a_map_key_is_hidden(tmp_path: Path) -> None:
    """A key that is a dropped text (an invite code keying a map) is not written; its value's structure stays."""
    body = json.dumps({"code": "INVITE42xyz", "invites": {"INVITE42xyz": 1}, "uploaded": 1, "ratio": 0.5})
    files = _capture_account("v3x", tmp_path, _FakeAccountTracker(body=body))
    assert "INVITE42xyz" not in files["account-stats.json"]
    assert json.loads(files["account-stats.json"])["invites"] == {"DROPPED_KEY0": "DROPPED"}


def test_a_dropped_identifier_inside_a_key_is_hidden(tmp_path: Path) -> None:
    """A username inside a key (``plantedUserNameStats``) never reaches the file; the allow-listed keys stay."""
    body = json.dumps({"name": USERNAME, f"{USERNAME}Stats": 1, "uploaded": 1, "ratio": 0.5})
    files = _capture_account("v3x", tmp_path, _FakeAccountTracker(body=body))
    assert USERNAME not in files["account-stats.json"]
    stats = json.loads(files["account-stats.json"])
    assert stats["uploaded"] == 1 and stats["ratio"] == 0.5 and "DROPPED_KEY1" in stats


class _FakeC411(_FakeTracker):
    """C411's Torznab path and its profile, which echoes the account's identifiers next to the figures."""

    def get(self, url: str, **kwargs: Any) -> _Response:
        """Records the call; answers the profile for the Bearer key, else an empty Torznab document.

        Args:
            url: The absolute URL.
            **kwargs: ``params``, ``headers``, ``timeout``, ``allow_redirects``.

        Returns:
            The fake answer.
        """
        self.calls.append({"url": url, **kwargs})
        if not url.endswith("/api/user/profile"):
            return _Response(200, "<rss><channel></channel></rss>", "application/xml")
        if (kwargs.get("headers") or {}).get("Authorization") != f"Bearer {C411_KEY}":
            return _Response(401, json.dumps({"error": "unauthorized"}), "application/json")
        profile = {
            "id": ACCOUNT_ID,
            "username": USERNAME,
            "avatarUrl": f"/avatars/{ACCOUNT_ID}.webp",
            "memberSince": "2025-03-14T09:12:44.000Z",
            "level": {"level": 37, "xp": 18420},
            "team": {"name": "Planted Team", "tag": "PTM"},
            "zen": {"balance": 1840},
            "transfer": {
                "uploaded": {"actual": 3000, "credit": 500, "total": 3500},
                "downloaded": {"actual": 2000, "credit": 100, "total": 1900},
            },
            "download": {"allowed": False, "blockedReason": "insufficient_balance"},
            "freeleech": {"active": True, "sources": ["campaign"]},
            "silverLeech": False,
            "leechBonuses": [],
        }
        return _Response(200, json.dumps(profile), "application/json")


def test_c411_account_stats_keeps_the_volumes_and_the_download_state_only(tmp_path: Path) -> None:
    """The id, username, avatar, membership date, level, team and Zen are dropped; the figures stay."""
    files = _capture_account("c411", tmp_path, _FakeC411())

    assert json.loads(files["account-stats.json"]) == {
        "id": "DROPPED",
        "username": "DROPPED",
        "avatarUrl": "DROPPED",
        "memberSince": "DROPPED",
        "level": {"level": "DROPPED", "xp": "DROPPED"},
        "team": {"name": "DROPPED", "tag": "DROPPED"},
        "zen": {"balance": "DROPPED"},
        "transfer": {
            "uploaded": {"actual": 3000, "credit": 500, "total": 3500},
            "downloaded": {"actual": 2000, "credit": 100, "total": 1900},
        },
        "download": {"allowed": False, "blockedReason": "insufficient_balance"},
        "freeleech": {"active": True, "sources": ["campaign"]},
        "silverLeech": False,
        "leechBonuses": [],
    }
    for name, text in files.items():
        for planted in (USERNAME, str(ACCOUNT_ID), "Planted Team", *WIRED_SECRETS):
            assert planted not in text, f"{planted[:4]}… leaked into c411/{name}"


def test_c411_asks_the_profile_with_a_bearer_header_and_torznab_on_its_api_path(tmp_path: Path) -> None:
    """The profile gets ``Authorization: Bearer <key>`` and no query; the searches ask ``/api``."""
    fake = _FakeC411()
    files = _capture_account("c411", tmp_path, fake)

    (profile,) = [c for c in fake.calls if c["url"].endswith("/api/user/profile")]
    assert profile["url"] == "https://c411.org/api/user/profile"
    assert profile["headers"]["Authorization"] == f"Bearer {C411_KEY}"
    assert not profile.get("params") and profile["allow_redirects"] is False
    searches = [c for c in fake.calls if c["url"] == "https://c411.org/api"]
    assert [c["params"]["t"] for c in searches] == ["caps", "movie", "tvsearch", "tvsearch"]
    assert json.loads(files["index.json"])["account-stats.json"]["request"] == "GET /api/user/profile"
