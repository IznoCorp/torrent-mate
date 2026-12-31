"""The served sign-in page offers the application's two doors: Plex first, the password behind its link.

WHAT IT PAYS FOR. The page a visitor meets before a session is the only way in once the application
sits behind one, and a Plex-linked account other than the server's owner has no usable password; in
production the first Admin is created by Plex sign-in alone. The page is built by ``login_page``, the
one builder of the design host and of v1.

WHAT MAKES IT NON-VACUOUS. The page is read as built, and its words are compared with the keys the
application's own gate says (``app/gate.ts``), in both languages.
"""

from __future__ import annotations

import html
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from types import ModuleType

import pytest
from _repo_paths import MAQUETTE

DESIGN = MAQUETTE / "design"
CATALOGUES = {
    language: json.loads((DESIGN / "src" / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
    for language in ("fr", "en")
}
# Every part of the application's Plex block (`app/gate.ts`, `plexBlock` and `pendingBlock`), with its word's key.
DOOR_WORDS = {
    "login/plex-submit": "plex",
    "login/plex-unreachable": "plexUnreachable",
    "login/password-disclosure": "usePassword",
    "login/doors": "doors",
    "login/plex-reopen": "plexReopen",
    "login/plex-cancel": "plexCancel",
}


# Taps the Plex button twice while its start is out, then answers it: what the button says, and what was asked.
PLEX_TWICE = """
const script = process.argv[1];
const made = {};
const element = () => ({
  hidden: true, disabled: false, textContent: '', listeners: {}, dataset: {},
  setAttribute() {}, querySelector() { return element(); },
  addEventListener(name, handler) { this.listeners[name] = handler; },
});
const found = (selector) => (made[selector] = made[selector] || element());
let asked = 0;
let opened = 0;
let answer;
globalThis.window = { open: () => { opened += 1; return { location: {}, close() {} }; } };
globalThis.document = {
  currentScript: { dataset: { refusals: '{"": "refused"}' } },
  querySelector: (selector) =>
    selector === 'script[data-return-to]' ? { dataset: { returnTo: '"/"' } } : found(selector),
};
globalThis.fetch = () => { asked += 1; return new Promise((resolve) => { answer = resolve; }); };
const submit = found('[data-part="login/plex-submit"]');
submit.textContent = 'offered';
submit.dataset.asked = 'asked';
const read = () => ({ words: submit.textContent, disabled: submit.disabled });
(async () => {
  new Function(script)();
  submit.listeners.click();
  submit.listeners.click();
  const waiting = read();
  answer({ ok: false, status: 429, json: () => Promise.resolve({}) });
  await new Promise((settle) => setTimeout(settle, 20));
  console.log(JSON.stringify({ asked, opened, waiting, refused: read() }));
})();
"""


def _serve() -> ModuleType:
    """Loads ``serve.py`` by its location, as ``scripts/csstokens_login.py`` does.

    Returns:
        The module.
    """
    sys.path.insert(0, str(MAQUETTE))
    spec = importlib.util.spec_from_file_location("design_host_serve", MAQUETTE / "serve.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SERVE = _serve()


def element(page: str, part: str) -> str:
    """The opening tag of the element carrying a ``data-part``.

    Args:
        page: The sign-in page.
        part: The part's name.

    Returns:
        The tag.
    """
    found = re.search(rf'<[^>]*data-part="{re.escape(part)}"[^>]*>', page)
    assert found, f"no {part} on the page"
    return found.group(0)


def text_of(page: str, part: str) -> str:
    """The text right after the opening tag of a part.

    Args:
        page: The sign-in page.
        part: The part's name.

    Returns:
        The text, its entities read.
    """
    return html.unescape(page.split(element(page, part), 1)[1].split("<", 1)[0]).strip()


def hidden(tag: str) -> bool:
    """Whether a tag carries the ``hidden`` attribute.

    Args:
        tag: An opening tag.

    Returns:
        True when it does.
    """
    return re.search(r"\shidden\b", tag) is not None


@pytest.mark.parametrize("language", ["fr", "en"])
def test_the_page_says_the_gate_words_for_both_doors(language: str) -> None:
    """Each part of the Plex block says the application's own word, in the visitor's language."""
    page = SERVE.login_page(False, language=language).decode()
    gate = CATALOGUES[language]["screens"]["gate"]
    for part, key in DOOR_WORDS.items():
        assert text_of(page, part) == gate[key], part
    assert gate["plexPending"] in html.unescape(page)


def test_plex_comes_first_and_the_password_waits_behind_its_link() -> None:
    """The Plex block precedes the form, which rests closed; the disclosure names it."""
    page = SERVE.login_page(False).decode()
    assert page.index('data-part="login/plex"') < page.index('id="loginform"')
    assert hidden(element(page, "login/form"))
    assert 'aria-controls="loginform"' in element(page, "login/password-disclosure")
    assert 'aria-expanded="false"' in element(page, "login/password-disclosure")
    for part in ("login/plex-unreachable", "login/plex-refusal", "login/plex-pending"):
        assert hidden(element(page, part)), part


def test_a_refused_password_comes_back_with_the_form_open() -> None:
    """The refusal the form carries is shown: the form is not left closed over it."""
    page = SERVE.login_page(True).decode()
    assert not hidden(element(page, "login/form"))
    assert 'aria-expanded="true"' in element(page, "login/password-disclosure")


def test_the_reason_is_said_before_the_first_door() -> None:
    """A reason inside the closed form would be said to no one."""
    page = SERVE.login_page(False, "reasonExpired").decode()
    assert page.index('data-part="login/reason"') < page.index('data-part="login/plex"')


def test_the_password_field_carries_its_show_button() -> None:
    """The gate's reveal button, drawn with the application's two icons."""
    page = SERVE.login_page(False, language="en").decode()
    button = element(page, "login/password-reveal")
    assert 'aria-pressed="false"' in button
    assert f'aria-label="{CATALOGUES["en"]["screens"]["gate"]["showPassword"]}"' in button
    icons = (DESIGN / "src" / "app" / "icons.ts").read_text(encoding="utf-8")
    drawn = page.split(button, 1)[1].split("</button>", 1)[0]
    assert drawn.count("<svg") == 2
    for path in re.findall(r"<path d=\"[^\"]+\"/>", drawn):
        assert path in icons, path


@pytest.mark.parametrize("language", ["fr", "en"])
def test_every_refusal_of_the_plex_door_has_its_words_on_the_page(language: str) -> None:
    """The script says a refusal by its code, from the catalogue the page was worded with."""
    page = SERVE.login_page(False, language=language).decode()
    tag = re.search(r'<script src="/boot/doors\.js"[^>]*>', page)
    assert tag, "the page names no script for its doors"
    said = json.loads(html.unescape(re.search(r'data-refusals="([^"]*)"', tag.group(0)).group(1)))  # type: ignore[union-attr]
    refusals = CATALOGUES[language]["refusals"]
    codes = (
        "auth.access_disabled",
        "auth.rate_limited",
        "plex.unreachable",
        "plex.server_unreachable",
        "plex.not_configured",
        "plex.token_refused",
        "plex.pin_unknown",
        "plex.pin_expired",
        "request.cross_origin",
        "internal",
    )
    for code in codes:
        word: object = refusals
        for step in code.split("."):
            word = word[step]  # type: ignore[index]
        assert said[code] == word, code
    assert said[""] == CATALOGUES[language]["screens"]["gate"]["invalid"]
    # The code is both doors', and the catalogue's words for it speak of a password: Plex's door has its own.
    assert said["auth.refused"] == CATALOGUES[language]["screens"]["gate"]["plexRefused"]


def test_the_doors_script_calls_public_operations_only() -> None:
    """The public script names the two public Plex operations and no other address of the application."""
    script = (DESIGN / "boot" / "doors.js").read_text(encoding="utf-8")
    called = set(re.findall(r"['\"](/[a-z][^'\"]*)['\"]", script))
    assert called == {"/api/v1/auth/plex/start", "/api/v1/auth/plex"}
    from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
    from personalscraper.app.accounts.rights import Public

    for operation in ("startPlexSignIn", "signInWithPlex"):
        assert isinstance(OPERATION_RIGHTS[operation], Public), operation


# Drives the Plex door of the served page under node: `status` and `code` are what the start answers.
PLEX_DRIVER = """
const script = process.argv[1];
const answered = { status: Number(process.argv[2]), code: process.argv[3] };
const made = {};
const element = () => ({
  hidden: true, textContent: '', type: 'password', listeners: {}, dataset: {},
  setAttribute() {}, querySelector() { return element(); },
  addEventListener(name, handler) { this.listeners[name] = handler; },
});
const found = (selector) => (made[selector] = made[selector] || element());
globalThis.window = { open: () => ({ location: {}, close() {} }) };
globalThis.location = { replace() {} };
globalThis.document = {
  currentScript: { dataset: { refusals: process.argv[4] } },
  querySelector: (selector) =>
    selector === 'script[data-return-to]' ? { dataset: { returnTo: '"/"' } } : found(selector),
};
globalThis.fetch = () => Promise.resolve({
  ok: false, status: answered.status,
  json: () => answered.code ? Promise.resolve({ code: answered.code }) : Promise.reject(new Error('no body')),
});
(async () => {
  new Function(script)();
  found('[data-part="login/plex-submit"]').listeners.click();
  await new Promise((settle) => setTimeout(settle, 20));
  const refusal = found('[data-part="login/plex-refusal"]');
  console.log(JSON.stringify({
    refusal: refusal.hidden ? null : refusal.textContent,
    unreachable: !found('[data-part="login/plex-unreachable"]').hidden,
    password: !found('#loginform').hidden,
  }));
})();
"""


def _tap_plex(status: int, code: str = "") -> dict[str, object]:
    """Tap the served page's Plex button under node, the start answered once.

    Args:
        status: What ``startPlexSignIn`` answers.
        code: The refusal code in its body; none when empty.

    Returns:
        ``refusal``: the refusal line's words, None while hidden; ``unreachable``: whether the « Plex does not
        answer » line shows; ``password``: whether the password form is open.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine — the doors' script cannot be driven here")
    words = {
        "": "Invalid credentials",
        "plex.not_configured": "No Plex server is configured.",
        "plex.unreachable": "Plex does not answer.",
    }
    run = subprocess.run(
        [node, "-e", PLEX_DRIVER, (DESIGN / "boot" / "doors.js").read_text(encoding="utf-8"), str(status), code]
        + [json.dumps(words)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return dict(json.loads(run.stdout))


def test_a_plex_server_that_is_not_configured_is_said_so_on_the_served_page() -> None:
    """Row 741: every 503 of the Plex door read « Plex does not answer », a server never set up included."""
    said = _tap_plex(503, "plex.not_configured")

    assert said == {"refusal": "No Plex server is configured.", "unreachable": False, "password": True}


def test_plex_tv_down_keeps_its_own_line_on_the_served_page() -> None:
    """The page words ``plex.unreachable`` too: said as a refusal, the « Plex does not answer » line never showed.

    ``tests/app_e2e/test_front_door.py::test_plex_not_answering_opens_the_password`` waits for that line.
    """
    assert _tap_plex(503, "plex.unreachable") == {"refusal": None, "unreachable": True, "password": True}


def test_a_503_with_no_code_the_page_words_still_says_plex_does_not_answer() -> None:
    """A proxy's 503, or a code the page carries no words for: the door of last resort opens."""
    assert _tap_plex(503) == {"refusal": None, "unreachable": True, "password": True}
    assert _tap_plex(503, "plex.unknown_later")["unreachable"] is True


def test_the_plex_button_says_it_was_tapped_and_asks_once() -> None:
    """Rehearsal of 2026-12-27: nothing moved while the server was slow, and a second tap asked a second PIN."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine — the doors' script cannot be driven here")
    script = (DESIGN / "boot" / "doors.js").read_text(encoding="utf-8")
    run = subprocess.run([node, "-e", PLEX_TWICE, script], capture_output=True, text=True, timeout=30, check=True)

    assert json.loads(run.stdout) == {
        "asked": 1,
        "opened": 1,
        "waiting": {"words": "asked", "disabled": True},
        "refused": {"words": "offered", "disabled": False},
    }


@pytest.mark.parametrize("language", ["fr", "en"])
def test_the_plex_button_carries_the_words_of_its_wait(language: str) -> None:
    """The script words nothing itself: the page hands it the gate's own words."""
    page = SERVE.login_page(False, language=language).decode()
    word = CATALOGUES[language]["screens"]["gate"]["plexConnecting"]
    assert f'data-asked="{html.escape(word, quote=False)}"' in element(page, "login/plex-submit")
