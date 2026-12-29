"""The design host's post-deploy smoke check, run against a fake host and a fake CLI.

WHAT IT PAYS FOR. After each redeploy the smoke signs in as the owner through the dev-only
CLI, calls every ``get`` operation of the contract and names each failure. A tool the
orchestrator wakes on must not go quiet when a GET breaks, must not call a write, must always
sign out, and must never print the session token.

WHAT MAKES IT NON-VACUOUS. The host is a real HTTP server on an ephemeral port that records
every request it gets (method, path, cookie); the CLI is a real child process (a one-line
Python script); the contract is a small sample written per test. Everything is read on the wire
and on the script's own stdout, never on a mock.
"""

from __future__ import annotations

import http.server
import importlib.util
import json
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "design-host-smoke.py"
TOKEN = "fake-session-value"
COOKIE = "tm_v1_session"


def _load() -> ModuleType:
    """Import the script by path (its file name has dashes).

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("design_host_smoke", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _contract(tmp_path: Path, extra_gets: dict[str, dict[str, Any]] | None = None) -> Path:
    """Write a sample contract: three GETs, a POST that must never be called.

    Args:
        tmp_path: Where the file goes.
        extra_gets: More GET paths, by path, each an operation object.

    Returns:
        The contract's path.
    """
    paths: dict[str, Any] = {
        "/version": {"get": {"operationId": "readVersion"}},
        "/library/items": {"get": {"operationId": "readLibraryItems"}},
        "/media/{provider}/{providerId}": {
            "get": {
                "operationId": "readMediaSheet",
                "parameters": [
                    {"name": "provider", "in": "path", "required": True},
                    {"name": "providerId", "in": "path", "required": True},
                ],
            }
        },
        "/library/items/delete": {"post": {"operationId": "deleteLibraryItems"}},
        "/auth/logout": {"post": {"operationId": "signOut"}},
    }
    for path, operation in (extra_gets or {}).items():
        paths[path] = {"get": operation}
    target = tmp_path / "contract.json"
    target.write_text(json.dumps({"paths": paths}))
    return target


def _cli(tmp_path: Path, token: str = TOKEN, exit_code: int = 0, stderr: str = "") -> list[str]:
    """Build the fake CLI: a child process that prints a token alone.

    Args:
        tmp_path: Where the script goes.
        token: What it prints.
        exit_code: Its exit code.
        stderr: What it writes on its standard error.

    Returns:
        The argv the smoke runs.
    """
    script = tmp_path / "fake_cli.py"
    script.write_text(f"import sys\nsys.stderr.write({stderr!r})\nprint({token!r})\nsys.exit({exit_code})\n")
    return [sys.executable, str(script)]


class FakeHost:
    """A fake v1 host that records every request and answers by a per-path table."""

    def __init__(self, answers: dict[str, tuple[Any, ...]]) -> None:
        """Start from the answers.

        Args:
            answers: ``(status, body)`` or ``(status, body, headers)`` by ``METHOD path``; the body is
                JSON-encoded unless it is ``bytes`` (sent as is), the headers override the default
                ``Content-Type: application/json``; an unlisted GET is a 200 ``{}``.
        """
        self.answers = answers
        self.requests: list[tuple[str, str, str | None]] = []


@contextmanager
def _host(answers: dict[str, tuple[Any, ...]] | None = None) -> Iterator[tuple[FakeHost, str]]:
    """Serve a fake host on an ephemeral port (never a real one).

    Args:
        answers: See ``FakeHost``.

    Yields:
        The host (its recorded requests) and its base URL.
    """
    host = FakeHost(answers or {})
    items = {"items": [{"ids": {"tmdb": 603}}], "total": 1, "matching": 1, "loaded": 1}

    class Handler(http.server.BaseHTTPRequestHandler):
        """Answer from the host's table and record the request."""

        def _answer(self) -> None:
            """Record the request, then answer its ``METHOD path`` from the table."""
            path = self.path.split("?")[0]
            cookies = self.headers.get("Cookie") or ""
            sent = cookies.split(f"{COOKIE}=")[1] if f"{COOKIE}=" in cookies else None
            host.requests.append((self.command, path, sent))
            key = f"{self.command} {path.removeprefix('/api/v1')}"
            default = (200, items if key == "GET /library/items" else {})
            status, body, *extra = host.answers.get(key, default)
            headers = {"Content-Type": "application/json", **(extra[0] if extra else {})}
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = _answer

        def log_message(self, *args: object) -> None:
            """Keep the test output quiet."""
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield host, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Callable[..., tuple[int, str]]:
    """Run the smoke's ``main`` against a base and a contract, with the fake CLI.

    Args:
        tmp_path: Scratch directory.
        capsys: Captures the script's stdout and stderr.

    Returns:
        A callable returning the exit code and everything printed.
    """
    module = _load()

    def _run(base: str, contract: Path, cli: list[str] | None = None) -> tuple[int, str]:
        """Run ``main`` and gather what it printed.

        Args:
            base: The host's base URL.
            contract: The OpenAPI document.
            cli: The fake CLI; the default one prints the token.

        Returns:
            The exit code and stdout plus stderr.
        """
        code = module.main(["--base", base, "--contract", str(contract)], cli=cli or _cli(tmp_path))
        captured = capsys.readouterr()
        return code, captured.out + captured.err

    return _run


def test_every_get_is_called_and_no_write_is(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """Every GET of the contract is called, signed in, with the library's ids; no POST but the sign-out."""
    with _host() as (host, base):
        code, out = run(base, _contract(tmp_path))
    gets = [(path, cookie) for method, path, cookie in host.requests if method == "GET"]
    assert sorted(path for path, _ in gets) == [
        "/api/v1/library/items",
        "/api/v1/media/tmdb/603",
        "/api/v1/version",
    ]
    assert {cookie for _, cookie in gets} == {TOKEN}
    assert [(m, p) for m, p, _ in host.requests if m != "GET"] == [("POST", "/api/v1/auth/logout")]
    assert (code, out.strip()) == (0, "SMOKE OK 3 GETs")


def test_a_503_names_the_operation(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A 503 gives one ``SMOKE RED`` line with the operation id, the status and the problem's code."""
    with _host({"GET /media/tmdb/603": (503, {"code": "library.unavailable"})}) as (_, base):
        code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readMediaSheet 503 library.unavailable"]


def test_a_new_get_with_an_unknown_required_parameter_is_red(
    tmp_path: Path, run: Callable[..., tuple[int, str]]
) -> None:
    """A required parameter with no source is red by name, and that GET is not called."""
    new_get = {"operationId": "readThing", "parameters": [{"name": "shelf", "in": "query", "required": True}]}
    with _host() as (host, base):
        code, out = run(base, _contract(tmp_path, {"/thing": new_get}))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readThing 0 unresolvable parameter shelf"]
    assert all(path != "/api/v1/thing" for _, path, _ in host.requests)


def test_sign_out_happens_even_after_a_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """After a red, the session is still closed, with its own cookie."""
    with _host({"GET /version": (500, {"code": "internal"})}) as (host, base):
        code, _ = run(base, _contract(tmp_path))
    assert code == 1
    assert ("POST", "/api/v1/auth/logout", TOKEN) in host.requests


def test_the_token_never_appears_in_the_output(
    tmp_path: Path, run: Callable[..., tuple[int, str]], dead_host: str
) -> None:
    """Green, red, a 401 or a dead host: the session value is on no printed line."""
    outputs = []
    with _host() as (_, base):
        outputs.append(run(base, _contract(tmp_path))[1])
    with _host({"GET /version": (401, {"code": TOKEN}), "GET /media/tmdb/603": (500, {})}) as (_, base):
        outputs.append(run(base, _contract(tmp_path))[1])
    outputs.append(run(dead_host, _contract(tmp_path))[1])
    assert all(TOKEN not in out for out in outputs)
    assert "SMOKE RED readVersion 401" in outputs[1]
    assert "SMOKE RED readVersion 401 ***" in outputs[1]


def test_an_empty_library_is_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A library with no item is red: nothing proves the host serves any title."""
    empty = {"items": [], "total": 0, "matching": 0, "loaded": 0}
    with _host({"GET /library/items": (200, empty)}) as (_, base):
        code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert "SMOKE RED readLibraryItems 200 library.empty" in out


def test_a_cli_that_fails_is_red_and_calls_nothing(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """No token, no call: the CLI's failure is one red line."""
    with _host() as (host, base):
        code, out = run(base, _contract(tmp_path), cli=_cli(tmp_path, token="", exit_code=1))
    assert code == 1
    assert host.requests == []
    assert out.strip().startswith("SMOKE RED openSession 1 ")


POSTER = {
    "operationId": "readMediaPoster",
    "parameters": [
        {"name": "provider", "in": "path", "required": True},
        {"name": "providerId", "in": "path", "required": True},
    ],
}


@contextmanager
def _raw_host(reply: bytes) -> Iterator[str]:
    """Serve a host that answers every connection with raw bytes (a broken protocol).

    Args:
        reply: What is written to each connection before it is closed.

    Yields:
        The base URL.
    """
    import socketserver

    class Raw(socketserver.BaseRequestHandler):
        """Write the canned bytes and hang up."""

        def handle(self) -> None:
            """Read the request, then answer with the canned bytes."""
            self.request.recv(65536)
            self.request.sendall(reply)

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Raw)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_a_403_on_a_get_is_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """Any status of 400 or more is red, a 403 included."""
    with _host({"GET /version": (403, {"code": "right.missing"})}) as (_, base):
        code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readVersion 403 right.missing"]


def test_a_404_on_a_poster_stays_green(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A title with no poster answers 404: the one allowlisted pair."""
    contract = _contract(tmp_path, {"/media/{provider}/{providerId}/poster": POSTER})
    with _host({"GET /media/tmdb/603/poster": (404, {"code": "poster.missing"})}) as (_, base):
        code, out = run(base, contract)
    assert (code, out.strip()) == (0, "SMOKE OK 4 GETs")


def test_a_403_on_a_poster_is_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """The allowlist is the pair (operation, 404), not the operation."""
    contract = _contract(tmp_path, {"/media/{provider}/{providerId}/poster": POSTER})
    with _host({"GET /media/tmdb/603/poster": (403, {})}) as (_, base):
        code, out = run(base, contract)
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readMediaPoster 403 -"]


def test_a_library_that_is_not_200_is_red_with_its_own_id(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A library 404 is red itself, ahead of the reds that follow for want of a sample."""
    with _host({"GET /library/items": (404, {"code": "route.missing"})}) as (_, base):
        code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert out.strip().splitlines()[0] == "SMOKE RED readLibraryItems 404 route.missing"


def test_a_broken_protocol_answer_is_red_not_a_traceback(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A reply that is not HTTP gives ``SMOKE RED`` lines and exit 1, and no traceback."""
    with _raw_host(b"not http at all\r\n\r\n") as base:
        code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert "Traceback" not in out
    assert all(line.startswith("SMOKE RED ") for line in out.strip().splitlines())
    assert "SMOKE RED readLibraryItems 0 internal." in out


def test_ids_that_are_not_an_object_are_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A library item whose ``ids`` is a string is a red line, not a traceback."""
    body = {"items": [{"ids": "x"}], "total": 1, "matching": 1, "loaded": 1}
    with _host({"GET /library/items": (200, body)}) as (_, base):
        code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert "Traceback" not in out
    assert out.strip().splitlines()[0].startswith("SMOKE RED ")
    assert " 0 internal." in out


def test_a_dead_host_gives_one_red_line(tmp_path: Path, run: Callable[..., tuple[int, str]], dead_host: str) -> None:
    """The first unreachable answer stops the round: one line, not one per GET."""
    code, out = run(dead_host, _contract(tmp_path))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readLibraryItems 0 host.unreachable"]


def test_a_cli_without_token_carries_its_exit_code_and_stderr_goes_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The red line names the CLI's exit code; its last stderr line goes to stderr, never stdout."""
    cli = _cli(tmp_path, token="", exit_code=2, stderr="first reason\nnot a dev checkout\n")
    code = _load().main(["--base", "http://127.0.0.1:1", "--contract", str(_contract(tmp_path))], cli=cli)
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.strip().splitlines() == ["SMOKE RED openSession 2 cli.no_token.2"]
    assert "not a dev checkout" in captured.err
    assert "not a dev checkout" not in captured.out


def _typed_contract(tmp_path: Path, media: dict[str, list[str]]) -> Path:
    """Write a contract whose GETs declare the media types of their 200, by operation id.

    Args:
        tmp_path: Where the file goes.
        media: The declared 2xx media types, by operation id (``readVersion``, ``readLibraryItems``).

    Returns:
        The contract's path.
    """
    paths = {
        "/version": {"get": {"operationId": "readVersion"}},
        "/library/items": {"get": {"operationId": "readLibraryItems"}},
    }
    for item in paths.values():
        operation = item["get"]
        operation["responses"] = {"200": {"content": {kind: {} for kind in media[operation["operationId"]]}}}
    target = tmp_path / "typed-contract.json"
    target.write_text(json.dumps({"paths": paths}))
    return target


JSON_MEDIA = {"readVersion": ["application/json"], "readLibraryItems": ["application/json"]}


def test_a_200_that_is_html_is_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A host that answers a v1 path with its HTML fallback is red, not green on the 200."""
    html = (200, b"<html>login</html>", {"Content-Type": "text/html"})
    with _host({"GET /version": html}) as (_, base):
        code, out = run(base, _typed_contract(tmp_path, JSON_MEDIA))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readVersion 200 body.content_type"]


def test_a_json_200_whose_body_is_not_json_is_red(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A 200 that claims JSON but does not parse is red."""
    with _host({"GET /version": (200, b"{not json")}) as (_, base):
        code, out = run(base, _typed_contract(tmp_path, JSON_MEDIA))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readVersion 200 body.not_json"]


def test_a_200_image_where_the_contract_declares_an_image_is_green(
    tmp_path: Path, run: Callable[..., tuple[int, str]]
) -> None:
    """The check follows the contract: a poster's 200 is an image, and is not red for not being JSON."""
    media = {**JSON_MEDIA, "readVersion": ["image/png", "image/jpeg"]}
    png = (200, b"\x89PNG fake", {"Content-Type": "image/png"})
    with _host({"GET /version": png}) as (_, base):
        code, out = run(base, _typed_contract(tmp_path, media))
    assert (code, out.strip()) == (0, "SMOKE OK 2 GETs")


def test_a_redirect_is_red_and_not_followed_with_the_session(
    tmp_path: Path, run: Callable[..., tuple[int, str]]
) -> None:
    """A 3xx is red, and the session cookie never reaches the place it points to (another origin included)."""
    with _host() as (elsewhere, other_base):
        redirect = (302, {}, {"Location": f"{other_base}/api/v1/version"})
        with _host({"GET /version": redirect}) as (host, base):
            code, out = run(base, _contract(tmp_path))
    assert code == 1
    assert out.strip().splitlines() == ["SMOKE RED readVersion 302 redirect"]
    assert elsewhere.requests == []
    assert [path for _, path, _ in host.requests if path.endswith("/version")] == ["/api/v1/version"]


SEASONS = {
    "operationId": "readMediaSeasons",
    "parameters": [
        {"name": "provider", "in": "path", "required": True},
        {"name": "providerId", "in": "path", "required": True},
    ],
}
TWO_KINDS = {
    "items": [{"kind": "movie", "ids": {"tmdb": 1}}, {"kind": "show", "ids": {"tvdb": 2}}],
    "total": 2,
    "matching": 2,
    "loaded": 2,
}


def test_the_seasons_get_is_drawn_from_a_show_not_the_first_item(
    tmp_path: Path, run: Callable[..., tuple[int, str]]
) -> None:
    """A movie listed first is not the seasons' sample: the show's ids are sent, and the movie's never are.

    Seasons of a movie answer 404 by design, so drawing them from the first item made the smoke
    red on a healthy host.
    """
    contract = _contract(tmp_path, {"/media/{provider}/{providerId}/seasons": SEASONS})
    answers = {
        "GET /library/items": (200, TWO_KINDS),
        "GET /media/tmdb/1/seasons": (404, {"code": "media.not_found"}),
        "GET /media/tvdb/2/seasons": (200, {"seasons": []}),
    }
    with _host(answers) as (host, base):
        code, out = run(base, contract)
    paths = [path for _, path, _ in host.requests]
    assert "/api/v1/media/tvdb/2/seasons" in paths
    assert "/api/v1/media/tmdb/1/seasons" not in paths
    assert (code, out.strip()) == (0, "SMOKE OK 4 GETs")


def test_a_library_with_no_show_skips_the_seasons_get_with_one_line(
    tmp_path: Path, run: Callable[..., tuple[int, str]]
) -> None:
    """No show to draw from: the seasons GET is skipped with one line, not red, and not called."""
    movies_only = {"items": [{"kind": "movie", "ids": {"tmdb": 1}}], "total": 1, "matching": 1, "loaded": 1}
    contract = _contract(tmp_path, {"/media/{provider}/{providerId}/seasons": SEASONS})
    with _host({"GET /library/items": (200, movies_only)}) as (host, base):
        code, out = run(base, contract)
    assert all("/seasons" not in path for _, path, _ in host.requests)
    assert out.strip().splitlines() == [
        "SMOKE SKIP readMediaSeasons no show in the library",
        "SMOKE OK 3 GETs",
    ]
    assert code == 0


def test_a_show_without_ids_is_red_not_a_skip(tmp_path: Path, run: Callable[..., tuple[int, str]]) -> None:
    """A show that exists but has no ids is a red line for its seasons GET: a skip would hide it."""
    body = {
        "items": [{"kind": "movie", "ids": {"tmdb": 1}}, {"kind": "show"}],
        "total": 2,
        "matching": 2,
        "loaded": 2,
    }
    contract = _contract(tmp_path, {"/media/{provider}/{providerId}/seasons": SEASONS})
    with _host({"GET /library/items": (200, body)}) as (host, base):
        code, out = run(base, contract)
    assert code == 1
    assert "SMOKE SKIP" not in out
    assert "SMOKE RED readMediaSeasons 0 no sample for parameter provider" in out
    assert all("/seasons" not in path for _, path, _ in host.requests)


def test_a_failed_library_gives_no_skip_line_for_its_seasons(
    tmp_path: Path, run: Callable[..., tuple[int, str]]
) -> None:
    """A library that answers 404 is red itself; its seasons GET is red for want of a sample, not skipped."""
    contract = _contract(tmp_path, {"/media/{provider}/{providerId}/seasons": SEASONS})
    with _host({"GET /library/items": (404, {"code": "route.missing"})}) as (_, base):
        code, out = run(base, contract)
    assert code == 1
    assert "SMOKE SKIP" not in out
    assert "SMOKE RED readMediaSeasons 0 no sample for parameter provider" in out
