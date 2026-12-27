"""What every rule script needs, in one place.

Twelve scripts carried a byte-identical `check()`, fourteen their own `BAR`,
and thirty-two the same four lines to open the prototype. That is not a style
question: when the startup screen started covering the frame for as long as the
load it stands for, twenty-eight scripts had to be edited by hand to close that
wait, and a script that had been forgotten would have failed for a reason that
has nothing to do with the rule it carries.

A script still owns its own rules, its own state driving and its own probes.
What it borrows here is the plumbing: how a verdict is printed, how a run ends,
and how the document is opened.

The address model and the boot's history seam joined that plumbing later, for
the same reason and from the same place: one script had read the model and
wrapped the boot's writers, and both are answers to « where is the interface? »
rather than holds about it. A model read in one script is a model the next one
transcribes, and a transcription drifts.
"""

import base64
import json
import os
import pathlib
import re
import sys
from urllib.parse import quote, urlparse

import served_copy

ROOT = pathlib.Path(__file__).resolve().parent.parent

# WHERE THE RULE IS POINTED, AND IT IS TWO VARIABLES BECAUSE IT IS TWO FACTS
# (B-325). This used to be one hard-coded string, so a reader wanting to run a
# rule against ITS OWN build had to rebind a module constant from a wrapper
# outside the tree — the instruction « run it against your head port » could
# not be followed as written, and the independent reader of #567 had to build
# that wrapper.
#
# THE SECOND VARIABLE IS THE HALF THAT MATTERS. `served_copy`'s stamp (B-256)
# answers « is the prototype I am finishing on the prototype I started on? »,
# and it answers it about the directory it was told to read. An override on the
# URL alone would therefore point the rule at one build and certify it against
# ANOTHER — the stamp saying « the copy did not change under this run » about a
# copy the run never opened. That is worse than the obstacle it removes, so a
# URL override without a root override is REFUSED rather than honoured.
#
# A mapping from the port to the root was the other candidate and is not taken:
# it would guess the answer from a number, and a reader serving two builds from
# one port over time would get a silent wrong answer instead of a refusal.
PROTOTYPE_URL_VARIABLE = "TM_PROTOTYPE_URL"
PROTOTYPE = os.environ.get(PROTOTYPE_URL_VARIABLE, "http://127.0.0.1:8899/")

if os.environ.get(PROTOTYPE_URL_VARIABLE) and not os.environ.get(served_copy.ROOT_VARIABLE):
    raise SystemExit(
        f"{PROTOTYPE_URL_VARIABLE} is set and {served_copy.ROOT_VARIABLE} is not — B-325.\n"
        f"  pointed at:  {PROTOTYPE}\n"
        f"  certified against: {served_copy.SERVED}\n"
        "  The served-copy stamp would vouch for a build this run never read.\n"
        f"  Set {served_copy.ROOT_VARIABLE} to the directory that URL serves."
    )


# FROM THIS MACHINE, THE DEPLOYED HOST'S OWN PUBLIC ADDRESS CAN CROSS THE
# ROUTER'S NAT LOOPBACK — a hairpin, and an intermittent one: QUIC and the
# large post-quantum TLS ClientHello both die there, while a small plain TCP
# hello survives, so a rule reading the deployed host can time out on
# `Page.goto` for no reason the deployed build owns. Mapped to 127.0.0.1, the
# request reaches the same certificate and the same build through the local
# Caddy instead, with no router in the path at all — whatever state it is in.
def resolve_deployed_host_locally(host_url):
    """Chrome launch args mapping HOST_URL's hostname to the local Caddy.

    Args:
        host_url: The rule's own HOST constant.

    Returns:
        The `args` list `chromium.launch` accepts.
    """
    return [f"--host-resolver-rules=MAP {urlparse(host_url).hostname} 127.0.0.1"]


# EVERY HARNESS CHROME TAKES THIS, and it is one function rather than one
# constant, because two rules already compose their own launch arguments
# (`resolve_deployed_host_locally`'s mapping) and a helper answering only the
# mock-keychain question would have left them choosing between that earlier
# convention and this one, dropping silently whichever they did not choose.
#
# `--use-mock-keychain` is a genuine Chromium switch, the one its own test
# suites pass for the same reason: an ephemeral profile that still talks to
# the real OS keychain asks it to hold a device-bound session key it will
# never be asked to remove, and a harness launching Chrome hundreds of times
# a run leaves hundreds of such keys behind it, in a keychain group nothing
# else in the group's access class ever prunes. The mock keychain answers
# ephemeral with ephemeral: the key lives in the run's own process and dies
# with it.
#
# THE OTHER FIVE STOP WRITES NOBODY READS (the audit, 2026-10-01): a disk cache
# and a shader cache per profile, component downloads, the first-run setup and
# the background fetches. Each is a write nobody reads back, hundreds of
# launches a run, for a profile thrown away seconds later.
CHROME_SWITCHES = (
    "--use-mock-keychain",
    "--disk-cache-size=1",
    "--disable-gpu-shader-disk-cache",
    "--disable-component-update",
    "--no-first-run",
    "--disable-background-networking",
)


def chrome_launch_args(extra=None):
    """Chrome launch arguments every harness rule's `chromium.launch` takes.

    Args:
        extra: Any per-rule arguments (e.g. `resolve_deployed_host_locally`'s
            host-resolver mapping), appended after `CHROME_SWITCHES`.

    Returns:
        The `args` list `chromium.launch` accepts.
    """
    return [*CHROME_SWITCHES, *(extra or [])]


# AND EVERY PROFILE IS MADE ON THE SCRATCH VOLUME, from this import on: the rule
# starts Playwright after importing this module, and Playwright's driver makes
# each profile under the TMPDIR it inherits. `run.sh` sets the same directory;
# this covers a rule run by hand. Without the volume (CI) nothing moves, and
# this is None.
PROFILES = served_copy.redirect_tmpdir()


# THE BROWSER EVERY RULE LAUNCHES, and on macOS it is not Google's Chrome. The
# mock keychain above was not enough: each launch of Google's SIGNED Chrome
# writes an `unexportable-keys` item into the macOS keychain itself and removes
# it about two seconds later, so a browser a rule closes sooner leaks it
# (measured by the audit, 2026-09-30). Playwright's own Chromium build is not
# Google-signed and was measured leaving none. Linux — CI — keeps Chrome,
# unchanged; the variable overrides both, for a reader who wants the other one
# on purpose.
def browser_channel():
    """The `channel` every harness rule's `chromium.launch` takes.

    Returns:
        `TM_HARNESS_CHANNEL` when set, else `"chromium"` on macOS and
        `"chrome"` everywhere else.
    """
    return os.environ.get("TM_HARNESS_CHANNEL") or ("chromium" if sys.platform == "darwin" else "chrome")


# THE NAME BOTH RULES HOLD THIS UNDER, so a mutation that defeats the mapping
# is read by NAME rather than by a crash: a `Page.goto` timeout proves only
# that something failed, never that the mapping did — the router being
# healthy at the moment a mutation runs answers just as well as the local
# Caddy, and a hold that only watched the page load would stay green over a
# mapping doing nothing at all.
READ_THROUGH_LOCALHOST = "the deployed host is read through 127.0.0.1, never the router"


def read_through_localhost(address):
    """Whether a navigation's own `Response.server_addr()` names the local Caddy.

    Args:
        address: The `dict` `server_addr()` returns (`{"ipAddress": ..., "port":
            ...}`), or `None` when the response carries none.

    Returns:
        `(ok, ip_address)` — `ok` when 127.0.0.1 answered, and the address
        actually read, for the failure message.
    """
    ip_address = (address or {}).get("ipAddress")
    return ip_address == "127.0.0.1", ip_address


BAR = "─" * 62

# WHICH BUILD THIS RULE STARTED AGAINST (B-256). Read once, at import, because
# that is the earliest moment a rule can be said to have begun — a token taken
# later would already have missed a swap that happened while Playwright was
# starting, which is a second of every run.
#
# IT IS READ HERE AND CHECKED IN TWO PLACES: `open_page`, which is where a rule
# first touches the served copy, and `Journal.summary`, which is where it stops.
# NEITHER COVERS EVERYTHING, and the figures are given with the commands that
# produce them because the first version of this comment carried four that were
# already stale on the day it was written — the wave had added four rules:
#
#   ls harness/*.py | grep -v common.py | wc -l            → the rules
#   grep -l "open_page" harness/*.py | wc -l               → open through here
#   grep -l "Journal(" harness/*.py | wc -l                → end through here
#
# The rules that import nothing from this file — `audit2.py`, the one that
# started the incident, among them — are covered by `run.sh`, which reads the
# stamp around EVERY rule it launches. This half exists for the other case: a
# rule run by hand from an editor, which `run.sh` never sees, and which is how
# most of them are run while being written.
STARTED_AGAINST = served_copy.token()

# Beside THIS FILE, never in the current directory — the same reason `audit.py`
# anchors `violations.json`, learned a second time and more expensively.
# Twenty-two captures were written as `screenshot(path="name.png")`, a path
# relative to wherever the caller happened to stand, and every proof in this
# repository is run from the root: 127 `.png` files had piled up there,
# invisible because a blanket `*.png` rule ignores them all. An artifact with a
# floating path is an artifact nobody owns and nobody counts.
SCREENSHOTS = pathlib.Path(__file__).resolve().parent / "__screenshots__"

# THE KEY A FOLLOW IS ADDRESSED BY (K3-G1, the operator's ruling O-1 A): every
# operation that names a follow carries `<provider>:<providerId>` in its path —
# TVDB first for a show, TMDB first for a film — never its title. A rule that
# reaches such an operation by hand reads the key off the seeds, as a server
# reads it off its records, so it is independent of who is signed in and of what
# the page has drawn. The colon travels encoded, as any reserved character.
_FOLLOW_SEEDS = ROOT / "design" / "src" / "mocks" / "seeds"
_SHOW_ORDER = ("tvdb", "tmdb", "imdb")
_FILM_ORDER = ("tmdb", "tvdb", "imdb")


def follow_key(title):
    """The key of one seeded medium, or None when no seed holds that title."""
    for seed in ("follows.json", "incomplete-shows.json"):
        rows = json.loads((_FOLLOW_SEEDS / seed).read_text(encoding="utf-8"))
        medium = next((row for row in rows if row["title"] == title), None)
        if medium is None:
            continue
        for provider in (_FILM_ORDER if medium.get("kind") == "movie" else _SHOW_ORDER):
            held = (medium.get("ids") or {}).get(provider)
            if held is not None and str(held) != "":
                return f"{provider}:{held}"
    return None


# The same rule for a rule that reads a follow off the layer's own answer, in the page.
KEY_OF_JS = """const keyOf = (medium) => {
  const order = medium.kind === 'movie' ? ['tmdb', 'tvdb', 'imdb'] : ['tvdb', 'tmdb', 'imdb'];
  const held = order.find((provider) => medium.ids?.[provider] != null && String(medium.ids[provider]) !== '');
  return held === undefined ? null : held + ':' + medium.ids[held];
};"""


def follow_segment(title):
    """The path segment one seeded medium's key travels in."""
    return quote(follow_key(title), safe="")


def fire_slots(sentence, clock, header, served=None):
    """The sentences a follow's card must not say: « next search at <hour> » for each hour the run drew.

    The hour of a fire is never typed in a rule (row 957): a literal checks one sentence, and the day the fixture's
    fire moves it checks none. The hours are the ones the page draws — those of its cadence header, and the fire the
    status served when the caller read it.

    Args:
        sentence: The catalogue's next-search sentence, with its `{{at}}` placeholder.
        clock: The catalogue's time-of-day template, with `{{hour}}` and `{{minute}}`.
        header: The text of the cadence header the page draws.
        served: The time of day of the fire the status served, as the page words it, or None.

    Returns:
        One sentence per distinct hour, in the order drawn; empty when the header draws no hour and none was served.
    """
    before, rest = clock.split("{{hour}}")
    between, after = rest.split("{{minute}}")
    pattern = re.compile(
        f"(?<!\\d){re.escape(before)}\\d{{1,2}}{re.escape(between)}\\d{{2}}{re.escape(after)}(?!\\d)")
    hours = [match.group(0) for match in pattern.finditer(header)]
    if served:
        hours.append(served)
    return [sentence.replace("{{at}}", hour) for hour in dict.fromkeys(hours)]

# THE DESIGN'S SOURCES, and it is a LIST because the design stopped being one
# file. A rule that greps « the design » must grep all of them.
#
# This exists because of what happened the day the engine left the fragment:
# three rules kept reading `refonte.html` alone and stayed green over evidence
# that had simply moved — 930 image references, five colour references, and the
# whole body of code a fourth rule counts history primitives in. None of them
# failed. A hold that greps a file which no longer holds its subject reports
# « no violation » about nothing at all, and it does so silently, for as long
# as nobody thinks to check.
#
# `index.html` joined the list when the application shell's markup moved there,
# and it contributes nothing to any of those four counts TODAY. That is not a
# reason to leave it out: the list names where the design is WRITTEN, so the
# next `var(--…)` or `assets/…` added to the shell is covered on the day it is
# typed rather than on the day someone notices.
#
# Reading a missing path raises here rather than yielding "": a renamed source
# must break the rule that depends on it, loudly, on the next run.
# L07 WIDENS THIS AGAIN, AND FOR THE THIRD TIME FOR THE SAME REASON. That lot
# moves styling out of the stylesheet and into the components, as utilities. A
# tuple naming three files would then miss every declaration that had moved —
# the identical failure the paragraph above records, one layer down and with
# the evidence moving in the opposite direction. So the component tree is named
# by SHAPE rather than by file: a component added tomorrow is covered on the day
# it is written, which is the only version of this list that stops rotting.
#
# TWO THINGS ARE DELIBERATELY OUT, and neither is an oversight:
#   `src/harness/states/` — the named-state table. It is the HARNESS's fixture,
#       not the product's source, and a rule that read it would measure the
#       instrument rather than the thing measured.
#   `src/i18n/` — the interface's words. They are read through their own
#       guard (`check-i18n-placeholders.py`), and folding French copy into
#       « the design's sources » would make every language rule ambiguous
#       about what it just matched.
_COMPONENT_TREE = ROOT / "design" / "src"
_NOT_THE_DESIGN = _COMPONENT_TREE / "harness" / "states"


def _component_sources():
    """Returns the component tree's files, in a stable order.

    Returns:
        Every `.tsx`, `.ts`, `.css` and `.js` under `design/src`, excluding the
        harness's own fixture and the i18n resources, sorted so two runs
        concatenate the same text in the same order — a rule that counted
        occurrences would otherwise be reproducible only by luck.
    """
    found = []
    for suffix in ("*.tsx", "*.ts", "*.css", "*.js"):
        found.extend(_COMPONENT_TREE.rglob(suffix))
    return sorted(
        path
        for path in found
        if _NOT_THE_DESIGN not in path.parents and "i18n" not in path.relative_to(_COMPONENT_TREE).parts
    )


DESIGN_SOURCES = (ROOT / "design" / "index.html",) + tuple(_component_sources())


# A slash opens a regular expression rather than a division when the last
# significant character before it cannot end an expression.
BEFORE_REGEX = set("(,=:[!&|?{};+-*%^~<>")
WORDS_BEFORE_REGEX = (
    "return",
    "typeof",
    "case",
    "in",
    "of",
    "new",
    "delete",
    "do",
    "else",
    "void",
    "instanceof",
    "yield",
    "await",
)


# THE COMMENT STRIPPER, SHARED. It lived in `bridge.py` and served one rule.
# It is here because a SECOND rule needed it and the reason generalises: since
# L07 widened `DESIGN_SOURCES` onto the component tree, every rule scanning
# that text meets the tree's prose. `palette.py` fell on a comment explaining
# what `var(--spacing-*)` resolves to, reading the sentence as a call — the
# loud version of the same defect that made two holds of a new guard vacuous
# in the same wave. A rule reads CODE; the prose beside it is not evidence.
def without_comments(source):
    """Blanks out the JavaScript comments of a document, and only those.

    A stripper that knows about `//` and `/* */` alone is fail-open on this
    document, and measurably so: the engine carries URLs inside string
    literals (`"https://…"`, whose `//` would blank the rest of the line) and
    quotes inside regular-expression literals (`/[&<>"]/g`, whose `"` would
    open a string state that runs on until the file's next quote). Either
    mistake swallows the real calls that follow, so a rule counting them
    would pass by having lost its evidence rather than by finding none.

    The source is therefore walked as JavaScript: code, line comment, block
    comment, the three string kinds with their escapes, template
    substitutions (`${…}`, whose contents are code again) and regular
    expressions, told apart from division by the last significant character.

    Args:
        source: JavaScript, or a document containing it, as text.

    Returns:
        The same text with every comment character replaced by a space,
        newlines preserved so lines still line up with the original.
    """
    out = []
    i, n = 0, len(source)
    # `previous` is the last significant character of the CODE regions; it is
    # what tells a regular expression from a division.
    previous = ""
    # Brace depth inside the current code region, and the stack of depths
    # suspended by the enclosing `${` substitutions.
    depth, templates = 0, []

    def word_before(position):
        """True when a keyword ends right before `position` (regex context)."""
        prefix = source[:position].rstrip()
        return any(
            prefix.endswith(word)
            and (len(prefix) == len(word) or not (prefix[-len(word) - 1].isalnum() or prefix[-len(word) - 1] in "_$"))
            for word in WORDS_BEFORE_REGEX
        )

    while i < n:
        c = source[i]
        pair = source[i : i + 2]

        if pair == "//":
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue

        if pair == "/*":
            while i < n and source[i : i + 2] != "*/":
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
            continue

        if c in "\"'":
            # A single- or double-quoted string: escapes only, no nesting.
            out.append(c)
            i += 1
            while i < n and source[i] != c:
                if source[i] == "\\" and i + 1 < n:
                    out.append(source[i : i + 2])
                    i += 2
                    continue
                if source[i] == "\n":  # unterminated: do not eat the file
                    break
                out.append(source[i])
                i += 1
            if i < n and source[i] == c:
                out.append(c)
                i += 1
            previous = c
            continue

        if c == "`":
            # A template literal: runs to its closing backtick, except that
            # every `${…}` inside it is code, and is lexed as such.
            out.append(c)
            i += 1
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    out.append(source[i : i + 2])
                    i += 2
                    continue
                if source[i] == "`":
                    out.append("`")
                    i += 1
                    previous = "`"
                    break
                if source[i : i + 2] == "${":
                    out.append("${")
                    i += 2
                    templates.append(depth)
                    depth = 0
                    previous = "{"
                    break
                out.append(source[i])
                i += 1
            continue

        if c == "}" and depth == 0 and templates:
            # Closes a `${…}`: back inside the template literal that opened it.
            out.append("}")
            i += 1
            depth = templates.pop()
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    out.append(source[i : i + 2])
                    i += 2
                    continue
                if source[i] == "`":
                    out.append("`")
                    i += 1
                    previous = "`"
                    break
                if source[i : i + 2] == "${":
                    out.append("${")
                    i += 2
                    templates.append(depth)
                    depth = 0
                    previous = "{"
                    break
                out.append(source[i])
                i += 1
            continue

        if c == "/" and (previous == "" or previous in BEFORE_REGEX or word_before(i)):
            # A regular expression literal: its `/` delimiters, its character
            # classes (where a `/` is literal) and its escapes.
            out.append(c)
            i += 1
            in_class = False
            while i < n and source[i] != "\n":
                if source[i] == "\\" and i + 1 < n:
                    out.append(source[i : i + 2])
                    i += 2
                    continue
                if source[i] == "[":
                    in_class = True
                elif source[i] == "]":
                    in_class = False
                elif source[i] == "/" and not in_class:
                    out.append("/")
                    i += 1
                    break
                out.append(source[i])
                i += 1
            previous = "/"
            continue

        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        out.append(c)
        if not c.isspace():
            previous = c
        i += 1

    return "".join(out)


def design_source():
    """Returns every source the design is written in, concatenated.

    Returns:
        The text of each entry in `DESIGN_SOURCES`, joined by a newline so a
        pattern cannot match across the seam between two files.

    Raises:
        FileNotFoundError: If a declared source no longer exists — the failure
            this helper is built to make loud.
    """
    return "\n".join(path.read_text(encoding="utf-8") for path in DESIGN_SOURCES)


# The phone the design targets. Every measurement is taken here, because a
# geometry read at another width answers a question nobody asked.
# The appearance is PINNED: the document's « systeme » mode follows the
# browser's colour-scheme preference, and a headless browser's preference is
# an accident of its defaults. The rules measure the reference appearance —
# dark — deterministically; a rule that wants to measure the light theme
# passes color_scheme="light" itself.
# A FRENCH BROWSER, the operator's: before sign-in the interface speaks the
# browser's language (OPEN-2 B), and headless Chromium is en-US by default — the
# suite reads the French it always read; `account_language.py` opens the others.
PHONE = {
    "viewport": {"width": 390, "height": 844},
    "device_scale_factor": 2,
    "is_mobile": True,
    "has_touch": True,
    "color_scheme": "dark",
    "locale": "fr-FR",
}


# THE WAITS, NAMED ONCE, EACH AGAINST THE DURATION IT HAS TO OUTLAST.
# `design/src/styles/theme.css` draws four — `--duration-1` 150 ms,
# `--duration-2` 200 ms, `--duration-3` 300 ms, `--duration-4` 450 ms — and
# `styles/base.css` spends them: the panel's entrance and exit are
# `--duration-4`, a surface's own fade is `--duration-3`. A bare number in a
# rule is a number nobody can re-derive the day a duration moves, and it
# outlives the duration it was set against without saying so (B-276). So every
# wait below is named for what it waits for, and each says which duration it is
# set against — which is not the same as « every one outlasts an animation »,
# and that sentence stood here, over a `PANEL_OUT` sitting under the 450 ms
# of `panel-down`, until a reader compared the two. A wait is long enough for
# the QUESTION it is asked after, and no longer.
SETTLED = 500  # a named state asked for: --duration-3 and the mocks' answer
PANEL_IN = 550  # the panel's entrance, --duration-4 plus a frame
PANEL_OUT = 250  # the panel's exit AS THE STORE REPORTS IT, which is the only
# thing any hold asks after it. Not the tree and not the
# pixels: measured, the store closes at +0 ms while the
# sheet's title and its actions are still in the document at
# +900 ms, so a wait that claimed the content had gone would
# be claiming something no reading supports
ACTED = 700  # an action tapped: the mutation, the refetch, the redraw

# THE SERVED TIMES ARE EPOCHS AND THE INTERFACE WORDS THEM (K4b-G3), so a rule
# that asserts a time words it the same way, in the page, from the page's own
# catalogue — never a copy the seed used to carry. The day the mock layer freezes
# names « aujourd'hui » and « hier »; every build the harness reads is frozen.
_SCENARIO = ROOT / "design" / "src" / "mocks" / "scenario.ts"
FROZEN_DAY = re.search(r'FROZEN_CLOCK = "(\d{4}-\d{2}-\d{2})"', _SCENARIO.read_text(encoding="utf-8")).group(1)

# A decision's moment, as `lib/clock.ts`'s `dayStampOf` words it: an in-page
# function of an epoch and the frozen day, for a rule's script to inline.
DAY_STAMP_JS = """const dayStamp = (at, today) => {
  const t = window.__i18n.t.bind(window.__i18n);
  const two = (value) => String(value).padStart(2, '0');
  const instant = new Date(at * 1000);
  const dayOf = (date) => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
  const time = t('surfaces.clock.timeOfDay', {hour: two(instant.getHours()), minute: two(instant.getMinutes())});
  const yesterday = new Date(`${today}T12:00:00Z`);
  yesterday.setDate(yesterday.getDate() - 1);
  if (dayOf(instant) === today) return t('surfaces.clock.today', {time});
  if (dayOf(instant) === dayOf(yesterday)) return t('surfaces.clock.yesterday', {time});
  const day = new Intl.DateTimeFormat(window.__i18n.language, {day: 'numeric', month: 'long'}).format(instant);
  return t('surfaces.clock.stamp', {day, time});
};"""


def journey_id(key):
    """The journey key the mock layer serves on an acquisition's card (K4b-G1).

    `mocks/held-card.ts`'s `journeyIdOf`, in Python: the acquisition's key,
    base64url without padding, behind the layer's mark. The server's is the
    tunnel's id; a rule asking a journey verb asks it by this key, never a title.

    Args:
        key: The acquisition's key, « Silo|S03E07 » or a title.

    Returns:
        The opaque journey key.
    """
    encoded = base64.urlsafe_b64encode(key.encode("utf-8")).decode("ascii").rstrip("=")
    return "tunnel-" + encoded


async def card_body_of(page, key):
    """The selector of a seed card's body, by the address the served card gives it (served-state P2).

    A card carries the ids it serves — its body's `data-panel` is `journey:<journeyId>`,
    `acquisition:<acquisitionId>` or `media:<kind>:<provider>:<id>` — and the harness names its seeds by key
    (« Silo|S03 »): the address is read off the served card that key names, never composed here.

    Args:
        page: The page, the prototype loaded.
        key: The seed's acquisition key, or its title.

    Returns:
        The CSS selector of the card's body; one that matches nothing where no served card has that key.
    """
    address = await page.evaluate("(k)=>window.__cardPanelOf(k)", key)
    return f'[data-part="card/body"][data-panel="{address or "none:" + key}"]'


async def card_of(page, key):
    """The selector of a seed card, by its body's served address — see `card_body_of`.

    Args:
        page: The page, the prototype loaded.
        key: The seed's acquisition key, or its title.

    Returns:
        The CSS selector of the card.
    """
    return f'[data-part="card"]:has({await card_body_of(page, key)})'


def running_lead(words):
    """The words every running rung's line begins with, whatever its duration.

    Args:
        words: The catalogue, `fr.json` parsed.

    Returns:
        The lead of « en cours depuis {{count}} min », before its count.
    """
    return words["surfaces"]["ladder"]["nowSince_other"].split("{{")[0]


# A LAYER'S WAIT READ FROM THE PAGE, NOT TYPED BESIDE IT (B-276). A sheet, a
# scrim, a drawer: what a rule waits for after opening or closing one is its
# drawn transitions ending, and the page knows when that is. So the wait asks
# the document for its running animations — finite ones; a spinner never ends —
# and returns once none is left, whatever the stylesheet draws them at. It
# starts after one frame, so a transition the call just caused is running by
# then, and it gives up at `SETTLE_CEILING_MS`, its answer saying how long it
# waited. A view transition still active counts as moving: before it has
# committed the new page it runs no animation, and `getAnimations()` alone
# answers « still » over a page about to be replaced. The pseudo-class is asked
# inside a `try`: an engine that lacks it throws, and a guard that throws inside
# a frame callback would end the wait never.
SETTLE_CEILING_MS = 5000
SETTLE = """(ceiling)=>new Promise((done)=>{
  const start = performance.now();
  const moving = () => (() => { try { return document.documentElement.matches(':active-view-transition'); } catch (error) { return false; } })()
    || document.getAnimations().some((one) =>
      one.playState === 'running' && one.effect
      && one.effect.getComputedTiming().endTime !== Infinity);
  const look = () => {
    const waited = performance.now() - start;
    if ((waited > 20 && !moving()) || waited > ceiling) return done(waited);
    requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
})"""


async def settle(page):
    """Waits until no finite animation is running in the page.

    Args:
        page: The Playwright page.

    Returns:
        The milliseconds it waited.
    """
    return await page.evaluate(SETTLE, SETTLE_CEILING_MS)


# A NAMED STATE READ ONCE IT SAYS IT HAS ARRIVED, NOT AFTER A NUMBER. A state
# that pushes a screen goes through `startViewTransition` (lib/navigate.ts): the
# route commits inside its callback, so the screen mounts a frame or more after
# `__go` returns, and only then does it ask the cache for what it draws — the
# resolution screen's `/api/v1/decisions/` among them. A fixed wait is a bet on how
# fast a runner is: `attrs.py`'s 420 ms read `acq-resolution-tie` with the screen
# mounted, the transition still active and `/api/v1/decisions/` still in flight
# (measured under a throttled CPU), so it counted 0 candidate posters — the
# fall CI met on two runs of three. The page says itself when that is over: no
# view transition active, no query fetching, no mutation pending, no finite
# animation running. Held for TWO frames in a row, because a query that answers
# notifies its readers on the next task and React draws on the frame after.
# A state that acts on a timer of its own (a tap posed after the draw) arms it through
# `harness/owed.ts`, which counts it in `window.__owedActs`: the page SAYS a timer is
# still owed, and this waits for it. Chromium's reading: WebKit's page dies when
# `getAnimations()` is asked under chained view transitions (`responsive.py`).
READY_CEILING_MS = 5000
READY = """(ceiling)=>new Promise((done)=>{
  const start = performance.now();
  let quiet = 0;
  const busy = () => (() => { try { return document.documentElement.matches(':active-view-transition'); } catch (error) { return false; } })()
    || (window.__queries?.isFetching() ?? 0) > 0
    || (window.__queries?.isMutating() ?? 0) > 0
    || (window.__owedActs ?? 0) > 0
    || document.getAnimations().some((one) => one.playState === 'running' && one.effect
         && one.effect.getComputedTiming().endTime !== Infinity);
  const look = () => {
    const waited = performance.now() - start;
    quiet = busy() ? 0 : quiet + 1;
    if (quiet >= 2 || waited > ceiling) return done(waited);
    requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
})"""


async def ready(page):
    """Waits until the page says the state just asked for has arrived.

    Args:
        page: The Playwright page, a named state just asked for through `__go`.

    Returns:
        The milliseconds it waited — the ceiling's value when it gave up, so a
        reading taken then is read as the late one it is.
    """
    return await page.evaluate(READY, READY_CEILING_MS)


async def screen_arrives(page, key, ceiling=READY_CEILING_MS):
    """Waits until the open screen is the one a tap or a state asked for.

    A screen replaces the one before it frames after the ask, and for those
    frames the PREVIOUS screen is still the open one — so a reading of which
    screen is open, taken after a fixed wait, can name the last case's.
    `ready` cannot say it: nothing is fetching or animating in between.

    Args:
        page: The Playwright page.
        key: The screen's `data-key`; ends with `:` to accept any key of that
            kind (`resolution:`).
        ceiling: The most it waits, in milliseconds.

    Returns:
        True when the screen arrived, False when the ceiling came first — the
        reading taken then names what is open, and the rule says so.
    """
    # Imported here, not at module level: the pytest suite loads this module in
    # CI's `test` job, which has no Playwright (B-684).
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    try:
        await page.wait_for_function(
            """(key) => [...document.querySelectorAll('[data-part="screen"][data-open]')]
                 .some((one) => key.endsWith(':') ? one.dataset.key?.startsWith(key) : one.dataset.key === key)""",
            arg=key,
            timeout=ceiling,
        )
        return True
    except PlaywrightTimeoutError:
        return False


class Journal:
    """Collects the verdicts of one script and decides its exit code.

    A rule that only prints cannot fail, and a script that cannot fail is a
    report nobody is obliged to read — so the count and the failures live
    together, and `summary()` is what ends the process.
    """

    def __init__(self, title):
        self.title = title
        self.executed = 0
        self.failures = []
        print(f"{BAR}\n{title}\n{BAR}")

    def check(self, name, condition, detail=""):
        """Records one executed check and its verdict.

        Args:
            name: What is being held to, phrased as the interface's promise.
            condition: The measurement's verdict.
            detail: What was measured, printed either way — a green line that
                shows its number is what makes a rule readable a year later.
        """
        self.executed += 1
        print(("  PASS" if condition else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))
        if not condition:
            self.failures.append(name)
        return bool(condition)

    def summary(self, errors=()):
        """Prints the run's summary and exits non-zero on any failure.

        Args:
            errors: JS errors collected from the page, which are failures even
                when every rule passed.
        """
        # BEFORE the verdict is printed, never after: a suite that spanned two
        # builds has no verdict to print, and printing one first is exactly the
        # false reading B-256 is about.
        served_copy.assert_unchanged(STARTED_AGAINST, f"finishing {self.title}")
        print()
        print(
            f"{BAR}\n{self.executed} rules EXECUTED — "
            + (
                "no violation"
                if not self.failures
                else f"{len(self.failures)} violation(s): {', '.join(self.failures)}"
            )
        )
        if errors:
            print("JS errors:", list(errors))
        if self.failures or errors:
            raise SystemExit(1)


async def open_page(browser, **kwargs):
    """Opens the prototype in a fresh context, past the startup screen.

    The startup screen covers the frame for as long as the load it stands for
    lasts. Nothing is fetched here, so the wait is closed through the same seam
    the app uses rather than slept out — a sleep would be slower and would still
    be a race.

    Args:
        browser: A launched Playwright browser.
        **kwargs: Context overrides — a user agent, an init script, anything a
            script needs that the phone defaults do not carry.

    Returns:
        The (context, page) pair, on a page that has dismissed the design note.
    """
    served_copy.assert_unchanged(STARTED_AGAINST, "opening the prototype")
    ctx = await browser.new_context(**{**PHONE, **kwargs})
    pg = await ctx.new_page()
    await pg.goto(PROTOTYPE, wait_until="load")
    await pg.evaluate("()=>window.__loadingDone?.()")
    await pg.evaluate("()=>document.querySelector('#toastx')?.click()")
    await pg.wait_for_timeout(250)
    return ctx, pg


# THE DOCUMENT OUT OF THE PHONE FRAME: the switch the desktop layout is read through.
OUT_OF_FRAME = "try{localStorage.setItem('tm-desktop-switch','out-of-the-frame')}catch(e){}"


async def open_desktop(browser, width=1440, height=900):
    """Opens the prototype as a desktop window, out of the phone frame, pointer only.

    A viewport alone is not a desktop: the phone context keeps the frame, the touch and the mobile
    flag, and a rule reading « desktop » through it reads the phone drawn wider. This one sets the
    frame's switch before the document loads, like `desktop_acquisition.py` does.

    Args:
        browser: A launched Playwright browser.
        width: The window's width.
        height: The window's height.

    Returns:
        The (context, page) pair, past the startup screen.
    """
    context, page = await open_page(browser, viewport={"width": width, "height": height}, is_mobile=False,
                                    has_touch=False, device_scale_factor=1)
    await context.add_init_script(OUT_OF_FRAME)
    await page.reload(wait_until="load")
    await page.evaluate("()=>window.__loadingDone?.()")
    await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    await page.wait_for_timeout(250)
    return context, page


async def read_at(page, state, script, argument=None, wait=SETTLED):
    """Asks for a named state, lets it settle, and reads it.

    THE WAIT IS A FLOOR, AND THE PAGE SAYS WHEN IT IS OVER. A state that pushes
    a screen mounts it frames after `__go` returns and only then asks for what
    it draws, so a fixed wait alone is a bet on the runner (`take.py` counted 0
    releases at `SETTLED` on PR #680's CI run). The number is kept as the
    floor, for a state that acts on a timer the page cannot report; `ready`
    then waits for the rest.

    Args:
        page: The Playwright page.
        state: The named state's id, as `window.__go` takes it.
        script: The reading, evaluated once the state has settled.
        argument: What the reading takes, if anything.
        wait: The least the state is let settle — `PANEL_IN` for one opening a panel.

    Returns:
        The reading's answer.
    """
    await page.evaluate("(id)=>window.__go(id)", state)
    await page.wait_for_timeout(wait)
    await ready(page)
    return await page.evaluate(script, argument)


# THE SERVED ROW BEHIND EACH CARD DRAWN, read from the queue's answer in the
# cache: whether the engine stopped it (`blocked`), classified it as a block it
# lifts (`resumes` set on a rung) or closed it (`closure`). A rule that judged
# a block by the strip's colour or by a reason line would pass a block the
# interface drew as moving (maquette-blocked's reading, r4: R209 read
# « waiting + any reason »). The world is the dial's; the key is the card's seed
# key, read off the served card its body names (served-state P2: the card carries
# the ids it serves, never a key), composed as `acquisitionKey` composes it.
SERVED_CARDS = """() => {
  const world = String(window.__store?.read?.().state.scen ?? '') === 'loaded' ? 'loaded' : '';
  const queue = window.__queries?.getQueryData(['/api/v1/acquisition/to-handle', world]) || {};
  const pad = (value) => String(value).padStart(2, '0');
  const keyOf = (row) => row.season == null ? row.title
    : `${row.title}|S${pad(row.season)}${row.episode == null ? '' : 'E' + pad(row.episode)}`;
  const rows = [...(queue.blocked || []), ...(queue.arrivals || []), ...(queue.inFlight || [])];
  return [...document.querySelectorAll('#view [data-region="acquisition/body"] [data-part="card"]')]
    .filter(card => !card.closest('[data-part="section/set-aside"]'))
    .map(card => {
      const key = card.dataset.outage === undefined ? window.__seedKeyOf(card) : undefined;
      const served = rows.filter(row => keyOf(row) === key);
      const rungs = served.flatMap(row => row.ladder || []);
      return {
        key,
        // A TRACKER'S OUTAGE is ONE card, named by its tracker, and the media it
        // holds wait in « En cours » (ruling A of 2026-12-10).
        outage: card.dataset.outage ?? null,
        held: rungs.some(rung => rung.reason === 'tracker_unreachable'),
        served: served.length > 0,
        blocked: rungs.some(rung => rung.state === 'blocked'),
        resumes: rungs.some(rung => rung.resumes != null),
        closure: served.some(row => row.closure != null),
      };
    });
}"""


async def shot(pg, name):
    """Captures the page into the harness's one screenshot directory.

    A capture is a READING AID and never an oracle: two captures of the same
    unmodified file disagree on a third of the states, because skeleton
    shimmer, sheet entrances and image decoding do not settle on a schedule
    that can be waited out. What holds a rendering is `oracle.py`.

    Args:
        pg: The Playwright page to capture.
        name: The capture's name, without an extension, as `<rule>-<what>` so
            that listing the directory says which rule wrote which frame. The
            directory is created here rather than at import time: a rule that
            takes no capture leaves none behind.
    """
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    await pg.screenshot(path=str(SCREENSHOTS / f"{name}.png"))


def scheduler_name(screens, job_id, command):
    """The name Système's Planificateurs list gives a job, as the interface composes it.

    A job is named by its run's command, the words `commandName` (`features/system/compose.ts`)
    gives a run of it: the maintenance action's title, else the job's own name, else the command's;
    the two index jobs, which record one command, add their mode. The command is the one the server
    serves in the job's row, never a table kept here.

    Args:
        screens: `fr.json`'s `screens` namespace, parsed.
        job_id: The job's id (`index-full`...).
        command: The command the job's passes are recorded under.

    Returns:
        The name the row is labelled with.
    """
    system = screens["system"]
    own = system["command"].get(command, command)
    job = system["job"].get(command, own)
    name = screens["maintenance"]["actions"].get(command, {}).get("title", job)
    mode = system["jobMode"].get(job_id)
    return f"{name} · {mode}" if mode else name


# ── the address model ─────────────────────────────────────────────────────
# READ rather than transcribed. The dial list and the
# page table were both written out once, and the dial list had already
# drifted — five names against the model's six — under the very comment that
# forbids a second list. A copy nothing renders drifts in
# silence, so the names come from the declaration, exactly as
# `scripts/check-frontend-boundaries.py` reads them. They live here rather
# than in one rule so that the next rule to need an address reads the model
# too instead of writing a third list.
MODEL = ROOT / "design" / "src" / "lib" / "addresses.ts"
DECLARATION = MODEL.read_text(encoding="utf-8")
DIAL_PARAMETERS = tuple(
    re.findall(r'parameter:\s*"([^"]+)"', DECLARATION) + re.findall(r'PANEL_PARAMETER = "([^"]+)"', DECLARATION)
)
PAGE_PATHS = dict(re.findall(r'^\s{2}(\w+):\s*"(/[^"]*)"', DECLARATION, re.M))
# And the SCREEN routes WITH THE PAGE EACH BELONGS TO, from the same
# declaration and with the same regex `scripts/check-frontend-boundaries.py`
# uses. A `$segment` stands for any one non-empty segment; what fills it is a
# rule's business, the TABLE is the model's. Written out by hand it was a
# copy, and a copy of a table drifts the day a screen is added — silently,
# because a screen no rule opens is a screen no rule contradicts. The PARENT
# is read for the same reason it is declared: what sits under a screen is the
# page it belongs to, and a rule that expected the home page under every one
# of them would agree with the defect § 16 rule 3 names.
SCREEN_PARENTS = dict(re.findall(r'^\s{2}"(/[^"]*)":\s*"(\w+)"', DECLARATION, re.M))
SCREEN_PATHS = tuple(SCREEN_PARENTS)

# THE THREE ADDRESSES THE RULES NAME, derived from the table above rather than
# written beside it. They were literals five lines from the declaration they
# repeat, which is the drift this whole section exists to refuse — the page
# table is read, and then the four addresses read off it by hand. The names
# stay: a rule saying HOME says what it means, where `PAGE_PATHS["acq"]` says
# how it is looked up.
HOME_PAGE = re.search(r'HOME_PAGE = "(\w+)"', DECLARATION).group(1)
HOME = PAGE_PATHS[HOME_PAGE]
LIBRARY = PAGE_PATHS["lib"]

# ── the boot's history seam ───────────────────────────────────────────────
# The boot's own writers run before anything in the document can reach the
# bridge, so a cold load cannot break them the way an in-app gesture does.
# What is left is the history primitives themselves, wrapped before the first
# script of the page runs. And the boot writes FOUR times over the address
# below, not once: the settlement and the guard both travel through
# `replaceState`, the floor beneath the arrival and the arrival entry through
# `pushState`. A seam over `pushState` alone therefore refuses one write and
# says nothing whatever about the others — measured: either `replace` catch
# reverted to a bare call left every hold over it green. FOUR is this
# address's count and not a law: a home arrival needs no floor and writes
# three, a screen address puts its parent down as well and writes five.
BOOT_DIAL = "lens=inc"
BOOT_ADDRESS = f"media?{BOOT_DIAL}"
BOOT_PATH = "/" + BOOT_ADDRESS
# The markers the boot's entries carry, read back off the refused write so a
# hold can say the refusal was the boot's own. They are the ENGINE's data,
# matched here and never authored here.
NAV_MARKER = "nav"
GUARD_MARKER = "garde"  # french-ok: the engine's own history marker, matched not authored


def refuse_one_boot_write(primitive, condition):
    """Composes an init script refusing exactly ONE of the boot's history writes.

    Args:
        primitive: The `History.prototype` method to wrap — `pushState` for
            the arrival entry, `replaceState` for the two before it.
        condition: A JavaScript expression over `url` (the address the call
            carries) and `given` (its state argument), true for the one call
            to refuse.

    Returns:
        The script, installed before the page's first script runs. It refuses
        the FIRST call the condition matches, records the address and the state
        it refused on `window.__refused`, and lets every later call through.
    """
    return """
const native = History.prototype.PRIMITIVE;
let refused = false;
History.prototype.PRIMITIVE = function (...args) {
  const url = String(args[2] ?? "");
  const given = args[0] || {};
  if (!refused && (CONDITION)) {
    refused = true;
    window.__refused = { url: url, state: given };
    throw new Error("refused");
  }
  return native.apply(this, args);
};
""".replace("PRIMITIVE", primitive).replace("CONDITION", condition)


# One seam per boot write, in the order the boot issues them, each with the
# marker its entry carries. The settlement is recognised by the ADDRESS it
# writes, the guard by the marker in its state — it writes no address of its
# own — and each of the two pushes by the address it carries, the floor's and
# the arrival's. What each seam refused is read back against these: a boot that
# stopped writing through the primitive while some later writer still did would
# otherwise read as a swallowed refusal instead of a rotted seam.
# Each seam also carries the ADDRESS its write should have been carrying: the
# boot pushes the FLOOR before the arrival now, so a seam matching « the first
# push » would refuse the floor and a hold naming the arrival would report the
# wrong write as caught.
BOOT_WRITES = (
    ("the arrival address", "replaceState", f'url.includes("{BOOT_ADDRESS}")', NAV_MARKER, BOOT_PATH),
    ("the exit guard", "replaceState", f'given.tm === "{GUARD_MARKER}"', GUARD_MARKER, BOOT_PATH),
    ("the floor beneath the arrival", "pushState", f'url.endsWith("{HOME}")', NAV_MARKER, HOME),
    ("the arrival entry", "pushState", f'url.includes("{BOOT_ADDRESS}")', NAV_MARKER, BOOT_PATH),
)
