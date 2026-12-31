"""The sign-in page's two doors: Plex first, the password behind its link.

The application's own gate (`design/src/app/gate.ts`) draws these at run time, from a bundle a
visitor with no session never receives: the served page builds the same parts, under the same
`data-part` names, with the same words (`screens.gate.*`, `refusals.*`) and the same icons
(`app/icons.ts`). Their styles are the `login:doors` region of `design/src/styles/base.css`, and
their behaviour is `design/boot/doors.js`.

A PLEX-LINKED ACCOUNT HAS NO USABLE PASSWORD, the server's owner apart, and in production the
first Admin is created by Plex sign-in alone: without this door the page in front of the
application would let nobody in.

NOTHING IS IMPORTED FROM `serve.py`: it imports this.
"""

from __future__ import annotations

import html
import json
import re

# The refusals the Plex door's two operations answer with: the namespaces of `refusals.*` the
# page words, and the single codes beside them.
REFUSAL_NAMESPACES = ("auth", "plex")
REFUSAL_CODES = ("request.cross_origin", "internal")

# The attributes `svgIcon` (`design/src/lib/markup-text.ts`) draws every icon with.
SVG = (
    '<svg class="{}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
    ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>'
)


def _text(word: str) -> str:
    """Escapes a word for the page, as `v1_door.worded` does: an apostrophe stays as written.

    Args:
        word: The catalogue's word.

    Returns:
        The word, safe as text or in a double-quoted attribute.
    """
    return html.escape(word, quote=False).replace('"', "&quot;")


def icon(source: str, name: str) -> str:
    """The paths of one of the application's icons, read from `app/icons.ts`.

    Args:
        source: The text of `design/src/app/icons.ts`.
        name: The icon's name.

    Returns:
        Its inner markup.

    Raises:
        ValueError: When the file names no such icon.
    """
    found = re.search(rf"\b{name}:\s*'([^']*)'", source)
    if found is None:
        raise ValueError(f"no icon {name} in design/src/app/icons.ts")
    return found.group(1)


def _plex_block(gate: dict[str, str], password_open: bool) -> str:
    """The Plex card, as `gate.ts`'s `plexBlock` and `pendingBlock` build it.

    Args:
        gate: The catalogue's `screens.gate` words.
        password_open: Whether the password form below it is shown.

    Returns:
        The card's markup.

    Raises:
        KeyError: When a word is missing — a page must not be served with a hole where one goes.
    """
    keys = ("plex", "plexConnecting", "plexUnreachable", "plexPending", "plexReopen", "plexCancel")
    said = {key: _text(gate[key]) for key in keys}
    return (
        '<div class="logincard" data-part="login/plex">'
        f'<button type="button" class="loginsubmit" data-part="login/plex-submit"'
        f' data-asked="{said["plexConnecting"]}">{said["plex"]}</button>'
        f'<p class="loginerr" data-part="login/plex-unreachable" hidden>{said["plexUnreachable"]}</p>'
        '<p class="loginerr" data-part="login/plex-refusal" role="status" hidden></p>'
        '<div data-part="login/plex-pending" role="status" hidden>'
        f'<p class="loginsub">{said["plexPending"]}</p>'
        '<a class="loginalt loginaltline" data-part="login/plex-reopen" target="_blank" rel="noopener">'
        f"{said['plexReopen']}</a>"
        f'<button type="button" class="loginalt" data-part="login/plex-cancel">{said["plexCancel"]}</button>'
        "</div>"
        '<button type="button" class="loginalt loginaltline" data-part="login/password-disclosure"'
        f' aria-controls="loginform" aria-expanded="{str(password_open).lower()}">{_text(gate["usePassword"])}</button>'
        f'<p class="loginsub" data-part="login/doors">{_text(gate["doors"])}</p>'
        "</div>"
    )


def _with_reveal(markup: str, gate: dict[str, str], icons: str) -> str:
    """Puts the show/hide button on the password field, as `gate.ts`'s `passwordRevealButton` does.

    Args:
        markup: The sign-in screen.
        gate: The catalogue's `screens.gate` words.
        icons: The text of `design/src/app/icons.ts`.

    Returns:
        The markup, the field wrapped beside its button and named by its label alone.

    Raises:
        ValueError: When the password field is not where the shell puts it.
    """
    button = (
        '<button type="button" class="loginreveal" data-part="login/password-reveal" aria-pressed="false"'
        f' aria-label="{_text(gate["showPassword"])}">'
        f"{SVG.format('loginrevealoff', icon(icons, 'eye'))}{SVG.format('loginrevealon', icon(icons, 'eyeOff'))}"
        "</button>"
    )
    wrapped, found = re.subn(
        r'<span\b([^>]*)>([^<]*)</span>(\s*)(<input\b[^>]*\bname="password"[^>]*?)\s*/?>',
        lambda match: (
            f'<span id="loginpasswordlabel"{match.group(1)}>{match.group(2)}</span>{match.group(3)}'
            f'<div class="loginrevealhost">{match.group(4)} aria-labelledby="loginpasswordlabel" />{button}</div>'
        ),
        markup,
        count=1,
    )
    if found != 1:
        raise ValueError("the sign-in form carries no password field to put the button on")
    return wrapped


def with_doors(
    markup: str, catalogue: dict[str, object], icons: str, *, password_open: bool, reason: str | None = None
) -> str:
    """The sign-in screen with its two doors, and why the session ended above them.

    Args:
        markup: The sign-in screen, as extracted from the shell document.
        catalogue: The interface's resource for the visitor's language.
        icons: The text of `design/src/app/icons.ts`.
        password_open: Whether the password form is shown — it rests closed, save over a refusal
            it carries.
        reason: The sentence saying why the session ended, or None.

    Returns:
        The markup: the reason, the Plex card, then the password form.

    Raises:
        KeyError: When a word is missing from the catalogue.
        ValueError: When the form or its password field is not where the shell puts them.
    """
    gate: dict[str, str] = catalogue["screens"]["gate"]  # type: ignore[index]
    before = _plex_block(gate, password_open)
    if reason is not None:
        before = f'<p class="loginerr" data-part="login/reason" role="status">{html.escape(reason)}</p>' + before
    doored, found = re.subn(
        r'<form\b(?=[^>]*\bid="loginform")',
        lambda match: f"{before}<form{'' if password_open else ' hidden'}",
        _with_reveal(markup, gate, icons),
        count=1,
    )
    if found != 1:
        raise ValueError("the sign-in screen carries no form to put the doors before")
    return doored


def doors_script(catalogue: dict[str, object]) -> str:
    """The doors' script tag, carrying the words of every refusal the Plex door may answer.

    Args:
        catalogue: The interface's resource for the visitor's language.

    Returns:
        The `<script src>` element; the words are JSON by code in one attribute, the empty code
        holding what is said of a refusal with no code of its own.

    Raises:
        KeyError: When a word is missing from the catalogue.
    """
    refusals: dict[str, object] = catalogue["refusals"]  # type: ignore[assignment]
    words: dict[str, str] = {"": catalogue["screens"]["gate"]["invalid"]}  # type: ignore[index]
    for namespace in REFUSAL_NAMESPACES:
        words.update({f"{namespace}.{code}": word for code, word in refusals[namespace].items()})  # type: ignore[attr-defined]
    for code in REFUSAL_CODES:
        node: object = refusals
        for step in code.split("."):
            node = node[step]  # type: ignore[index]
        words[code] = str(node)
    # THE CODE OF A REFUSED SIGN-IN IS BOTH DOORS' and its words speak of a password: nobody typed one at Plex's
    # (`gate.ts`'s `plexRefused`, the same words).
    words["auth.refused"] = catalogue["screens"]["gate"]["plexRefused"]  # type: ignore[index]
    said = html.escape(json.dumps(words, ensure_ascii=False), quote=True)
    return f'<script src="/boot/doors.js" data-refusals="{said}"></script>'
