#!/usr/bin/env python3
"""The frame's ranked list, and the arm that holds it to what is declared.

WHY IT IS A FILE, AND WHY IT IS THIS FILE'S NEIGHBOUR. `check-css-tokens.py` is
the arm that reads the maquette's stylesheets against a declared record, so this
is its subject; its two other arms — `csstokens_login.py`, `csstokens_motion.py`
— live in modules of their own too, one arm per module. Imported by
`check-css-tokens.py` and by nothing else, so it runs wherever that guard runs:
`make check` and CI.

WHAT IT READS. `ui/variants/frame.ts` opens on a ranked list that says « every
rank the frame paints is named here once ». Nothing counted it, and the sentence
was false for ranks a finger meets — the settings save bar at 40, the skip
link at 60. A claim with no arm is a sentence in a file, and this repository has watched that
happen often enough to stop writing it down and start counting it.

HOW IT COUNTS. Every entry of that list is `<rank> <what it is> `<site>`
(<file>)`, where the site is a variant's exported name or a CSS selector. The
arm then reads:

  * every `z-index: <n>` in `design/src/styles/*.css`, with the selector of the
    block that declares it;
  * every `z-<n>` or `z-[<n>]` utility in `design/src/**/*.ts(x)`, with the
    exported name of the variant that carries it;
  * every such utility in the shell's own markup, `design/index.html`, with the
    identity class of the element wearing it.
    THAT ARM IS NOT AN EXTRA. The shell's markup lives in `index.html` because
    the engine captures its containers before React renders — so the frame's own
    header and its install proposal declare their ranks there and nowhere else,
    and both were missing from the list while the list claimed to hold every one.

Comments are stripped from both before anything is read, because the list's own
prose spends `z-47` and `z-index: 41` describing ranks that no longer exist, and
an arm that counted those would report the history as the state.

IT REFUSES BOTH DIRECTIONS. A declaration the list does not name at that rank is
a rank nobody recorded; an entry naming a site nothing declares at that rank any
more is a record that outlived its subject. The second half is the one that
would otherwise rot silently — and it is the half that catches a rank MOVED
rather than added.

WHAT IS NOT A FRAME RANK is named in `LOCAL_DETAILS` below, each with the reason
it is not: a stacking detail local to one box is still a number someone chose,
and « it is only local » is the sentence a real rank would hide behind. It lives
here rather than in the frame's list because that list's claim is about what the
FRAME paints.
"""

import pathlib
import re
import sys

from _repo_paths import DESIGN_SRC

DESIGN = DESIGN_SRC
LIST_FILE = DESIGN / "ui/variants/frame.ts"

# THE SHELL'S OWN MARKUP. `index.html` carries the phone frame, the topbar, the
# drawer and the layer hosts.
SHELL_MARKUP = ("index.html",)

# A CLASS ATTRIBUTE, across the lines it is written over: the shell's are long
# enough to wrap, and a single-line reader would have missed the install
# proposal's rank, which is on the attribute's second line.
CLASS_ATTRIBUTE = re.compile(r'class="([^"]*)"', re.DOTALL)

# ONE LINE OF THE RANKED LIST: the rank at its head, then one or more sites, each
# in backticks with the file that declares it. SEVERAL PER LINE, because four
# things share rank 60 and the list is written one line per RANK — a reader
# comparing two layers looks up a number, not a name.
LINE = re.compile(r"^\s{5}(\d+)\s+\S")
SITE = re.compile(r"`([^`]+)`\s+\(([^)]+)\)")

# WHAT IS NOT A FRAME RANK, and why each one is not. A stacking detail compares
# with its own siblings inside one box and with nothing the frame paints, so the
# frame's list would be lying if it carried them — but « it is only local » is
# exactly the sentence a real rank would hide behind, so they are written down
# here, where the arm reads them, rather than left to be recognised.
LOCAL_DETAILS = {
    ("tableTick", 1): "a table row's tick, over what opens the row and covers it whole",
    ("rowControls", 1): "a row's own controls beside the panel, over the body that answers for the whole row",
    ("stripDot", 1): "the same dot, drawn by its variant, over the stepper's own connector line",
    ("sheetDragBand", 1): "the sheet's drag band over the sheet's own head",
    ("remotePanel", 2): "the remote's short panels over the sheet's drag band, whose height covers their first choice",
    ("sheetGrab", 1): "the side sheet's upright grip over its own content's left padding, on a desktop",
    (
        "::view-transition-group(shell-tab-bar)",
        10,
    ): "the ORDER OF TRANSITION GROUPS, a stacking space of its own that exists for the length of a crossing",
    ("::view-transition-group(leaving-panel)", 20): "the same crossing's other group, ranked above the bar's",
    ("indexBubble", 10): "the landmark said in large, over the list its rail stands beside",
    ("farLoadError", 10): "the notice stuck at the foot of the list, over the rows that pass under it",
    ("viewTabs", 30): "tabs sticky over the body they scroll with",
    (
        "heroImage",
        2,
    ): "the banner's melt, over the arrival cover and the poster, inside the banner's own isolated stacking context",
    (
        '[data-part="hero/background"][data-arrival="faded"]::before',
        1,
    ): "the arrival cover, over a poster `<img>` and under the melt, inside the banner's own isolated stacking context",
    (
        "heroWide",
        1,
    ): "the wide picture, over the poster and its arrival cover, under the melt, inside the banner's own context",
    (
        "heroTitle",
        -10,
    ): "the title's scrim, under its own glyphs and over the melt, inside the hero text's isolated stacking context",
}

# A `z-index` declaration, and the opening of a block, so the selector that
# carries one can be found by walking back to the nearest block that opened.
DECLARED = re.compile(r"\bz-index\s*:\s*(-?\d+)")
OPENS = re.compile(r"^(?!\s*@)(.*?)\s*\{\s*$")

# A `z-` utility, in either spelling Tailwind accepts. `z-auto`, `z-full` and a
# variant-prefixed `md:z-10` are deliberately not read: the first two carry no
# rank, and the third is a rank at one width, which the list does not model and
# which nothing in the maquette declares today.
# A NEGATIVE UTILITY (`-z-10`, `z-[-10]`) is a rank too — under everything —
# and the arm read neither spelling (B-464).
UTILITY = re.compile(r"(?<![\w-])(-?)z-(?:\[(-?\d+)\]|(\d+))(?![\w-])")

EXPORTED = re.compile(r"^export const (\w+)")

# THE HEAD OF A TOP-LEVEL STATEMENT: a line written at the margin that does not
# close one. A rank belongs to the statement that holds it, never to the nearest
# export above it — a local helper under `tabBar` declared its rank AS `tabBar`'s
# (B-463), silently at the same number and naming the wrong site at any other.
STATEMENT_HEAD = re.compile(r"^[^\s})\]]")

# A `<style>` block in the shell's markup, which declares ranks in CSS (B-464).
STYLE_BLOCK = re.compile(r"(<style[^>]*>)(.*?)</style>", re.DOTALL)


def rank_of(hit: re.Match[str]) -> int:
    """The rank a `z-` utility declares, its sign included.

    Args:
        hit: A match of `UTILITY`.

    Returns:
        The rank, negative for `-z-N` and `z-[-N]`.
    """
    rank = int(hit.group(2) or hit.group(3))
    return -rank if hit.group(1) else rank


def site_of(lines: list[str], index: int) -> str:
    """The exported binding a source line belongs to, or an empty string.

    Args:
        lines: The source, comments already blanked.
        index: The line the utility was read on.

    Returns:
        The export's name when the statement holding the line is
        `export const <name>`; an empty string for any other statement.
    """
    for back in range(index, -1, -1):
        if STATEMENT_HEAD.match(lines[back]):
            name = EXPORTED.match(lines[back])
            return name.group(1) if name else ""
    return ""


def css_ranks(text: str, where: str, first_line: int = 1) -> list[tuple[str, int, str]]:
    """Every `z-index` a stylesheet declares, with the selector of its block.

    Args:
        text: The stylesheet, comments included.
        where: The file name findings carry.
        first_line: The line the text starts on in that file.

    Returns:
        `(selector, rank, where:line)` triples.
    """
    lines = without_comments(text, False).split("\n")
    found: list[tuple[str, int, str]] = []
    for number, line in enumerate(lines):
        hit = DECLARED.search(line)
        if hit:
            found.append((selector_of(lines, number), int(hit.group(1)), f"{where}:{number + first_line}"))
    return found


def without_comments(text: str, line_comments: bool) -> str:
    """Blanks a source's comments, keeping every line where it was.

    THE LINES ARE KEPT so a finding can name the one it was read on. Blanking is
    per character rather than per line for the same reason: a declaration
    sharing its line with a trailing comment is still read.

    Args:
        text: The source.
        line_comments: Whether `//` opens a comment, which is true of
            TypeScript and false of CSS.

    Returns:
        The same text with every comment replaced by spaces.
    """
    out = list(text)
    index = 0
    while index < len(text):
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            end = len(text) if end < 0 else end + 2
            for position in range(index, end):
                if out[position] != "\n":
                    out[position] = " "
            index = end
            continue
        if line_comments and text.startswith("//", index):
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            for position in range(index, end):
                out[position] = " "
            index = end
            continue
        index += 1
    return "".join(out)


def recorded(list_file: pathlib.Path | None = None) -> tuple[dict[tuple[str, int], str], list[str]]:
    """Reads the ranked list.

    Args:
        list_file: The file the list is read from; the frame's variants by
            default. A parameter so a test can hand it a list of its own —
            an arm whose readers only ever read the repository is an arm
            nothing can put a known defect in front of.

    Returns:
        The entries as `(site, rank) -> file`, and the findings raised by the
        list itself — a missing list, or the same site recorded twice.
    """
    list_file = LIST_FILE if list_file is None else list_file
    findings: list[str] = []
    if not list_file.exists():
        return {}, [f"{list_file} does not exist — the ranked list is the record."]
    entries: dict[tuple[str, int], str] = {}
    seen: dict[str, int] = {}
    for line in list_file.read_text(encoding="utf-8").split("\n"):
        head = LINE.match(line)
        if not head:
            continue
        rank = int(head.group(1))
        for site, where in SITE.findall(line):
            if site in seen and seen[site] != rank:
                findings.append(f"`{site}` is recorded at {seen[site]} and at {rank}.")
            seen[site] = rank
            entries[(site, rank)] = where

    if not entries:
        findings.append(f"{list_file.name} records no rank — the list's shape has moved.")
    return entries, findings


def selector_of(lines: list[str], index: int) -> str:
    """The selector of the block a line sits in.

    Args:
        lines: The stylesheet, comments already blanked.
        index: The line the declaration was read on.

    Returns:
        The nearest selector above it, or an empty string.
    """
    for back in range(index, -1, -1):
        opens = OPENS.match(lines[back].rstrip())
        if opens and opens.group(1).strip():
            return opens.group(1).strip().split(",")[0].strip()
    return ""


def declared(design: pathlib.Path | None = None) -> list[tuple[str, int, str]]:
    """Every rank the maquette declares, with the site that declares it.

    Args:
        design: The sources' root; the maquette's `src` by default. The shell's
            markup is read from its parent.

    Returns:
        `(site, rank, where)` triples, `where` being the file and line.
    """
    design = DESIGN if design is None else design
    found: list[tuple[str, int, str]] = []
    # `rglob`: `styles/` is a tree, and a sheet one level down paints all the
    # same (B-464).
    for sheet in sorted((design / "styles").rglob("*.css")):
        found += css_ranks(sheet.read_text(encoding="utf-8"), str(sheet.relative_to(design)))
    for source in sorted(design.rglob("*.ts")) + sorted(design.rglob("*.tsx")):
        lines = without_comments(source.read_text(encoding="utf-8"), True).split("\n")
        for number, line in enumerate(lines):
            for hit in UTILITY.finditer(line):
                found.append((site_of(lines, number), rank_of(hit), f"{source.relative_to(design)}:{number + 1}"))
    for name in SHELL_MARKUP:
        markup = design.parent / name
        if not markup.exists():
            continue
        # THE NEWLINES ARE KEPT, and that is not a detail: a comment replaced
        # by one space collapses every line it spanned, and the two findings
        # this arm was written for then named lines 66 and 90 short of where
        # they are. A finding that points at the wrong line costs its reader
        # the search the finding existed to save.
        text = re.sub(
            r"<!--.*?-->",
            lambda hit: "\n" * hit.group(0).count("\n"),
            markup.read_text(encoding="utf-8"),
            flags=re.DOTALL,
        )
        for block in STYLE_BLOCK.finditer(text):
            found += css_ranks(block.group(2), name, text.count("\n", 0, block.start(2)) + 1)
        for attribute in CLASS_ATTRIBUTE.finditer(text):
            classes = attribute.group(1).split()
            for hit in UTILITY.finditer(attribute.group(1)):
                site = f".{classes[0]}" if classes else ""
                # THE LINE OF THE UTILITY, not of the attribute it sits in:
                # a class attribute here wraps over three lines and the rank is
                # rarely on the first.
                line = text.count("\n", 0, attribute.start(1) + hit.start()) + 1
                found.append((site, rank_of(hit), f"{name}:{line}"))
    return found


def disagreements(
    entries: dict[tuple[str, int], str],
    sites: list[tuple[str, int, str]],
    exempt: dict[tuple[str, int], str] | None = None,
) -> list[str]:
    """Where the record and the sources do not say the same thing.

    A FUNCTION OF ITS OWN, and it was not: both halves lived inside the arm,
    which returns one integer for the whole reading. A test could then only
    assert « something was refused » — and two of this arm's own tests passed
    with the half they were written for deleted, because the OTHER half fired
    on the same tree. A verdict that cannot say WHICH reading refused is a
    verdict no mutation can be aimed at.

    Args:
        entries: The ranked list, as `(site, rank) -> file`.
        sites: What the sources declare, as `(site, rank, where)`.
        exempt: The stacking details that are not frame ranks, as
            `(site, rank) -> reason`; `LOCAL_DETAILS` by default, and an empty
            table for a caller reading a tree of its own.

    Returns:
        One finding per disagreement, in reading order.
    """
    exempt = LOCAL_DETAILS if exempt is None else exempt
    findings: list[str] = []
    for site, rank in exempt:
        if (site, rank) in entries:
            findings.append(
                f"`{site}` at {rank} is BOTH a frame rank in the list and a local stacking "
                "detail in the arm's own table. It is one or the other."
            )
    known = {**exempt, **entries}
    for site, rank, where in sites:
        if (site, rank) not in known:
            recorded_rank = next((other for name, other in known if name == site), None)
            if recorded_rank is None:
                findings.append(
                    f"{where} — `{site}` declares {rank} and the ranked list does not "
                    "name it. Every rank the frame paints is named there once, with "
                    "the file that declares it; a stacking detail local to one box "
                    "is named there too, under its own heading."
                )
            else:
                findings.append(
                    f"{where} — `{site}` declares {rank}, the ranked list records "
                    f"{recorded_rank}. A rank moves in the list and in the source in "
                    "one step, or the record is the previous version."
                )
    for (site, rank), where in sorted(known.items()):
        if not any(name == site and other == rank for name, other, _ in sites):
            findings.append(
                f"`{site}` is recorded at {rank} ({where}) and nothing declares it "
                "there any more — a record that outlived its subject is read as "
                "current by the next session."
            )
    return findings


def ranks_arm(
    list_file: pathlib.Path | None = None,
    design: pathlib.Path | None = None,
    exempt: dict[tuple[str, int], str] | None = None,
) -> int:
    """Holds the frame's ranked list to what the maquette declares.

    Args:
        list_file: The file the list is read from; the frame's variants by
            default.
        design: The sources' root; the maquette's `src` by default.
        exempt: The stacking details that are not frame ranks; `LOCAL_DETAILS`
            by default.

    Returns:
        1 when a rank is declared that neither the list nor the exemptions name,
        or named that nothing declares; 0 otherwise.
    """
    entries, findings = recorded(list_file)
    sites = declared(design)
    findings = findings + disagreements(entries, sites, exempt)
    for finding in findings:
        print(f"  {finding}", file=sys.stderr)
    if findings:
        print(
            f"\nranks: {len(findings)} finding(s) — `ui/variants/frame.ts`'s ranked "
            "list is the frame's z-order record, and it is only a record while it "
            "says the same thing as the stylesheets.",
            file=sys.stderr,
        )
        return 1
    print(
        f"ranks: {len(entries)} recorded and {len(LOCAL_DETAILS if exempt is None else exempt)} "
        f"exempt, {len(sites)} declared — the list and the sources say the same thing."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(ranks_arm())
