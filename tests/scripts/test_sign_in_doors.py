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
        "auth.refused",
        "auth.access_disabled",
        "auth.rate_limited",
        "plex.unreachable",
        "plex.server_unreachable",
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


def test_the_doors_script_calls_public_operations_only() -> None:
    """The public script names the two public Plex operations and no other address of the application."""
    script = (DESIGN / "boot" / "doors.js").read_text(encoding="utf-8")
    called = set(re.findall(r"['\"](/[a-z][^'\"]*)['\"]", script))
    assert called == {"/api/v1/auth/plex/start", "/api/v1/auth/plex"}
    from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
    from personalscraper.app.accounts.rights import Public

    for operation in ("startPlexSignIn", "signInWithPlex"):
        assert isinstance(OPERATION_RIGHTS[operation], Public), operation
