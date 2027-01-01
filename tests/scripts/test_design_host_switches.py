"""The design host's door (v1's session) and its one switch, its own rebuild.

WHAT IT PAYS FOR. The v1 sign-in is tm-design's only door: the host asks v1
who is signed in, and the application's code must never reach a visitor v1 has
not signed in. And a host that serves a tree another process builds must never
rebuild it itself (`TM_DESIGN_REBUILD=off`) — its own `npm run build` has no
`--mode design-host`, and would silently serve a full-mock build. The default
is `on`.

WHAT MAKES IT NON-VACUOUS. `serve.py` runs as the process it is, on an
ephemeral port, over a scratch design root, and v1 is a stub on another port
that accepts one session value and counts what it is asked. The door is read on
the wire: the sign-in page and a 401 with no session or a refused one, the
document with an accepted one, a named 503 when v1 does not answer. The rebuild
is read through the scratch `package.json`, whose `build` script leaves a mark:
with the switch on, a stale build leaves it — so the probe sees a spawn when
there is one — and with it off, nothing is spawned.
"""

from __future__ import annotations

import html
import http.client
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from _repo_paths import MAQUETTE

from personalscraper.http_v1.security_headers import CONTENT_SECURITY_POLICY, SECURITY_HEADERS

ROOT = Path(__file__).resolve().parents[2]
DESIGN = MAQUETTE / "design"
SERVE = MAQUETTE / "serve.py"

# What the scratch build serves, so the document is told from the sign-in page.
DOCUMENT = b"<!doctype html><html><head></head><body>the built document</body></html>"
# Where the scratch `build` script leaves its mark when npm runs it.
MARK = "npm-ran"
# The npm `serve.py` itself would call, mirrored: the operator's when present.
OPERATOR_NPM = os.path.expanduser("~/.nvm/versions/node/v22.13.1/bin/npm")


def scratch_root(tmp_path: Path, *, stale: bool) -> Path:
    """Build a scratch design root that `serve.py` can serve.

    Args:
        tmp_path: The pytest scratch directory.
        stale: Whether the build is older than its sources.

    Returns:
        The root: the real shell document, stylesheets and resource (the sign-in
        page is extracted from them), a `package.json` whose build leaves a mark,
        and a `dist/` holding a known document.
    """
    root = tmp_path / "design"
    (root / "src" / "styles").mkdir(parents=True)
    (root / "src" / "i18n").mkdir()
    shutil.copy2(DESIGN / "index.html", root / "index.html")
    for name in ("base.css", "theme.css"):
        shutil.copy2(DESIGN / "src" / "styles" / name, root / "src" / "styles" / name)
    # BOTH catalogues: the sign-in page is worded in the visitor's language.
    for language in ("fr", "en"):
        shutil.copy2(DESIGN / "src" / "i18n" / f"{language}.json", root / "src" / "i18n" / f"{language}.json")
    for folder in ("boot", "fonts"):
        shutil.copytree(DESIGN / folder, root / folder)
    # The sign-in page draws its password button with the application's icons.
    (root / "src" / "app").mkdir()
    shutil.copy2(DESIGN / "src" / "app" / "icons.ts", root / "src" / "app" / "icons.ts")
    for name in ("vite.config.mjs", "build-identity.mjs", "worker-source.mjs", "worker-cap.mjs", "app-bundle.mjs"):
        (root / name).write_text("// scratch\n", encoding="utf-8")
    (root / "package.json").write_text(
        f'{{"name": "scratch", "private": true, "scripts": {{"build": "touch {MARK}"}}}}\n',
        encoding="utf-8",
    )
    (root / "dist" / "vite").mkdir(parents=True)
    (root / "dist" / "index.html").write_bytes(DOCUMENT)
    (root / "dist" / "vite" / "entry.js").write_text("export {};\n", encoding="utf-8")
    sources = max(path.stat().st_mtime for path in root.rglob("*") if path.is_file() and "dist" not in path.parts)
    built = sources - 60 if stale else sources + 60
    os.utime(root / "dist" / "index.html", (built, built))
    return root


def free_port() -> int:
    """Return a port nothing listens on now.

    Returns:
        An ephemeral port of the loopback.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@contextmanager
def serving(root: Path, **switches: str) -> Iterator[int]:
    """Run `serve.py` over a scratch root until the block ends.

    Args:
        root: The scratch design root.
        **switches: The host's environment, by name.

    Yields:
        The port it answers on.
    """
    port = free_port()
    environment = {**os.environ, "TM_DESIGN_ROOT": str(root), **switches}
    process = subprocess.Popen(
        [sys.executable, str(SERVE), str(port)],
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    # Stopped first: reading a live process's stderr would block.
                    process.kill()
                    process.wait(timeout=10)
                    said = process.stderr.read().decode() if process.stderr else ""
                    raise AssertionError(said or "serve.py never answered")
                time.sleep(0.05)
        yield port
    finally:
        process.terminate()
        process.wait(timeout=10)
        if process.stderr:
            process.stderr.close()


def ask(
    port: int, path: str, method: str = "GET", body: str | None = None, cookie: str | None = None
) -> tuple[int, dict[str, str], bytes]:
    """Ask the host once.

    Args:
        port: The host's port.
        path: The address.
        method: The method.
        body: A form body, if any.
        cookie: The `Cookie` header, if any.

    Returns:
        The status, the headers (lower-case names), and the body.
    """
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
    # A FRENCH BROWSER, the operator's: the sign-in page speaks the visitor's language, and the
    # words these holds read are the French catalogue's (`test_design_host_language.py` holds the rest).
    headers["Accept-Language"] = "fr-FR,fr;q=0.9"
    if cookie is not None:
        headers["Cookie"] = cookie
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    found = {name.lower(): value for name, value in response.getheaders()}
    connection.close()
    return response.status, found, data


# The one session value the stub v1 accepts.
ACCEPTED = "accepted-session"
# A session v1 knows ended (401 `auth.required`), and one of an account an Admin cut (403 `auth.access_disabled`).
ENDED = "ended-session"
CUT = "cut-session"


@contextmanager
def stub_v1(role: dict[str, object] | None = None) -> Iterator[tuple[str, list[str]]]:
    """Run a stub v1 that accepts one session on `/api/v1/auth/me`.

    Args:
        role: The role the accepted session's account holds; an Admin's by default.

    Yields:
        Its base URL, and the `Cookie` headers it was asked with, in order.
    """
    asked: list[str] = []

    class AuthMe(http.server.BaseHTTPRequestHandler):
        """Answers `/api/v1/auth/me`: 200 for the accepted session, 401 otherwise."""

        def do_GET(self) -> None:  # name imposed by BaseHTTPRequestHandler
            """Answer one session check."""
            cookie = self.headers.get("Cookie") or ""
            asked.append(cookie)
            status = 200 if self.path == "/api/v1/auth/me" and cookie == f"tm_v1_session={ACCEPTED}" else 401
            body = json.dumps({"role": role or {"kind": "admin", "rights": []}} if status == 200 else {}).encode()
            if status == 401 and cookie == f"tm_v1_session={ENDED}":
                body = json.dumps({"code": "auth.required"}).encode()
            if cookie == f"tm_v1_session={CUT}":
                status, body = 403, json.dumps({"code": "auth.access_disabled"}).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: object) -> None:
            """Stay quiet."""

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), AuthMe)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", asked
    finally:
        server.shutdown()
        server.server_close()


def test_the_host_has_no_door_of_its_own_and_ignores_the_old_switch(tmp_path: Path) -> None:
    """The shared password is gone: `TM_DESIGN_GATE` is read by nothing, and a host cookie admits nobody."""
    with (
        stub_v1() as (v1, asked),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_GATE="shared", TM_DESIGN_V1_URL=v1) as port,
    ):
        status, _, body = ask(port, "/", cookie="tm_design=any-value-at-all")
        assert status == 401
        assert b"/boot/sign-in.js" in body and b'action="/login"' not in body
        assert b"the built document" not in body
        assert ask(port, "/vite/entry.js", cookie="tm_design=any-value-at-all")[0] == 401
        assert ask(port, "/logout")[0] == 401  # no such route any more: the sign-in page answers
        assert asked == []


def test_the_v1_door_shows_its_sign_in_page_to_no_session(tmp_path: Path) -> None:
    """With no session, the v1 door answers 401 with a page that posts to v1, and asks v1 nothing."""
    with (
        stub_v1() as (v1, asked),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        status, headers, body = ask(port, "/")
        assert status == 401
        assert b"/boot/sign-in.js" in body
        assert b'type="email"' in body
        assert b'action="/login"' not in body
        assert b"the built document" not in body
        assert ask(port, "/vite/entry.js")[0] == 401
        assert "set-cookie" not in headers
        assert asked == []


def test_the_v1_door_serves_the_document_to_a_session_v1_accepts(tmp_path: Path) -> None:
    """An accepted session gets the document and its bundle, v1 asked once for both."""
    with (
        stub_v1() as (v1, asked),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        cookie = f"tm_design=other; tm_v1_session={ACCEPTED}"
        status, _, body = ask(port, "/", cookie=cookie)
        assert status == 200 and b"the built document" in body, body[:300]
        assert ask(port, "/vite/entry.js", cookie=cookie)[0] == 200
        # Only v1's own cookie is forwarded, and the second ask is the cache's.
        assert asked == [f"tm_v1_session={ACCEPTED}"]


def test_the_typeface_the_build_writes_beside_the_bundle_is_served(tmp_path: Path) -> None:
    """The built stylesheet names the typeface under `/vite/`: the host serves it as the font it is."""
    root = scratch_root(tmp_path, stale=False)
    shutil.copy2(root / "fonts" / "geist-variable.woff2", root / "dist" / "vite" / "geist-variable-hash.woff2")
    with stub_v1() as (v1, _), serving(root, TM_DESIGN_V1_URL=v1) as port:
        status, headers, body = ask(port, "/vite/geist-variable-hash.woff2", cookie=f"tm_v1_session={ACCEPTED}")
    assert (status, headers.get("content-type")) == (200, "font/woff2")
    assert body == (DESIGN / "fonts" / "geist-variable.woff2").read_bytes()


def test_the_v1_door_refuses_a_session_v1_refuses(tmp_path: Path) -> None:
    """A session v1 refuses gets the sign-in page, and the refusal is asked again, never kept."""
    with (
        stub_v1() as (v1, asked),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        for _ in range(2):
            status, _, body = ask(port, "/", cookie="tm_v1_session=ended")
            assert status == 401 and b"the built document" not in body
        assert len(asked) == 2


def test_the_v1_door_names_v1_when_it_does_not_answer(tmp_path: Path) -> None:
    """v1 down is a 503 naming it, never the sign-in page."""
    silent = f"http://127.0.0.1:{free_port()}"
    with serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=silent) as port:
        status, _, body = ask(port, "/", cookie=f"tm_v1_session={ACCEPTED}")
    assert status == 503
    assert b"loginform" not in body


def test_the_v1_unreachable_page_speaks_the_interface_words_and_names_no_dead_setting(tmp_path: Path) -> None:
    """The 503 a visitor meets when v1 is down is worded from `server.v1Unreachable`; no retired variable is named."""
    silent = f"http://127.0.0.1:{free_port()}"
    with serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=silent) as port:
        _, _, body = ask(port, "/media?panel=x&y=1", cookie=f"tm_v1_session={ACCEPTED}")
    texts = json.loads((DESIGN / "src" / "i18n" / "fr.json").read_text(encoding="utf-8"))["server"]["v1Unreachable"]
    for key in ("title", "heading", "body", "retry"):
        assert texts[key].encode() in body
    assert b"TM_DESIGN_GATE" not in body
    # NO LOCAL ADDRESS, in no language: what v1 did is the host's log's. « Réessayer » asks the same page again.
    assert b"127.0.0.1" not in body
    assert b"answer" not in body
    assert b'href="/media?panel=x&amp;y=1"' in body


def test_the_v1_door_answers_no_form_post_and_issues_no_cookie(tmp_path: Path) -> None:
    """Under the v1 door, the host's own form post is no door: 303 home, no cookie."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        status, headers, _ = ask(port, "/login", "POST", "username=someone&password=wrong")
    assert (status, headers.get("location")) == (303, "/")
    assert "set-cookie" not in headers


def test_a_setting_takes_its_values_and_nothing_else(tmp_path: Path) -> None:
    """A switch set to a value it does not take stops the host at boot, naming it."""
    with pytest.raises(AssertionError, match="TM_DESIGN_REBUILD"):
        with serving(scratch_root(tmp_path, stale=False), TM_DESIGN_REBUILD="maybe"):
            pass


def test_the_rebuild_off_never_spawns_npm(tmp_path: Path) -> None:
    """With the rebuild off, a stale build is a named 503 and npm is never run."""
    root = scratch_root(tmp_path, stale=True)
    with stub_v1() as (v1, _), serving(root, TM_DESIGN_V1_URL=v1, TM_DESIGN_REBUILD="off") as port:
        status, _, body = ask(port, "/", cookie=f"tm_v1_session={ACCEPTED}")
    assert status == 503
    assert b"TM_DESIGN_REBUILD" in body
    assert not (root / MARK).exists()


def test_the_rebuild_on_spawns_npm_over_a_stale_build(tmp_path: Path) -> None:
    """The probe's control: with the rebuild on, the same stale build runs npm."""
    if not (os.path.exists(OPERATOR_NPM) or shutil.which("npm")):
        pytest.skip("no npm on this machine — the rebuild cannot be driven here")
    root = scratch_root(tmp_path, stale=True)
    with stub_v1() as (v1, _), serving(root, TM_DESIGN_V1_URL=v1) as port:
        ask(port, "/", cookie=f"tm_v1_session={ACCEPTED}")
    assert (root / MARK).exists()


# Drives the v1 sign-in page's script under node, over a stand-in document: the
# page is loaded `loads` times and every request it makes is counted —
# `/api/v1/auth/me` answers `status` if it is asked (whatever v1 would answer).
LOAD_DRIVER = """
const script = process.argv[1];
const status = Number(process.argv[2]);
const loads = Number(process.argv[3]);
const seen = { asked: 0, replaced: 0 };
globalThis.location = { pathname: '/', search: '', replace: () => { seen.replaced += 1; } };
globalThis.document = {
  querySelector: () => ({ addEventListener: () => {} }),
  currentScript: { dataset: JSON.parse(process.argv[4]) },
};
globalThis.fetch = () => {
  seen.asked += 1;
  return Promise.resolve({ ok: status === 200, status });
};
(async () => {
  for (let load = 0; load < loads; load += 1) {
    new Function(script)();
    await new Promise((settle) => setTimeout(settle, 0));
  }
  console.log(JSON.stringify(seen));
})();
"""


# What the page is built to say of a sign-in request the server never answered.
NO_ANSWER = "The server did not answer."


def sign_in_script_of(v1_door: object, return_to: str) -> tuple[str, str]:
    """The sign-in script as the browser runs it: the file, and the dataset its tag carries.

    Args:
        v1_door: The door's module.
        return_to: The place the page was built to return to.

    Returns:
        The script file's text, and the tag's `data-*` attributes as the JSON of its `dataset`.
    """
    tag = v1_door.sign_in_script(return_to, NO_ANSWER)  # type: ignore[attr-defined]
    assert tag.startswith('<script src="/boot/sign-in.js"') and tag.endswith("></script>")
    attributes = {name: html.unescape(value) for name, value in re.findall(r'data-([a-z-]+)="([^"]*)"', tag)}
    assert attributes["no-answer"] == NO_ANSWER
    dataset = {re.sub(r"-(\w)", lambda m: m.group(1).upper(), name): value for name, value in attributes.items()}
    return (DESIGN / "boot" / "sign-in.js").read_text(encoding="utf-8"), json.dumps(dataset)


def load(status: int, loads: int) -> dict[str, int]:
    """Run the v1 sign-in page's script, as `loads` page loads in a row.

    Args:
        status: What `/api/v1/auth/me` answers, were it asked (whatever v1 would
            answer: the page is expected not to ask).
        loads: How many times the page loads in a row.

    Returns:
        How many requests the page made, and how many times it navigated.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine — the sign-in page's script cannot be driven here")
    sys.path.insert(0, str(MAQUETTE))
    try:
        import v1_door
    finally:
        sys.path.remove(str(MAQUETTE))
    script, dataset = sign_in_script_of(v1_door, "/")
    run = subprocess.run(
        [node, "-e", LOAD_DRIVER, script, str(status), str(loads), dataset],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(run.stdout)


def test_the_sign_in_page_asks_nothing_and_never_reloads_on_load() -> None:
    """The cookie is `SameSite=Lax`: a session held reaches the door on arrival, so the page never probes for it."""
    assert load(200, loads=3) == {"asked": 0, "replaced": 0}
    assert load(401, loads=3) == {"asked": 0, "replaced": 0}


def reason_of(body: bytes) -> str | None:
    """The sentence the sign-in page gives for why the session ended, if it gives one.

    Args:
        body: The sign-in page.

    Returns:
        The text of its `login/reason` line, or None when the page has none.
    """
    found = re.search(rb'<p[^>]*data-part="login/reason"[^>]*>([^<]*)</p>', body)
    return found.group(1).decode() if found else None


def words(key: str) -> str:
    """One of the host's French sentences, read from the interface's resource.

    Args:
        key: The key under `server.login`.

    Returns:
        The sentence.
    """
    return str(json.loads((DESIGN / "src" / "i18n" / "fr.json").read_text(encoding="utf-8"))["server"]["login"][key])


def test_a_stale_post_to_login_is_answered_cleanly_and_never_echoed(tmp_path: Path) -> None:
    """The form body is read and discarded, so it is neither the next request line nor in any answer."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        body = "username=someone&password=hunter2-correct-horse"
        connection.request("POST", "/login", body=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
        first = connection.getresponse()
        first_body = first.read()
        # The same connection carries the next request: an unread body would be parsed as its line.
        connection.request("GET", "/")
        second = connection.getresponse()
        second_body = second.read()
        connection.close()
    assert (first.status, first.getheader("Location")) == (303, "/")
    assert second.status == 401 and b"loginform" in second_body
    assert b"hunter2" not in first_body + second_body
    assert b"hunter2" not in repr(first.getheaders()).encode()


def test_the_sign_in_page_says_the_session_ended_when_v1_says_so(tmp_path: Path) -> None:
    """A session v1 answers 401 `auth.required` is « expired » — in the interface's words."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        _, _, body = ask(port, "/", cookie=f"tm_v1_session={ENDED}")
    assert reason_of(body) == words("reasonExpired")


def test_the_sign_in_page_says_the_access_was_cut_when_v1_says_so(tmp_path: Path) -> None:
    """A session v1 answers 403 `auth.access_disabled` is « disabled by an administrator »."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        _, _, body = ask(port, "/", cookie=f"tm_v1_session={CUT}")
        _, _, after_sign_in = ask(port, "/?refus=1&why=auth.access_disabled")
    assert reason_of(body) == words("reasonDisabled")
    assert reason_of(after_sign_in) == words("reasonDisabled")


def bad_credentials_shown(body: bytes) -> bool:
    """Whether the sign-in page shows its « bad credentials » line.

    Args:
        body: The sign-in page.

    Returns:
        True when `#loginerr` is drawn without `hidden`.
    """
    found = re.search(rb'<[^>]*\bid="loginerr"[^>]*>', body)
    assert found, "the sign-in page has no #loginerr"
    return re.search(rb"\shidden\b", found.group(0)) is None


def test_a_known_reason_replaces_the_bad_credentials_line(tmp_path: Path) -> None:
    """A refusal v1 explained says only why; a bare refusal still says the credentials were wrong."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        explained = ask(port, "/?refus=1&why=auth.access_disabled")[2]
        bare = ask(port, "/?refus=1")[2]
    assert reason_of(explained) == words("reasonDisabled")
    assert not bad_credentials_shown(explained)
    assert bad_credentials_shown(bare)
    assert reason_of(bare) is None


def test_a_dead_session_does_not_hide_what_the_sign_in_answered(tmp_path: Path) -> None:
    """A refused sign-in leaves the dead cookie: the attempt's outcome is said, not « expired »."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        bare = ask(port, "/?refus=1", cookie=f"tm_v1_session={ENDED}")[2]
        explained = ask(port, "/?refus=1&why=auth.access_disabled", cookie=f"tm_v1_session={ENDED}")[2]
    assert reason_of(bare) is None
    assert bad_credentials_shown(bare)
    assert reason_of(explained) == words("reasonDisabled")


def test_a_plain_first_visit_shows_no_reason_and_a_forged_one_is_never_echoed(tmp_path: Path) -> None:
    """No cookie, an unknown code or markup in `why`: no reason line, and nothing echoed."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        bodies = [
            ask(port, "/")[2],
            ask(port, "/?refus=1&why=auth.refused")[2],
            ask(port, "/?refus=1&why=%3Cscript%3Ealert(1)%3C/script%3E")[2],
        ]
    assert [reason_of(body) for body in bodies] == [None, None, None]
    assert b"alert(1)" not in bodies[2]
    assert [b"login/reason" in body for body in bodies] == [False, False, False]


@pytest.mark.parametrize(
    ("asked", "kept"),
    [
        ("/", "/"),
        ("/mediasheet/12?tab=files", "/mediasheet/12?tab=files"),
        ("/profile/refus%C3%A9", "/profile/refus%C3%A9"),
        ("", "/"),
        ("//evil.example/x", "/"),
        ("///evil.example", "/"),
        ("/\\evil.example", "/"),
        ("\\\\evil.example", "/"),
        ("https://evil.example/", "/"),
        ("http:evil.example", "/"),
        ("javascript:alert(1)", "/"),
        ("evil.example/x", "/"),
        ("/ok\nSet-Cookie: a=b", "/"),
        ("/ok\t/..//evil.example", "/"),
    ],
)
def test_only_a_same_origin_path_is_a_place_to_return_to(asked: str, kept: str) -> None:
    """An absolute URL, `//host`, a scheme, a backslash or a control character is replaced by `/`."""
    sys.path.insert(0, str(MAQUETTE))
    try:
        import v1_door
    finally:
        sys.path.remove(str(MAQUETTE))
    assert v1_door.safe_return_path(asked) == kept


def test_the_sign_in_page_carries_the_address_that_was_asked_and_never_a_foreign_one(tmp_path: Path) -> None:
    """The page names the deep link as its return place; `next` is honoured only when it is a path."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        deep = ask(port, "/mediasheet/12?tab=files")[2]
        after_refusal = ask(port, "/?refus=1&next=%2Fmediasheet%2F12")[2]
        foreign = ask(port, "/?refus=1&next=https%3A%2F%2Fevil.example%2F")[2]
        slashes = ask(port, "//evil.example/x")[2]
    assert b"&quot;/mediasheet/12?tab=files&quot;" in deep
    assert b"&quot;/mediasheet/12&quot;" in after_refusal
    assert b"evil.example" not in foreign
    # Python's own server already folds a leading `//` of the request line into one `/`: whatever
    # reaches the page is a path, and never a scheme-relative address.
    assert b"&quot;//" not in slashes


# Drives the page's submit under node: `status` and `code` are what v1's login answers.
SUBMIT_DRIVER = """
const script = process.argv[1];
const answered = { status: Number(process.argv[2]), code: process.argv[3] };
const seen = { replaced: [], stored: {}, focused: 0 };
let submit = null;
globalThis.sessionStorage = {
  setItem: (key, value) => { seen.stored[key] = value; },
};
globalThis.location = { pathname: '/', search: '', replace: (to) => { seen.replaced.push(to); } };
const form = {
  username: { value: ' a@b.c ' }, password: { value: 'pw', focus: () => { seen.focused += 1; } },
  addEventListener: (name, handler) => { if (name === 'submit') submit = handler; },
  checkValidity: () => true,
};
// The page as the startup switch leaves it at the submit: the form's screen hidden, the startup screen shown.
const parts = {
  '#loginform': form,
  '#loginerr': {
    textContent: 'Invalid credentials', hidden: true,
    setAttribute: (name, value) => { seen.role = name === 'role' ? value : seen.role; },
  },
  '#login': { hidden: true },
  '#splash': { hidden: false },
};
globalThis.document = {
  querySelector: (selector) => parts[selector] ?? null,
  currentScript: { dataset: JSON.parse(process.argv[4]) },
};
globalThis.fetch = (path) => {
  if (path === '/api/v1/auth/login' && answered.status === 0) return Promise.reject(new Error('no answer'));
  if (path === '/api/v1/auth/login') {
    return Promise.resolve({
      ok: answered.status === 200, status: answered.status,
      json: () => Promise.resolve(answered.code ? { code: answered.code } : {}),
    });
  }
  return Promise.resolve({ ok: false, status: 401 });
};
(async () => {
  new Function(script)();
  submit({ preventDefault: () => {} });
  await new Promise((settle) => setTimeout(settle, 20));
  seen.form = { email: form.username.value, password: form.password.value };
  seen.said = parts['#loginerr'].hidden ? null : parts['#loginerr'].textContent;
  seen.shown = { login: !parts['#login'].hidden, splash: !parts['#splash'].hidden };
  console.log(JSON.stringify(seen));
})();
"""


def submit(return_to: str, status: int, code: str = "") -> dict[str, object]:
    """Submit the sign-in page's form under node.

    Args:
        return_to: The place the page was built to return to.
        status: What v1's login answers; 0 for a request that is never answered.
        code: The refusal code in its body, if any.

    Returns:
        `replaced`: the addresses the page navigated to, in order; `stored`: what it wrote to session storage;
        `form`: what the form holds afterwards; `said`: the refusal line's words, None while it is hidden;
        `shown`: which of the form's screen and the startup screen is shown; `focused`: how many times the
        password field was focused; `role`: the role the page gave the refusal line.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine — the sign-in page's script cannot be driven here")
    sys.path.insert(0, str(MAQUETTE))
    try:
        import v1_door
    finally:
        sys.path.remove(str(MAQUETTE))
    script, dataset = sign_in_script_of(v1_door, return_to)
    run = subprocess.run(
        [node, "-e", SUBMIT_DRIVER, script, str(status), code, dataset],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return dict(json.loads(run.stdout))


def test_a_signed_in_page_returns_to_the_address_that_was_asked() -> None:
    """After v1 opens the session, the page goes to its return place, not `/`."""
    assert submit("/mediasheet/12?tab=files", 200)["replaced"] == ["/mediasheet/12?tab=files"]


def test_a_refusal_v1_explains_keeps_the_address_and_says_why() -> None:
    """A refusal with a reason of its own comes back to the sign-in page, the place kept, its code carried."""
    kept = "next=%2Fmediasheet%2F12"
    assert submit("/mediasheet/12", 403, "auth.access_disabled")["replaced"] == [
        f"/?refus=1&why=auth.access_disabled&{kept}"
    ]


def test_refused_credentials_are_said_in_place_and_the_email_is_kept() -> None:
    """Journeys 2026-12-25: a wrong password served the page again, its form empty; the e-mail was lost."""
    refused = submit("/mediasheet/12", 401, "auth.refused")

    assert refused["replaced"] == []
    assert refused["form"] == {"email": " a@b.c ", "password": ""}
    assert refused["said"] == "Invalid credentials"
    assert refused["role"] == "alert"
    assert refused["shown"] == {"login": True, "splash": False}
    assert refused["focused"] == 1


def test_a_sign_in_never_answered_is_not_said_bad_credentials() -> None:
    """A request the server did not answer checked nothing: its own sentence, the form kept as typed."""
    unanswered = submit("/", 0)

    assert unanswered["replaced"] == []
    assert unanswered["said"] == NO_ANSWER
    assert unanswered["form"]["email"] == " a@b.c "
    assert unanswered["shown"] == {"login": True, "splash": False}


def test_a_server_error_with_no_coded_body_is_not_said_bad_credentials() -> None:
    """Row 666: a proxy's 502 while the service restarts checked nothing; it said « Invalid credentials »."""
    gateway = submit("/", 502)

    assert gateway["replaced"] == []
    assert gateway["said"] == NO_ANSWER
    assert gateway["form"]["email"] == " a@b.c "  # type: ignore[index]


def test_the_page_leaves_the_mark_the_first_boot_reads_only_for_a_sign_in_that_worked() -> None:
    """The install proposal comes right after a sign-in: the page leaves its mark on success, never on a refusal."""
    assert submit("/", 200)["stored"] == {"tm-signed-in": "1"}
    assert submit("/", 401, "auth.refused")["stored"] == {}


# ── A Content-Security-Policy without 'unsafe-inline' must be able to run these pages ──

# An executable script with no `src`, a `<style>` element, a `style=` attribute: what such a policy blocks.
INLINE_SCRIPT = re.compile(rb"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>")
INLINE_STYLE = re.compile(rb"<style\b| style=")


def assert_no_inline_code(page: bytes) -> None:
    """Assert a page carries no inline script, style element or style attribute.

    Args:
        page: The page's bytes.
    """
    assert INLINE_SCRIPT.search(page) is None
    assert INLINE_STYLE.search(page) is None


def test_the_sign_in_page_carries_no_inline_script_or_style(tmp_path: Path) -> None:
    """The gate names its scripts and its stylesheet as files; the data they need rides on the tag."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        _, _, page = ask(port, "/?next=%2Fmediasheet%2F12")
    assert_no_inline_code(page)
    assert b'<link rel="stylesheet" href="/login.css">' in page
    for script in ("service-worker-register", "appearance", "login-startup", "sign-in"):
        assert f'<script src="/boot/{script}.js"'.encode() in page, script
    assert b'data-return-to="&quot;/mediasheet/12&quot;"' in page


def test_the_boot_files_the_pages_name_are_served_without_a_session(tmp_path: Path) -> None:
    """Each script, the sign-in stylesheet and the typeface answer a visitor with no session."""
    with (
        stub_v1() as (v1, asked),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        for name in ("service-worker-register", "appearance", "login-startup", "sign-in"):
            status, headers, body = ask(port, f"/boot/{name}.js")
            assert status == 200 and headers["content-type"] == "text/javascript", name
            assert body == (DESIGN / "boot" / f"{name}.js").read_bytes()
        status, headers, css = ask(port, "/login.css")
        assert status == 200 and headers["content-type"] == "text/css"
        assert b"@font-face" in css and b"/fonts/geist-variable.woff2" in css and b"data:" not in css
        status, headers, font = ask(port, "/fonts/geist-variable.woff2")
        assert status == 200 and headers["content-type"] == "font/woff2" and font[:4] == b"wOF2"
        status, headers, host_css = ask(port, "/host.css")
        assert status == 200 and headers["content-type"] == "text/css" and b"body.offline" in host_css
        assert asked == []


@pytest.mark.parametrize(
    "path",
    [
        "/boot/nothing.js",
        "/boot/sign-in.txt",
        "/boot/",
        "/fonts/geist-variable.woff",
        "/boot/..%2findex.html",
        "/boot/../index.html",
    ],
)
def test_the_public_folders_serve_only_their_own_known_files(tmp_path: Path, path: str) -> None:
    """An unknown name or extension and a traversal are 404, never another file of the design root."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        status, _, body = ask(port, path)
    assert status == 404
    assert body == b""


def test_the_pages_the_host_writes_itself_carry_no_inline_style(tmp_path: Path) -> None:
    """The offline notice and a failure page link `/host.css`; neither carries `<style>` nor `style=`."""
    root = scratch_root(tmp_path, stale=True)
    with stub_v1() as (v1, _), serving(root, TM_DESIGN_V1_URL=v1, TM_DESIGN_REBUILD="off") as port:
        _, _, offline = ask(port, "/offline.html")
        status, _, failure = ask(port, "/", cookie=f"tm_v1_session={ACCEPTED}")
    assert status == 503
    for page in (offline, failure):
        assert_no_inline_code(page)
        assert b'<link rel="stylesheet" href="/host.css">' in page


def test_the_shell_document_and_the_base_layer_need_no_inline_allowance() -> None:
    """The source document names every script as a file, and no stylesheet inlines a typeface as `data:`."""
    document = (DESIGN / "index.html").read_bytes()
    assert INLINE_SCRIPT.search(re.sub(rb"<!--.*?-->", b"", document, flags=re.S)) is None
    assert b"data:" not in (DESIGN / "src" / "styles" / "base.css").read_bytes()


def test_every_response_carries_the_security_headers(tmp_path: Path) -> None:
    """The sign-in page, a 401, a 404, a boot file and the document all answer nosniff, HSTS and the policy."""
    with (
        stub_v1() as (v1, _),
        serving(scratch_root(tmp_path, stale=False), TM_DESIGN_V1_URL=v1) as port,
    ):
        answers = [
            ask(port, "/"),
            ask(port, "/vite/entry.js"),
            ask(port, "/boot/nothing.js"),
            ask(port, "/boot/appearance.js"),
            ask(port, "/", cookie=f"tm_v1_session={ACCEPTED}"),
        ]
    for status, headers, _ in answers:
        for name, value in {**SECURITY_HEADERS, "Content-Security-Policy": CONTENT_SECURITY_POLICY}.items():
            assert headers.get(name.lower()) == value, (status, name)
