#!/usr/bin/env python3
"""What makes the served prototype installable.

The manifest, the service worker, the offline page, and the head block the
sign-in gate borrows.

WHY IT IS A FILE OF ITS OWN. It came out of `serve.py`, which sat exactly on
the 800-line soft ceiling after the served identity arrived. The split is on
the SUBJECT and not on the line count, and that is checkable: `serve.py`
answers « what document do I send, and to whom? »; `host_identity.py` answers
« what tree am I sending it from? »; this answers « what does a phone need in
order to keep it? ». Nothing here decides who may see a page.

IT READS THE ENVELOPE, IT DOES NOT RESTATE IT. `design/index.html` is the
document's single source of truth, and the sign-in gate — which sits in front
of that document — must be installable too. So the gate borrows the same head
block by extracting it between markers rather than carrying a copy: a restated
copy is where drift hides, measured twice on the login screen's styles.

THE ONE FRENCH SENTENCE IT SERVES is read from `design/src/i18n/fr.json`, like
every other word this host emits.
"""

from __future__ import annotations

import json

# NOTHING IS IMPORTED FROM `serve.py`, and that is a constraint rather than a
# preference: `serve.py` imports THIS, so a sibling import back would be a
# cycle. What this module needs from the host — where the design root is, and
# how to read the interface's words — arrives as arguments, the same shape
# `host_identity.served_identity(root)` already uses.
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

# THE THREE ENTRY POINTS THE PLATFORM OFFERS AN INSTALLED APPLICATION, and the
# operator's principle behind them (Q4, 2026-08-30): every one is declared,
# unless a written reason says why not. « La meilleure intégration possible. »
#
#   `share_target` — another application shares a title, a note or a link into
#       TorrentMate. All three land on `/add` as `q`, which the add screen
#       already reads: sharing a series name from a browser opens the search
#       with that name in it, and nothing had to be written for it to.
#   `launch_handler` — an installed application reopens the window it already
#       has instead of a second one. « navigate-existing » so a share into a
#       running application navigates it rather than stacking a copy.
#   `handle_links` — the system opens this origin's links in the application.
#
# WHAT IS DELIBERATELY NOT HERE: push notifications. The principle demands a
# written reason, and this is it — a permission prompt with nothing to send
# trains the operator to refuse it, and a browser remembers a refusal far longer
# than this wave. The consumer exists and is named: §18's ratio alert, which is
# L16. Recorded in the register so it is declined rather than forgotten.
#
# EACH ENVIRONMENT INSTALLS AS ITS OWN APPLICATION, and a phone knows one by its
# `id`. v0 declared none, so the browser took « / »: production and the preprod
# declare « / » and the name « TorrentMate », and the phone that had v0 has the
# same application, updated, not a second one beside it. Their icons tell the two
# apart (the preprod's carry a cyan ring).
#
# The design host is a SEPARATE application, and it says so everywhere the system
# reads a name: it once installed as « TM design », an abbreviation nobody
# recognised, over the same icon — two entries nobody could tell apart. Its `id`
# is not « / », so nothing rests on the origin alone to separate them.
#
# The description is the one French sentence of the manifest, so it is
# substituted from the shell's resource rather than written here; `json.dumps`
# re-escapes it to ASCII.
MANIFEST = """{
  "id": "IDENTITY",
  "name": "NAME",
  "short_name": "NAME",
  "description": "DESCRIPTION",
  "lang": "LANGUAGE",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
  "orientation": "portrait",
  "background_color": "#0b0b0d",
  "theme_color": "#0b0b0d",
  "icons": [
    { "src": "/pwa-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any" },
    { "src": "/pwa-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any" },
    { "src": "/maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable" },
    { "src": "/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }
  ],
  "share_target": {
    "action": "/add",
    "method": "GET",
    "params": { "title": "q", "text": "q", "url": "q" }
  },
  "launch_handler": { "client_mode": "navigate-existing" },
  "handle_links": "preferred"
}
"""


class Application(NamedTuple):
    """What one environment installs as.

    Attributes:
        identity: The manifest's `id`.
        name: The name on the home screen, in the manifest and in the head.
        description: The manifest description's key under `server.manifest`.
        offline: The offline page's namespace under `server`.
        icon_suffix: The suffix of the environment's PNG icons in `design/assets`.
        favicon: The environment's SVG icon in `design/assets`.
    """

    identity: str
    name: str
    description: str
    offline: str
    icon_suffix: str
    favicon: str


# By the environment's name (`PERSONALSCRAPER_ENV`). The design host is `dev`'s
# interface, and the default of every function here.
ENVIRONMENTS = {
    "prod": Application("/", "TorrentMate", "appDescription", "appOffline", "", "icon.svg"),
    "staging": Application("/", "TorrentMate", "preprodDescription", "appOffline", "-staging", "icon-staging.svg"),
    "dev": Application(
        "/?app=torrentmate-design", "TorrentMate Design", "description", "offline", "-design", "favicon.svg"
    ),
}

# The PNG paths every environment answers: the manifest and the head name these,
# and only the file behind each differs.
ICONS = ("pwa-192", "pwa-512", "maskable-192", "maskable-512", "apple-touch-icon")

# Where the head and the document write the name, which `named_document` rewrites.
# Safari reads the first and never the manifest.
IOS_NAME = 'name="apple-mobile-web-app-title" content="{}"'
TITLE = "<title>{}</title>"


def icon_files(environment: str = "dev") -> dict[str, str]:
    """Returns the file of `design/assets` each icon path is answered with.

    Args:
        environment: `prod`, `staging` or `dev`.

    Returns:
        The files, by request path.

    Raises:
        KeyError: For any other environment.
    """
    application = ENVIRONMENTS[environment]
    files = {f"/{icon}.png": f"{icon}{application.icon_suffix}.png" for icon in ICONS}
    files["/favicon.svg"] = application.favicon
    return files


def named_document(document: str, environment: str = "dev") -> str:
    """Returns the document, or its head block, naming the environment's application.

    The envelope is written with the design host's name; production and the
    preprod serve the same document under theirs.

    Args:
        document: The envelope, the built document or the head block.
        environment: `prod`, `staging` or `dev`.

    Returns:
        The same text, its home-screen name and its title the environment's.

    Raises:
        KeyError: For any other environment.
        ValueError: When the home-screen name is not where it is written — an
            iPhone would otherwise install production under the design's name.
    """
    written = ENVIRONMENTS["dev"].name
    name = ENVIRONMENTS[environment].name
    if IOS_NAME.format(written) not in document:
        raise ValueError("the home-screen name is not where design/index.html writes it")
    for place in (IOS_NAME, TITLE):
        document = document.replace(place.format(written), place.format(name), 1)
    return document


# THE WORKER IS BUILT, NOT WRITTEN HERE (L11). It used to be a literal in this
# file caching exactly one page — the offline notice — and never the prototype,
# because a caching worker would have served yesterday's copy to someone judging
# today's design. That decision is gone, and the failure it named is gone with
# it rather than merely tolerated: a navigation goes to the NETWORK first and
# falls back to the cache, so a reachable host always serves what it has now.
#
# The source is `design/sw.js` and the build writes `design/dist/sw.js`,
# substituting the bundle names it actually emitted. They carry content hashes,
# so a list restated here would be wrong the moment anything changed — and wrong
# in the silent direction, precaching a file that no longer exists while the one
# that does goes uncached. Same reason `pwa_head` extracts rather than restates.


def worker(design_root: Path) -> bytes:
    """Returns the built service worker.

    Args:
        design_root: The design root, whose `dist/sw.js` the build wrote.

    Returns:
        The worker's bytes.

    Raises:
        FileNotFoundError: When the build has not run. It is NEVER answered
            with an empty body or a stub: a worker that installs and caches
            nothing is indistinguishable from a working one until the network
            goes, which is the only moment anybody would find out.
    """
    return (design_root / "dist" / "sw.js").read_bytes()


def build_identity(design_root: Path) -> bytes:
    """Returns the identity of the build now in `dist/`.

    WHY IT IS NOT UNDER `/api/`. The mock layer replaces `globalThis.fetch`, so
    anything the page asks for under `/api/` is answered by a fixture and never
    reaches this host — a freshness poll there could not fail, whatever the
    server did. The endpoint is `/build.json` for that reason and no other.

    Args:
        design_root: The design root, whose `dist/build.json` the build wrote.

    Returns:
        The identity's bytes.

    Raises:
        FileNotFoundError: When the build has not run.
    """
    return (design_root / "dist" / "build.json").read_bytes()


def manifest(texts: Callable[[], dict], language: str, environment: str = "dev") -> bytes:
    """Returns the web manifest, its one sentence read from the resource.

    Args:
        texts: Reads the interface's words; called per request, never cached.
        language: The language `texts` speaks, declared as the manifest's `lang`.
        environment: `prod`, `staging` or `dev`.

    Returns:
        The manifest's bytes, escaped to ASCII.

    Raises:
        KeyError: For any other environment.
    """
    application = ENVIRONMENTS[environment]
    description = json.dumps(texts()["manifest"][application.description])[1:-1]
    filled = (
        MANIFEST.replace("IDENTITY", application.identity, 1)
        .replace("NAME", application.name)
        .replace("LANGUAGE", language, 1)
    )
    # Last: a sentence is the one value that could hold a placeholder's word.
    return filled.replace("DESCRIPTION", description, 1).encode()


# THE STYLE OF EVERY PAGE THIS HOST WRITES ITSELF — the offline notice and the failure pages —
# served at `/host.css`. A file and not a `<style>` element or a `style=` attribute: the pages are
# served under a Content-Security-Policy without `'unsafe-inline'`. The failure pages are how
# every other break is reported, so their style is a constant here, never read from the build.
HOST_PAGES_CSS = b"""\
body.offline { margin: 0; height: 100vh; display: grid; place-items: center;
  background: #0b0b0d; color: #ededf0; font-family: system-ui, sans-serif;
  text-align: center; padding: 24px; box-sizing: border-box; }
body.offline h1 { font-size: 1.0625rem; margin: 0 0 8px; }
body.offline p { color: #9b9ba4; font-size: 0.875rem; line-height: 1.5; max-width: 30ch; }
body.failure { font: 1rem system-ui; max-width: 44em; margin: 12vh auto; padding: 0 1.5em; }
body.failure pre { white-space: pre-wrap; background: #f6f6f6; padding: 12px; border-radius: 8px; }
body.failure a.retry { display: inline-block; margin-top: 8px; padding: 13px 20px; border-radius: 10px;
  background: #1c1c21; color: #ededf0; text-decoration: none; }
"""


def offline_page(texts: Callable[[], dict], language: str, environment: str = "dev") -> bytes:
    """Returns the one page that exists offline.

    It says what is true — what it stands for lives on a server that cannot be
    reached — rather than showing a stale copy of it.

    Args:
        texts: Reads the interface's words; called per request, never cached.
        language: The language `texts` speaks, declared as the page's `lang`.
        environment: `prod`, `staging` or `dev`.

    Returns:
        A complete HTML document.

    Raises:
        KeyError: For any other environment.
    """
    words = texts()[ENVIRONMENTS[environment].offline]
    return (
        f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,interactive-widget=resizes-content">'
        '<meta name="text-scale" content="scale">'
        f"<title>{words['title']}</title>"
        '<link rel="stylesheet" href="/host.css"></head><body class="offline"><div>'
        f"<h1>{words['heading']}</h1>"
        f"<p>{words['body']}</p></div></body></html>"
    ).encode()


def pwa_head(design_root: Path, environment: str = "dev") -> str:
    """Returns the PWA head block, extracted from the envelope.

    The envelope (`design/index.html`) is the document's single source of
    truth since the host began serving the build; the login gate sits in
    front of that document and must be installable too, so it borrows the
    same block rather than restating it — a restated copy is where drift
    hides (measured twice on the login screen's styles).

    Args:
        design_root: The design root, whose `index.html` is the envelope.
        environment: `prod`, `staging` or `dev`, whose name the block carries.

    Returns:
        The block between the two markers.

    Raises:
        KeyError: For any other environment.
        ValueError: When the markers are missing — the gate must fail loudly
            rather than serve a page that silently lost its installability.
        FileNotFoundError: When the envelope itself is absent.
    """
    source = (design_root / "index.html").read_text()
    start = source.find("pwa:start")
    end = source.find("<!-- pwa:end -->")
    after_comment = source.find("-->", start, end)
    if start < 0 or end < 0 or end < start or after_comment < 0:
        raise ValueError("pwa markers not found in design/index.html")
    return named_document(source[after_comment + 3 : end], environment)
