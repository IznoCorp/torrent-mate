"""The design host's v1 door: a request is admitted when v1 accepts its session.

The real v1 sign-in is tm-design's only door (the operator, 2026-10-04; round 2
Q1 = A), and the application's code never reaches a visitor v1 has not signed
in. This host keeps its two-step shape — a public sign-in page, then the
document — but the second step asks v1 itself, with the request's own session,
rather than checking a password of its own.

THE COOKIE REACHES THIS HOST because v1 sets it host-only with `Path=/`
(`personalscraper/http_v1/session_cookie.py`), and Caddy serves v1 and this host
under one origin. It is `SameSite=Lax`, so even a navigation ARRIVING from
another site carries it: the door reads the session on the request itself, and
the sign-in page never asks v1 about it again.

THE PAGE SAYS WHY THE SESSION ENDED (the operator, 2026-10-04): v1's refusal
carries a closed code — `auth.required` for a session that is gone, `auth.access_disabled`
for an account an Admin cut, `auth.account_deleted` for one he deleted, `auth.password_reset` for
a password he changed — and the page words it from the interface's resource.
It also RETURNS WHERE THE VISITOR WAS GOING, to the address that was asked and not
to `/`; only a same-origin path is honoured (`safe_return_path`).
"""

from __future__ import annotations

import hashlib
import html
import http.cookies
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import IO

# Where v1 answers, from this host — the loopback, behind the reverse proxy.
V1_URL = os.environ.get("TM_DESIGN_V1_URL", "http://127.0.0.1:8713").rstrip("/")
# v1's session cookie (`personalscraper/http_v1/session_cookie.py`).
V1_COOKIE = "tm_v1_session"
# How long a session v1 accepted is taken as still accepted: one page load asks
# for the document and its bundles at once, and asking v1 for each would be a
# round trip per file. A few seconds only, and positive only: a session ended is
# refused at most this long after, and a refusal is never remembered.
ADMITTED_FOR = 5.0
# How long v1 may take to answer before the host says it does not.
V1_TIMEOUT = 5.0
# The statuses by which v1 says the session is not one.
REFUSED = frozenset({401, 403})

# The refusal codes the sign-in page says in words, and where each one's words
# live in the interface's resource (`server.login.<key>`). Any other code — an
# unknown e-mail, a wrong password — is said nowhere here: it tells nothing.
REASONS = {
    "auth.required": "reasonExpired",
    "auth.access_disabled": "reasonDisabled",
    "auth.account_deleted": "reasonAccountDeleted",
    "auth.password_reset": "reasonPasswordReset",
}
# The query parameters the sign-in page itself writes. They are never part of
# the place a visitor was going.
OWN_PARAMS = frozenset({"refus", "why", "next"})
# The longest address the page will return to: a browser's own limits are far
# above any address the application draws.
MAX_RETURN = 2048
# How much of v1's answer is read: an account is a few hundred bytes.
MAX_BODY = 65536

# Sessions v1 accepted, by a digest of their value, until when. The value
# itself is never kept.
_admitted: dict[str, float] = {}
_admitted_lock = threading.Lock()


class V1Unreachable(RuntimeError):
    """v1 did not answer whether a session holds — never read as a refusal."""


def session_of(cookie_header: str | None) -> str | None:
    """The v1 session value a request's `Cookie` header carries.

    Args:
        cookie_header: The raw header, if any.

    Returns:
        The `tm_v1_session` value, or None when absent, empty or unreadable.
    """
    if not cookie_header:
        return None
    cookies = http.cookies.SimpleCookie()
    try:
        cookies.load(cookie_header)
    except http.cookies.CookieError:
        return None
    found = cookies.get(V1_COOKIE)
    return found.value if found is not None and found.value else None


def ask_v1(token: str) -> tuple[int, dict[str, object]]:
    """Asks v1 whose session a value is.

    Args:
        token: The `tm_v1_session` value.

    Returns:
        v1's status for `/api/v1/auth/me`, and its body: the account, or the
        refusal's problem (empty when the body cannot be read).

    Raises:
        V1Unreachable: When v1 does not answer.
    """
    # Only v1's own cookie is forwarded: the host's other cookies are not v1's.
    request = urllib.request.Request(
        f"{V1_URL}/api/v1/auth/me", headers={"Cookie": f"{V1_COOKIE}={token}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=V1_TIMEOUT) as answer:  # a configured loopback URL
            return answer.status, _body_of(answer)
    except urllib.error.HTTPError as refusal:
        return refusal.code, _body_of(refusal)
    except (urllib.error.URLError, OSError) as down:
        raise V1Unreachable(f"v1 at {V1_URL} did not answer: {down}") from down


def _body_of(answer: IO[bytes]) -> dict[str, object]:
    """Reads an answer's JSON body.

    Args:
        answer: v1's answer, its body not read yet.

    Returns:
        The body, or an empty one when it is not a JSON object or cannot be read.
    """
    try:
        body = json.loads(answer.read(MAX_BODY))
    except (OSError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def status_for(cookie_header: str | None, right: str) -> int:
    """What the host answers for an address one right opens.

    v1 is asked each time: a right moves while the session holds, and what
    `check_session` remembers is the session alone.

    Args:
        cookie_header: The request's raw `Cookie` header.
        right: The right, by its name in the contract.

    Returns:
        200 when the account's role is Admin's or holds the right, 403 when it
        does not, 401 with no session v1 accepts.

    Raises:
        V1Unreachable: When v1 does not answer, or answers neither.
    """
    token = session_of(cookie_header)
    if token is None:
        return 401
    status, account = ask_v1(token)
    if status in REFUSED:
        return 401
    if status != 200:
        raise V1Unreachable(f"v1 at {V1_URL} answered {status} to /api/v1/auth/me")
    role = account.get("role")
    held = role if isinstance(role, dict) else {}
    return 200 if held.get("kind") == "admin" or right in (held.get("rights") or []) else 403


def check_session(cookie_header: str | None) -> tuple[bool, str | None]:
    """Whether v1 accepts the session a request carries, and why not when it does not.

    One question to v1 answers both: the door's verdict and the sign-in page's
    reason.

    Args:
        cookie_header: The request's raw `Cookie` header.

    Returns:
        Whether the session holds (or did, a moment ago), and the refusal code
        v1 gave when it refused — None for no session at all, a session held,
        or a refusal with no code.

    Raises:
        V1Unreachable: When v1 does not answer, or answers neither — a door
            that read an outage as a refusal would send a signed-in person back
            to a sign-in that cannot work, and say nothing about why.
    """
    token = session_of(cookie_header)
    if token is None:
        return False, None
    digest = hashlib.sha256(token.encode()).hexdigest()
    now = time.monotonic()
    with _admitted_lock:
        if _admitted.get(digest, 0.0) > now:
            return True, None
    status, body = ask_v1(token)
    if status in REFUSED:
        code = body.get("code")
        return False, code if isinstance(code, str) else None
    if status != 200:
        raise V1Unreachable(f"v1 at {V1_URL} answered {status} to /api/v1/auth/me")
    with _admitted_lock:
        _admitted[digest] = now + ADMITTED_FOR
    return True, None


def admitted(cookie_header: str | None) -> bool:
    """Whether v1 accepts the session a request carries.

    Args:
        cookie_header: The request's raw `Cookie` header.

    Returns:
        True when v1's `/api/v1/auth/me` answers 200 for the session (or did, a
        moment ago); False when there is none, or v1 refuses it.

    Raises:
        V1Unreachable: When v1 does not answer — see `check_session`.
    """
    return check_session(cookie_header)[0]


def refusal_reason(code: str | None, why: str | None, refused: bool) -> str | None:
    """Why the sign-in page is being shown, as the key of its words.

    A session v1 refused says why by v1's own code; a sign-in v1 just refused
    comes back with that code as `why`. A plain first visit — no session, no
    code — has no reason, and says none. AFTER A REFUSED SIGN-IN THE ATTEMPT'S
    OWN OUTCOME IS WHAT IS SAID: the refusal leaves the dead cookie in place,
    whose reason would hide it.

    Args:
        code: The refusal code `check_session` returned.
        why: The `why` query parameter the page wrote after a refused sign-in.
        refused: Whether the page comes back from a refused sign-in.

    Returns:
        A key under `server.login` — only for a code in `REASONS`, so nothing
        else is ever echoed — or None.
    """
    if refused:
        return REASONS.get(why or "")
    return REASONS.get(code or "") or REASONS.get(why or "")


def safe_return_path(asked: str | None) -> str:
    """The place the page may send a visitor to once v1 opens the session.

    NO OPEN REDIRECT: only a same-origin path — one `/`, then anything — is
    honoured. `//host` and a backslash after the slash are read by a browser as another origin,
    a scheme or a bare host is no path at all, and a control character is a
    header injection waiting for a proxy. Whatever is not a plain path is `/`.

    Args:
        asked: The address as asked: a path and its query, or anything a
            visitor wrote into `next`.

    Returns:
        `asked` when it is a same-origin path, `/` otherwise.
    """
    if (
        not asked
        or len(asked) > MAX_RETURN
        or not asked.startswith("/")
        or asked.startswith("//")
        or "\\" in asked
        or any(ord(char) <= 0x20 or ord(char) == 0x7F for char in asked)
    ):
        return "/"
    return asked


def return_target(request_path: str) -> str:
    """The place to return to, from the address the sign-in page was asked at.

    Args:
        request_path: The request's raw path and query.

    Returns:
        The `next` the page wrote after a refusal when there is one, else the
        address itself minus the page's own parameters — both through
        `safe_return_path`.
    """
    parts = urllib.parse.urlsplit(request_path)
    params = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    for name, value in params:
        if name == "next":
            return safe_return_path(value)
    kept = urllib.parse.urlencode([(name, value) for name, value in params if name not in OWN_PARAMS])
    return safe_return_path(parts.path + (f"?{kept}" if kept else ""))


# The sign-in page's v1 half lives in `design/boot/sign-in.js`, a file like every script of a
# page served under a Content-Security-Policy: the form posts the e-mail and the password to v1
# as declared JSON, and lands on the place that was asked once v1 opens the session — or back
# on the sign-in page, that place kept, when it does not. What differs per visit rides as
# attributes of the script's tag (`sign_in_script`).


def sign_in_script(return_to: str, no_answer: str) -> str:
    """The sign-in page's script tag, carrying the place it returns to.

    Args:
        return_to: Where the visitor was going; passed through `safe_return_path`
            again, since this is the one place it reaches a script.
        no_answer: What the page says when the sign-in request was never answered
            (`screens.gate.noAnswer`), in the visitor's language: an unanswered request
            is not « bad credentials ».

    Returns:
        The `<script src>` element; its place and reasons are JSON in two
        attributes and the sentence is a third, escaped as attribute values.
    """
    place = html.escape(json.dumps(safe_return_path(return_to)), quote=True)
    reasons = html.escape(json.dumps(sorted(REASONS)), quote=True)
    unanswered = html.escape(no_answer, quote=True)
    return (
        f'<script src="/boot/sign-in.js" data-return-to="{place}" data-reasons="{reasons}"'
        f' data-no-answer="{unanswered}"></script>'
    )


def worded(markup: str, catalogue: dict[str, object]) -> str:
    """Words the extracted sign-in screen from one language's catalogue.

    The shell's markup carries its French as the fallback of a page without
    script, and the key of each word beside it: `data-words` for an element's
    text, `data-words-label` for its accessible name. The prototype's boot reads
    the same keys (`src/i18n/index.ts`'s `wordMarkup`); no script of the
    application runs on this page, so the host words it here.

    Args:
        markup: The sign-in screen, as extracted from the shell document.
        catalogue: The interface's resource for the visitor's language.

    Returns:
        The markup in that language.

    Raises:
        KeyError: When a key names no word of the catalogue — a page must not
            be served with a hole where a word goes.
    """

    def word(key: str) -> str:
        node: object = catalogue
        for part in key.split("."):
            if not isinstance(node, dict):
                raise KeyError(key)
            node = node[part]
        if not isinstance(node, str):
            raise KeyError(key)
        # ONLY WHAT THE MARKUP NEEDS: `&`, `<`, `>`, and `"` for the double-quoted
        # `aria-label`. An apostrophe left as written keeps the French screen the
        # prototype's own text, extracted and never retyped (`harness/startup.py`).
        return html.escape(node, quote=False).replace('"', "&quot;")

    texts = re.sub(
        r'(<(\w+)\b[^>]*\bdata-words="([^"]+)"[^>]*>)[^<]*(</\2>)',
        lambda match: f"{match.group(1)}{word(match.group(3))}{match.group(4)}",
        markup,
    )
    return re.sub(
        r'(<[^>]*\bdata-words-label="([^"]+)"[^>]*?\baria-label=")[^"]*(")',
        lambda match: f"{match.group(1)}{word(match.group(2))}{match.group(3)}",
        texts,
    )


def as_v1_form(markup: str, email_label: str) -> str:
    """Turns the extracted sign-in form into v1's: an e-mail, posted by script.

    Args:
        markup: The sign-in screen, as extracted from the shell document.
        email_label: The identifier's label, from the interface's resource.

    Returns:
        The markup with its identifier asked as an e-mail. The field keeps its
        name `username` — the region is the shell's, and the name is what a
        password manager files the e-mail under.

    Raises:
        ValueError: When the identifier field is not where the shell puts it —
            a page left asking for a user name would refuse every e-mail.
    """
    labelled, found = re.subn(
        r'(<label\b[^>]*>\s*<span>)[^<]*(</span>\s*<input\b[^>]*?)type="text"',
        lambda match: f'{match.group(1)}{email_label}{match.group(2)}type="email"',
        markup,
        count=1,
    )
    if found != 1:
        raise ValueError("the sign-in form carries no text identifier field to ask as an e-mail")
    return labelled


def email_label(resource: str) -> str:
    """The identifier's label when it is an e-mail, read from the interface's resource.

    Args:
        resource: The text of one language's `design/src/i18n/<language>.json`.

    Returns:
        `screens.gate.email`.

    Raises:
        KeyError: When the resource does not hold it.
    """
    return str(json.loads(resource)["screens"]["gate"]["email"])


def unreachable_page(texts: dict[str, str], language: str, address: str) -> bytes:
    """Returns the 503 served when the v1 door cannot ask v1.

    A visitor signing in meets it, so its words are the interface's
    (`server.v1Unreachable`), and nothing else is on it: what v1 did, or did
    not, answer names the machine's own address in English, and goes to the
    host's log (`serve.py`). « Réessayer » is a link to the address asked: it
    needs no script, which this page's policy would refuse.

    Args:
        texts: The `server.v1Unreachable` words: `title`, `heading`, `body`, `retry`.
        language: The language `texts` speaks, declared as the page's `lang`.
        address: The path and query the visitor asked for.

    Returns:
        A complete HTML document that names the server that did not answer,
        never the sign-in.
    """
    return (
        f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,interactive-widget=resizes-content">'
        f"<title>{html.escape(texts['title'], quote=False)}</title>"
        '<link rel="stylesheet" href="/host.css"></head><body class="failure">'
        f"<h1>{html.escape(texts['heading'], quote=False)}</h1><p>{html.escape(texts['body'], quote=False)}"
        f'</p><a class="retry" href="{html.escape(safe_return_path(address))}">'
        f"{html.escape(texts['retry'], quote=False)}</a></body></html>"
    ).encode()
