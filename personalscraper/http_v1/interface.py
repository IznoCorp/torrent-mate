"""The interface v1's own web process serves, behind the session.

The folder is a published application build (``scripts/publish-interface.py``). PUBLIC is a closed
list (:data:`PUBLIC_FILES` and the two pages worded by language): the sign-in page and what it
needs, the fonts, the icons, the manifest, the worker, the build's identity and the offline notice.
Everything else — the document and the bundles — needs a live v1 session: a page asked without one
answers the sign-in page, a file ``401``.

The pages before the session are written by the build (``webui/gate_pages.py``, the design host's
own builder); this module only picks one by environment, language and reason and sets the place it
returns to. The build holds what names the application once per environment — the pages, the
manifest, the icons and the document — and the process serves its own.

AN ADDRESS THE INTERFACE DOES NOT SERVE is not found and redirects nowhere, the former
application's included; the build lists the ones it does (``addresses.json``, from the
application's own address table). Signed in, the answer is still the application, which draws its
not-found page with a link home — an installed application has no address bar to leave by. Signed
out it is the sign-in page, returning home. Nothing under ``/api`` is answered here.

THE DOCUMENT PUBLISHES WHAT IS SERVED: the branch and commit the deploy stamped, for the
application's version block (:mod:`~personalscraper.http_v1.served_identity`). Only a live
session is given the document, and so the identity.

THE SIGN-IN ADDRESS is never not found: signed out it is the sign-in page, since a page of the
former application reloads there when it loses its session; signed in it goes to the root.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from fastapi import FastAPI, Request, Response

from personalscraper.app.accounts.sessions import SessionService
from personalscraper.http_v1.served_identity import identity_element, publish_identity
from personalscraper.http_v1.session_cookie import session_token

#: The files a visitor with no session is given, by address: the folder's file behind each, the
#: ``{environment}`` in it being the process's.
PUBLIC_FILES: Final[Mapping[str, str]] = {
    "/boot/appearance.js": "boot/appearance.js",
    "/boot/service-worker-register.js": "boot/service-worker-register.js",
    "/boot/login-startup.js": "boot/login-startup.js",
    "/boot/sign-in.js": "boot/sign-in.js",
    "/boot/doors.js": "boot/doors.js",
    "/fonts/geist-variable.woff2": "fonts/geist-variable.woff2",
    "/login.css": "gate/login.css",
    "/host.css": "gate/host.css",
    "/sw.js": "sw.js",
    "/build.json": "build.json",
    "/favicon.svg": "gate/{environment}/icons/favicon.svg",
    "/apple-touch-icon.png": "gate/{environment}/icons/apple-touch-icon.png",
    "/pwa-192.png": "gate/{environment}/icons/pwa-192.png",
    "/pwa-512.png": "gate/{environment}/icons/pwa-512.png",
    "/maskable-192.png": "gate/{environment}/icons/maskable-192.png",
    "/maskable-512.png": "gate/{environment}/icons/maskable-512.png",
}

#: The public pages worded in the browser's language, by address.
_WORDED: Final[frozenset[str]] = frozenset({"/manifest.webmanifest", "/offline.html"})

#: The addresses that name files, never pages: a missing one is not found, never the document.
_FILE_PREFIXES: Final = ("/assets/", "/boot/", "/fonts/", "/gate/", "/vite/")

#: The bundles carry their content's hash in their name: the same name is the same bytes for good.
_HASHED_PREFIX: Final = "/vite/"
_FOR_GOOD: Final = "private, max-age=31536000, immutable"
_NEVER: Final = "no-store"

_CONTENT_TYPES: Final[Mapping[str, str]] = {
    ".css": "text/css",
    ".html": "text/html",
    ".js": "text/javascript",
    ".json": "application/json",
    ".map": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json",
    ".woff2": "font/woff2",
}

#: The refusal code of a cookie no live session answers to.
_SESSION_GONE: Final = "auth.required"
#: The refusal code of a cookie whose account an Admin cut since.
_ACCESS_CUT: Final = "auth.access_disabled"

#: The query parameters the sign-in page itself writes: never part of the place asked.
_OWN_PARAMS: Final[frozenset[str]] = frozenset({"refus", "why", "next"})
_MAX_RETURN: Final = 2048


def request_language(header: str | None, *, languages: tuple[str, ...] = ("fr", "en"), default: str = "en") -> str:
    """The first language the interface speaks, in the browser's order of preference.

    The design host picks it the same way (``webui/serve.py``); a test holds the two equal.

    Args:
        header: The request's ``Accept-Language``.
        languages: The languages the build wrote pages for.
        default: The one answered when the browser names none of them.

    Returns:
        The language.
    """
    ranked: list[tuple[float, int, str]] = []
    for position, part in enumerate((header or "").split(",")):
        tag, _, weight = part.strip().partition(";")
        quality = 1.0
        if weight.strip().startswith("q="):
            try:
                quality = float(weight.strip()[2:])
            except ValueError:
                quality = 0.0
        if quality > 0:
            ranked.append((-quality, position, tag.split("-")[0].strip().lower()))
    return next((primary for _, _, primary in sorted(ranked) if primary in languages), default)


def safe_return_path(asked: str | None) -> str:
    """The place a sign-in may send a visitor to: a same-origin path, never another origin.

    Args:
        asked: The address as asked, or anything written into ``next``.

    Returns:
        ``asked`` when it is a same-origin path, ``/`` otherwise.
    """
    if (
        not asked
        or len(asked) > _MAX_RETURN
        or not asked.startswith("/")
        or asked.startswith("//")
        or "\\" in asked
        or any(ord(char) <= 0x20 or ord(char) == 0x7F for char in asked)
    ):
        return "/"
    return asked


def return_target(asked: str) -> str:
    """The place to return to, from the address the sign-in page was asked at.

    Args:
        asked: The request's raw path and query.

    Returns:
        The ``next`` the page wrote after a refusal when there is one, else the address itself
        minus the page's own parameters, both through :func:`safe_return_path`.
    """
    try:
        parts = urlsplit(asked)
    except ValueError:
        # Read as a network location with a broken host (``//[x``): no place at all.
        return "/"
    params = parse_qsl(parts.query, keep_blank_values=True)
    for name, value in params:
        if name == "next":
            return safe_return_path(value)
    kept = urlencode([(name, value) for name, value in params if name not in _OWN_PARAMS])
    return safe_return_path(parts.path + (f"?{kept}" if kept else ""))


class Interface:
    """One published application build, answered to requests."""

    def __init__(self, folder: Path, sessions: SessionService, environment: str, commit: str = "dev") -> None:
        """Read what the build says of itself.

        Args:
            folder: The published build.
            sessions: v1's session service, which says whether a cookie is a live session.
            environment: The process's environment, whose application it serves.
            commit: The stamp the process booted with, published in the document.

        Raises:
            FileNotFoundError: The folder is no published build, or holds nothing for the
                environment.
        """
        self._folder = folder.resolve()
        self._sessions = sessions
        for name in ("index.html", "gate/gate.json", "addresses.json"):
            if not (self._folder / name).is_file():
                raise FileNotFoundError(f"{folder} is no published interface: {name} is missing")
        gate = json.loads((self._folder / "gate" / "gate.json").read_text(encoding="utf-8"))
        if environment not in gate.get("environments", []):
            raise FileNotFoundError(f"{folder} is no published interface: nothing written for {environment}")
        self._environment = environment
        self._identity = identity_element(commit, environment)
        self._own = f"gate/{environment}"
        self._document = f"{self._own}/index.html"
        self._languages: tuple[str, ...] = tuple(gate["languages"])
        self._default_language: str = gate["default"]
        self._reasons: dict[str, str] = gate["reasons"]
        addresses = json.loads((self._folder / "addresses.json").read_text(encoding="utf-8"))
        self._sign_in: str = addresses["signIn"]
        self._addresses = [
            [segment for segment in pattern.split("/") if segment]
            for pattern in (*addresses["pages"], *addresses["screens"])
        ]

    def _serves(self, path: str) -> bool:
        """Whether the application serves a page at an address.

        Args:
            path: The address's path, still percent-encoded, so an encoded slash stays inside
                its segment as the application's router reads it.

        Returns:
            True when a page or a screen is declared there; ``$segment`` stands for any one,
            a dot segment excepted.
        """
        asked = [unquote(segment) for segment in path.split("/") if segment]
        # A browser resolves ``.`` and ``..``, encoded or not, before it asks: what would match
        # here is not where it would go.
        if "." in asked or ".." in asked:
            return False
        return any(
            len(declared) == len(asked)
            and all(step.startswith("$") or step == found for step, found in zip(declared, asked, strict=True))
            for declared in self._addresses
        )

    def _language(self, request: Request) -> str:
        """The language the request's browser asks for.

        Args:
            request: The request.

        Returns:
            One of the build's languages.
        """
        return request_language(
            request.headers.get("accept-language"), languages=self._languages, default=self._default_language
        )

    def _inside(self, name: str) -> Path | None:
        """The folder's own file at a path, links followed.

        Args:
            name: The path inside the folder, as asked.

        Returns:
            The file; ``None`` when there is none, when it lies outside the folder, or when the
            file system takes no such name (a NUL byte, a name too long).
        """
        try:
            file = (self._folder / name).resolve()
            return file if file.is_relative_to(self._folder) and file.is_file() else None
        except (OSError, ValueError):
            return None

    def _file(self, name: str, *, status: int = 200, cache: str = _NEVER) -> Response:
        """One file of the folder, or not found.

        Args:
            name: Its path inside the folder.
            status: The status it is answered with.
            cache: The ``Cache-Control`` it is answered with.

        Returns:
            The file; ``404`` when it is absent, of no served kind, or outside the folder.
        """
        file = self._inside(name)
        content_type = None if file is None else _CONTENT_TYPES.get(file.suffix)
        if file is None or content_type is None:
            return Response(status_code=404, headers={"Cache-Control": _NEVER})
        content = file.read_bytes()
        if name == self._document:
            content = publish_identity(content, self._identity)
        return Response(content=content, status_code=status, media_type=content_type, headers={"Cache-Control": cache})

    def _sign_in_page(
        self, request: Request, path: str, query: str, *, status: int, refused_code: str | None
    ) -> Response:
        """The sign-in page a visitor gets, saying why and returning where they were going.

        Args:
            request: The request.
            path: Its raw path, never parsed as a URL: ``//[x`` is a path here.
            query: Its raw query.
            status: The status the page is answered with.
            refused_code: Why the cookie it carried signs nobody in, or None for no cookie.

        Returns:
            The page.
        """
        params = dict(parse_qsl(query, keep_blank_values=True))
        reason = self._reasons.get(params.get("why", ""))
        # After a refused sign-in the attempt's own outcome is what is said: the refusal leaves
        # the dead cookie in place, whose reason would hide it.
        if "refus" not in params:
            reason = self._reasons.get(refused_code or "") or reason
        variant = f"-{reason}" if reason else "-refused" if "refus" in params else ""
        page = self._file(f"{self._own}/{self._language(request)}/signin{variant}.html", status=status)
        # On the sign-in address the place is the one a page of the former application wrote
        # there (``redirect``); anywhere else it is the address asked.
        if path == self._sign_in:
            place = safe_return_path(params.get("redirect"))
        else:
            place = return_target(f"{path}?{query}" if query else path)
        target = urlsplit(place).path
        # Only an address the interface serves is a place to return to; any other is the home.
        if target == self._sign_in or not self._serves(target):
            place = "/"
        written = f'data-return-to="{html.escape(json.dumps(place), quote=True)}"'.encode()
        body = re.sub(rb'data-return-to="[^"]*"', lambda _match: written, bytes(page.body), count=1)
        return Response(content=body, status_code=status, media_type="text/html", headers={"Cache-Control": _NEVER})

    def answer(self, request: Request) -> Response:
        """Answer one ``GET`` or ``HEAD`` outside ``/api/v1``.

        Args:
            request: The request.

        Returns:
            A public file; to a live session the document or a file; to anyone else the sign-in
            page for a page, ``401`` for a file; ``404`` under ``/api``.
        """
        path: str = request.scope["path"]
        if path in PUBLIC_FILES:
            return self._file(PUBLIC_FILES[path].format(environment=self._environment))
        if path in _WORDED:
            return self._file(f"{self._own}/{self._language(request)}{path}")
        if path == "/api" or path.startswith("/api/"):
            return Response(status_code=404, headers={"Cache-Control": _NEVER})
        token = session_token(request)
        signed_in = token is not None and self._sessions.resolve(token) is not None
        if path == self._sign_in and signed_in:
            return Response(status_code=303, headers={"Location": "/", "Cache-Control": _NEVER})
        name = path.lstrip("/")
        if path.startswith(_FILE_PREFIXES) or self._inside(name) is not None:
            if not signed_in:
                return Response(status_code=401, headers={"Cache-Control": _NEVER})
            # The document asked by its file's name is the same application, under the same name.
            if name == "index.html":
                name = self._document
            return self._file(name, cache=_FOR_GOOD if path.startswith(_HASHED_PREFIX) else _NEVER)
        raw: str = request.scope.get("raw_path", path.encode()).decode("latin-1")
        served = self._serves(raw)
        if signed_in:
            return self._file(self._document, status=200 if served else 404)
        query = request.scope.get("query_string", b"").decode("latin-1")
        return self._sign_in_page(
            request,
            raw,
            query,
            status=401 if served else 404,
            refused_code=None
            if token is None
            else _ACCESS_CUT
            if self._sessions.access_was_cut(token)
            else _SESSION_GONE,
        )


def add_interface(app: FastAPI, folder: Path, sessions: SessionService, environment: str, commit: str = "dev") -> None:
    """Serve a published build on every path v1's mount does not own.

    Registered after the mount, which therefore keeps ``/api/v1``.

    Args:
        app: The parent application, v1 already mounted.
        folder: The published build.
        sessions: v1's session service.
        environment: The process's environment.
        commit: The stamp the process booted with.

    Raises:
        FileNotFoundError: The folder is no published build, or holds nothing for the environment.
    """
    interface = Interface(folder, sessions, environment, commit)

    def serve_interface(request: Request) -> Response:
        """Answer one request of the interface.

        Args:
            request: The request.

        Returns:
            The answer.
        """
        return interface.answer(request)

    app.add_api_route("/{path:path}", serve_interface, methods=["GET", "HEAD"], include_in_schema=False)
