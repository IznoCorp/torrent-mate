#!/usr/bin/env python3
"""A phone that installed v0 shows v1 after one opening, and nothing else moved.

R535 — v0 installed and controlling, v1 served on the same address: one opening
      shows v0's cached page, which is reloaded ONCE into v1's, and no cache of
      v0's is left.
R536 — offline just after that change, the page is v1's offline notice.
R537 — without v0's cache, a newer v1 worker still waits for the reader.

TWO BUILDS, ONE ADDRESS. One server answers v0 and then, on the same origin, v1:
the built worker of the served copy, the offline notice, manifest and icons
production's identity gives (`webui/installable.py`), the sign-in page to a
visitor with no session and the application to one with.

THREE v0s. Two stand-ins that leave what v0's worker leaves — a
`workbox-precache-v2-<scope>` cache answering every navigation — one whose page
reloads itself on the swap, as v0's does (the way to a second reload), one whose
page does nothing (the way to none). And v0's own build, `frontend/dist`, when
the checkout holds one; the run says when it does not, since a runner that never
built v0 reads the stand-ins alone.

WHAT IT DOES NOT SHOW. An installed application on a phone: only a phone says
whether its system treats it as the same one.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import pathlib
import sys
import threading

# The host's folder, one up: the sign-in page and the installed identity are read from it.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import installable
import serve
from common import Journal, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright
from served_copy import SERVED

ROOT = pathlib.Path(__file__).resolve().parents[1]
DESIGN = ROOT / "design"
V0_BUILD = ROOT.parent / "frontend" / "dist"

PHONE = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2,
         "is_mobile": True, "has_touch": True, "locale": "fr-FR"}

TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8",
         ".json": "application/json", ".webmanifest": "application/manifest+json",
         ".png": "image/png", ".svg": "image/svg+xml", ".webp": "image/webp",
         ".woff2": "font/woff2"}

# The cookie that makes this server's v1 serve the application rather than its sign-in page.
SIGNED_IN = "takeover=in"

# How long a second reload is given to happen before « once » is believed.
SETTLE_MS = 3000
BOUND_MS = 20000

STAND_IN_WORKER = b"""\
const CACHE = "workbox-precache-v2-" + self.registration.scope;
self.addEventListener("install", (event) =>
  event.waitUntil(caches.open(CACHE).then((cache) => cache.add("/"))));
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(caches.open(CACHE).then((cache) => cache.match("/"))
    .then((hit) => hit || fetch(event.request)));
});
"""

STAND_IN_PAGE = """\
<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>v0</title></head>
<body><main id="v0-page">v0</main><script>
  const reloads = RELOADS;
  // As v0's page: a swap reloads only a page that already had a worker, never its first claim.
  const controlledAtOpening = Boolean(navigator.serviceWorker.controller);
  navigator.serviceWorker.register("/sw.js").then((registration) => {
    if (!reloads) return;
    let reloading = false;
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (reloading || !controlledAtOpening) return;
      reloading = true;
      location.reload();
    });
    registration.addEventListener("updatefound", () => {
      const arriving = registration.installing;
      arriving.addEventListener("statechange", () => {
        if (arriving.state === "installed") arriving.postMessage({ type: "SKIP_WAITING" });
      });
    });
    registration.update();
  });
</script></body></html>
"""


def words() -> dict:
    """Reads the served words, in French.

    Returns:
        The `server` namespace of `fr.json`.
    """
    return json.loads((DESIGN / "src" / "i18n" / "fr.json").read_text(encoding="utf-8"))["server"]


class Host:
    """One address, serving a v0 and then v1."""

    def __init__(self, v0: str) -> None:
        """Starts on v0, on a port the kernel picks.

        Args:
            v0: Which v0: `reloading`, `silent` or `built`.
        """
        self.v0 = v0
        self.site = "v0"
        # Set to serve a v1 worker whose bytes differ: a newer build's.
        self.newer = False
        host = self

        class Handler(http.server.BaseHTTPRequestHandler):
            """Answers every GET from whichever build the host is on."""

            def do_GET(self) -> None:  # name imposed by BaseHTTPRequestHandler
                """Answers one request."""
                path = self.path.split("?", 1)[0]
                signed_in = SIGNED_IN in (self.headers.get("Cookie") or "")
                status, body, kind = host.answer(path, signed_in)
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:  # name imposed
                """Silences per-request logging."""

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.stopped = False

    def stop(self) -> None:
        """Stops answering: the address now refuses every connection."""
        if self.stopped:
            return
        self.stopped = True
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def answer(self, path: str, signed_in: bool) -> tuple[int, bytes, str]:
        """Says what the build now served answers.

        Args:
            path: The requested path.
            signed_in: Whether the request carries a v1 session.

        Returns:
            The status, the body and its content type.
        """
        if self.site == "v0":
            return self._v0(path)
        return self._v1(path, signed_in)

    def _v0(self, path: str) -> tuple[int, bytes, str]:
        """v0: its worker, its files, its document for any other address.

        Args:
            path: The requested path.

        Returns:
            The status, the body and its content type.
        """
        if path.startswith("/api/"):
            return 401, b"{}", "application/json"
        if self.v0 != "built":
            if path == "/sw.js":
                return 200, STAND_IN_WORKER, "text/javascript"
            page = STAND_IN_PAGE.replace("RELOADS", json.dumps(self.v0 == "reloading"))
            return 200, page.encode(), TYPES[".html"]
        file_ = (V0_BUILD / path.lstrip("/")).resolve()
        if not file_.is_file() or not file_.is_relative_to(V0_BUILD.resolve()):
            file_ = V0_BUILD / "index.html"
        return 200, file_.read_bytes(), TYPES.get(file_.suffix, "application/octet-stream")

    def _v1(self, path: str, signed_in: bool) -> tuple[int, bytes, str]:
        """v1: the public files, then the application to a session, the sign-in page otherwise.

        Args:
            path: The requested path.
            signed_in: Whether the request carries a v1 session.

        Returns:
            The status, the body and its content type.
        """
        if path == "/sw.js":
            worker = (SERVED / "sw.js").read_bytes()
            return 200, worker + (b"\n// a newer build\n" if self.newer else b""), "text/javascript"
        if path == "/build.json":
            return 200, (SERVED / "build.json").read_bytes(), "application/json"
        if path == "/offline.html":
            return 200, installable.offline_page(words, "fr", "prod"), TYPES[".html"]
        if path == "/manifest.webmanifest":
            return 200, installable.manifest(words, "fr", "prod"), TYPES[".webmanifest"]
        icons = installable.icon_files("prod")
        if path in icons:
            file_ = DESIGN / "assets" / icons[path]
            return 200, file_.read_bytes(), TYPES[file_.suffix]
        if path == "/host.css":
            return 200, installable.HOST_PAGES_CSS, "text/css"
        if path == "/login.css":
            return 200, serve.login_styles(), "text/css"
        if path.startswith(("/boot/", "/fonts/")):
            return self._file(DESIGN, path)
        if path.startswith("/api/"):
            return 404, b"{}", "application/json"
        if path.startswith(("/vite/", "/assets/")):
            return self._file(SERVED, path) if signed_in else (401, b"", "text/plain")
        if signed_in:
            return 200, (SERVED / "wrapped.html").read_bytes(), TYPES[".html"]
        return 401, serve.login_page(False, language="fr"), TYPES[".html"]

    def _file(self, root: pathlib.Path, path: str) -> tuple[int, bytes, str]:
        """One file of a folder, or a 404.

        Args:
            root: The folder the path is read under.
            path: The requested path.

        Returns:
            The status, the body and its content type.
        """
        file_ = root / path.lstrip("/")
        if not file_.is_file():
            return 404, b"", "text/plain"
        return 200, file_.read_bytes(), TYPES.get(file_.suffix, "application/octet-stream")


# What tells each document apart: v0's mount node, v1's sign-in sheet, v1's application shell.
WHAT_IS_SHOWN = """()=>{
  if (document.querySelector('#v0-page, #root')) return 'v0';
  if (document.querySelector('link[href="/login.css"]')) return 'v1 sign-in';
  if (document.querySelector('#shell')) return 'v1 application';
  return document.title;
}"""

COUNT_DOCUMENTS = """
  sessionStorage.setItem("takeover-loads",
    String(Number(sessionStorage.getItem("takeover-loads") || 0) + 1));
"""


async def controlled(page) -> None:
    """Waits for the worker to take the page, then loads the page under it.

    ON THE CONTROLLER, which each worker served here takes by `clients.claim()`. A reload asked
    for while the worker is still installing leaves with no worker, the worker claims while the
    navigation is on its way, and the document it brings is never controlled.

    EVERY PREDICATE HANDED TO `wait_for_function` IS SYNCHRONOUS: a promise is truthy before it
    settles, and the wait would end at once (`tests/scripts/test_harness_waits.py`).

    Args:
        page: A page of the application.
    """
    await page.wait_for_function("()=>navigator.serviceWorker.controller !== null", timeout=BOUND_MS)
    await page.reload(wait_until="load")
    await page.wait_for_function("()=>navigator.serviceWorker.controller !== null", timeout=BOUND_MS)


async def takeover(browser, journal, errors, *, v0: str, signed_in: bool) -> None:
    """R535 and R536 — one opening, from this v0, for this visitor.

    Args:
        browser: A launched Playwright browser.
        journal: Where the verdicts go.
        errors: Where page errors are collected.
        v0: Which v0 is installed first.
        signed_in: Whether the visitor holds a v1 session when v1 is served.
    """
    who = f"[{v0} v0, {'signed in' if signed_in else 'signed out'}]"
    host = Host(v0)
    context = await browser.new_context(**PHONE)
    try:
        await context.add_init_script(COUNT_DOCUMENTS)
        page = await context.new_page()
        page.on("pageerror", lambda error: errors.append(f"{who} {error}"))

        await page.goto(host.address, wait_until="load")
        await controlled(page)
        # TWO DOCUMENTS: the first visit and the reload this rule asks for. A v0 that reloaded
        # itself on its first claim would race that reload, and is not what v0 does.
        installed = int(await page.evaluate("()=>sessionStorage.getItem('takeover-loads')"))
        journal.check(f"R535 {who} v0 reloads for an update only, never on its first visit",
                      installed == 2, f"{installed} documents")
        caches_before = await page.evaluate("()=>caches.keys()")
        journal.check(
            f"R535 {who} v0 is installed and controlling, its precache held",
            any(name.startswith("workbox-precache") for name in caches_before),
            str(caches_before))

        if signed_in:
            name, value = SIGNED_IN.split("=")
            await context.add_cookies([{"name": name, "value": value, "url": host.address}])
        host.site = "v1"
        await page.evaluate("()=>sessionStorage.setItem('takeover-loads', '0')")
        # THE ONE OPENING. v0's worker answers it from its cache, and the update check it
        # sets off installs v1's. Only its commit is waited for: v1's worker may replace the page
        # before it has finished loading, which aborts a wait for its `load`.
        await page.reload(wait_until="commit")

        wanted = "v1 application" if signed_in else "v1 sign-in"
        reached = True
        try:
            await page.wait_for_function(f"()=>({WHAT_IS_SHOWN})() === {json.dumps(wanted)}",
                                         timeout=BOUND_MS)
        except Exception:
            reached = False
        await page.wait_for_timeout(SETTLE_MS)
        await page.wait_for_load_state("load")
        shown = await page.evaluate(WHAT_IS_SHOWN)
        journal.check(f"R535 {who} after one opening the page is v1's",
                      reached and shown == wanted, f"shows {shown!r}")
        # TWO DOCUMENTS: the opening, which v0 answers, and the one reload into v1.
        documents = int(await page.evaluate("()=>sessionStorage.getItem('takeover-loads')"))
        journal.check(f"R535 {who} the page reloads once, not twice", documents == 2,
                      f"{documents} documents for one opening")
        left = await page.evaluate("()=>caches.keys()")
        journal.check(f"R535 {who} no cache of v0's is left",
                      not any(name.startswith("workbox-precache") for name in left), str(left))

        if not signed_in:
            host.stop()
            await page.reload(wait_until="load")
            title = await page.title()
            journal.check(f"R536 {who} offline just after, the page is v1's offline notice",
                          title == words()["appOffline"]["title"], f"title {title!r}")
    finally:
        await context.close()
        host.stop()


async def an_update_waits(browser, journal, errors) -> None:
    """R537 — v1 over v1, with no cache of v0's: the newer worker waits.

    Read from the sign-in page, which has no bundle and so asks for no swap.

    Args:
        browser: A launched Playwright browser.
        journal: Where the verdicts go.
        errors: Where page errors are collected.
    """
    host = Host("reloading")
    host.site = "v1"
    context = await browser.new_context(**PHONE)
    try:
        await context.add_init_script(COUNT_DOCUMENTS)
        page = await context.new_page()
        page.on("pageerror", lambda error: errors.append(f"[update] {error}"))
        await page.goto(host.address, wait_until="load")
        await controlled(page)

        host.newer = True
        await page.evaluate("()=>sessionStorage.setItem('takeover-loads', '0')")
        await page.evaluate("""async()=>{
          window.__registration = await navigator.serviceWorker.getRegistration();
          await window.__registration.update();
        }""")
        installed = True
        try:
            await page.wait_for_function("()=>window.__registration.waiting !== null", timeout=BOUND_MS)
        except Exception:
            installed = False
        journal.check("R537 a newer v1 worker installs and waits", installed)
        await page.wait_for_timeout(SETTLE_MS)
        waiting = await page.evaluate("()=>window.__registration.waiting !== null")
        documents = int(await page.evaluate("()=>sessionStorage.getItem('takeover-loads')"))
        journal.check("R537 it is still waiting for the reader, and no page reloaded",
                      waiting and documents == 0, f"waiting={waiting}, {documents} documents")
    finally:
        await context.close()
        host.stop()


async def main() -> None:
    """Runs R535 to R537 over each v0 the checkout can serve."""
    journal = Journal("R535-R537 — v1's worker takes over v0's")
    errors: list[str] = []
    versions = ["reloading", "silent"]
    if (V0_BUILD / "sw.js").is_file():
        versions.append("built")
    else:
        print(f"  v0's own build is absent ({V0_BUILD.relative_to(ROOT.parent)}): "
              "the stand-ins alone are read")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        for v0 in versions:
            await takeover(browser, journal, errors, v0=v0, signed_in=False)
        await takeover(browser, journal, errors, v0=versions[-1], signed_in=True)
        await an_update_waits(browser, journal, errors)
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
