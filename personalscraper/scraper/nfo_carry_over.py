"""What an NFO already held and its regeneration does not rebuild, carried into the new one.

A rescrape writes a whole new NFO over the previous one. The generator writes what the provider
answered and what it knows of the file: the trailer address the trailers step wrote, the category
the application filed the medium under, the watched state, a film's set, the IMDb rating of an
earlier scrape or an element another tool wrote are in no answer, and were lost (seen on dev,
2026-12-26). THE RULE: A RESCRAPE NEVER REMOVES INFORMATION. What the provider answers refreshes
the value; what it does not answer stays as the previous NFO said it.
"""

import copy
import xml.etree.ElementTree as ET
from pathlib import Path

from personalscraper.logger import get_logger
from personalscraper.scraper.nfo_generator import render_nfo

log = get_logger("scraper.nfo_carry_over")

#: Lists: what the provider answers, then every previous entry it no longer lists.
_LISTS = frozenset({"genre", "tag", "country", "studio", "credits", "director", "thumb", "actor"})

#: Rows told apart by an attribute: a previous row of a key the new NFO says nothing for stays.
_ROW_KEYS = {"uniqueid": "type", "rating": "name"}

#: The value the generator writes for a figure nobody answered.
_BLANK_FIGURES = frozenset({"0", "0.0"})

#: What a provider that only knows the year answers for the day: its first of January.
_YEAR_ONLY = "-01-01"

#: The element describing the NFO itself, not the medium: always the new one's.
_SIGNATURE = "generator"

#: Where the application's own category is written, by the generator as here: after the genres.
_WRITTEN_AFTER = {"category": "genre"}


def _text(element: ET.Element | None) -> str:
    """Return an element's text, stripped.

    Args:
        element: The element, or ``None``.

    Returns:
        Its text; empty when there is none.
    """
    return "" if element is None else (element.text or "").strip()


def _says_something(element: ET.Element) -> bool:
    """Tell whether an element carries information.

    Args:
        element: The element.

    Returns:
        False for an empty element, a figure at zero, or one holding only such elements.
    """
    if len(element):
        return any(_says_something(child) for child in element)
    text = _text(element)
    return text != "" and text not in _BLANK_FIGURES


def _entry(element: ET.Element) -> str:
    """Name an entry of a list: an actor by its name, any other by its text.

    Args:
        element: The entry.

    Returns:
        What two entries saying the same thing share.
    """
    return _text(element.find("name") if element.tag == "actor" else element).casefold()


def _complete(entry: ET.Element, held: ET.Element) -> bool:
    """Carry into an entry the details the previous one held and it does not say: an actor's role, its picture.

    Args:
        entry: The new NFO's entry, changed in place.
        held: The previous NFO's entry of the same name.

    Returns:
        True when a detail was carried.
    """
    carried = False
    for detail in held:
        now = entry.find(detail.tag)
        if not _says_something(detail) or (now is not None and _says_something(now)):
            continue
        if now is not None:
            entry.remove(now)
        entry.append(copy.deepcopy(detail))
        carried = True
    return carried


def _carry_entries(held: list[ET.Element], parent: ET.Element, tag: str) -> bool:
    """Carry the entries of a list the new NFO no longer has, after its own.

    Args:
        held: The entries of the NFO on disk that say something.
        parent: The element holding the new entries.
        tag: The entries' tag.

    Returns:
        True when an entry, or a detail of one, was carried.
    """
    there = {_entry(element): element for element in parent.findall(tag)}
    completed = [_complete(there[_entry(element)], element) for element in held if _entry(element) in there]
    gone = [copy.deepcopy(element) for element in held if _entry(element) not in there]
    if gone:
        _place(parent, gone)
    return bool(gone) or any(completed)


def _ids(root: ET.Element) -> dict[str, str]:
    """Read the provider ids an NFO names.

    Args:
        root: The NFO's root.

    Returns:
        The id under each provider's name.
    """
    return {(row.get("type") or "").lower(): _text(row) for row in root.findall("uniqueid") if _says_something(row)}


def _less_precise(tag: str, now: list[ET.Element], held: list[ET.Element]) -> bool:
    """Tell whether the new date is the year alone where the previous NFO named the day of that year.

    Args:
        tag: The tag.
        now: The new NFO's elements of that tag that say something, never empty.
        held: The previous NFO's, never empty.

    Returns:
        True for ``1995-01-01`` answered over ``1995-09-09``.
    """
    if tag != "premiered":
        return False
    before, after = _text(held[0]), _text(now[0])
    return after.endswith(_YEAR_ONLY) and before[:4] == after[:4] and len(before) == len(after) and before != after


def _same_medium(previous: ET.Element, fresh: ET.Element) -> bool:
    """Tell whether two NFOs can be about one medium.

    Args:
        previous: The root of the NFO on disk.
        fresh: The root of the regenerated one.

    Returns:
        False when they are of two kinds, agree on no provider's id while contradicting one, or name two
        episode numbers.
    """
    if previous.tag != fresh.tag:
        return False
    before, now = _ids(previous), _ids(fresh)
    agree = [now[provider] == value for provider, value in before.items() if provider in now]
    if agree and not any(agree):
        return False
    if fresh.tag != "episodedetails":
        return True
    return all(_text(previous.find(tag)) in ("", _text(fresh.find(tag))) for tag in ("season", "episode"))


def _place(parent: ET.Element, elements: list[ET.Element]) -> None:
    """Insert elements after the last one of their tag, else before the file's own signature.

    Args:
        parent: The element of the regenerated NFO that receives them.
        elements: Copies to insert, all of one tag.
    """
    children = list(parent)
    tags = (elements[0].tag, _WRITTEN_AFTER.get(elements[0].tag))
    beside = [index for index, child in enumerate(children) if child.tag in tags]
    signature = [index for index, child in enumerate(children) if child.tag == _SIGNATURE]
    at = beside[-1] + 1 if beside else signature[0] if signature else len(children)
    for offset, element in enumerate(elements):
        parent.insert(at + offset, element)


def _carry_rows(held: list[ET.Element], parent: ET.Element, tag: str) -> bool:
    """Carry the rows of a keyed list the new NFO says nothing for; one row at most is the default.

    Args:
        held: The rows of the NFO on disk that say something.
        parent: The element holding the new rows.
        tag: The rows' tag.

    Returns:
        True when a row was carried.
    """
    key = _ROW_KEYS[tag]
    there = {row.get(key): row for row in parent.findall(tag)}
    carried: list[ET.Element] = []
    for row in held:
        now = there.get(row.get(key))
        if now is not None and _says_something(now):
            continue
        if now is not None:
            parent.remove(now)
        carried.append(copy.deepcopy(row))
    if not carried:
        return False
    # THE DEFAULT RATING STAYS THE ONE THE READER SAW; the default id is the generator's to name.
    named = [row for row in parent.findall(tag) if row.get("default")]
    asked = [row for row in carried if row.get("default")]
    chosen = next(iter([*asked, *named] if tag == "rating" else [*named, *asked]), None)
    _place(parent, carried)
    for row in [*named, *asked]:
        if row is not chosen:
            del row.attrib["default"]
    return True


def _carry_tag(tag: str, held: list[ET.Element], fresh: ET.Element) -> bool:
    """Carry the previous NFO's elements of one tag, where the new NFO does not say them.

    Args:
        tag: The tag.
        held: The previous NFO's elements of that tag that say something, never empty.
        fresh: The root of the regenerated NFO, changed in place.

    Returns:
        True when something was carried.
    """
    there = fresh.findall(tag)
    if tag == "ratings" and there:
        rows = [row for one in held for row in one.findall("rating") if _says_something(row)]
        return _carry_rows(rows, there[0], "rating")
    if tag in _ROW_KEYS:
        return _carry_rows(held, fresh, tag)
    if tag == "fanart" and there:
        return _carry_entries([row for one in held for row in one.findall("thumb") if _entry(row)], there[0], "thumb")
    saying = [element for element in there if _says_something(element)]
    if saying and _less_precise(tag, saying, held):
        saying = []
    if saying:
        return tag in _LISTS and _carry_entries(held, fresh, tag)
    _place(fresh, [copy.deepcopy(element) for element in held])
    for element in there:
        fresh.remove(element)
    return True


def carry_over(previous: ET.Element, fresh: ET.Element) -> list[str]:
    """Carry into a regenerated NFO what the previous one held and the new one does not say.

    Args:
        previous: The root of the NFO on disk.
        fresh: The root of the regenerated NFO, changed in place.

    Returns:
        The tags something was carried under, sorted. Of an NFO about another medium, the category
        alone: it says where this folder is filed, not what the medium is.
    """
    same = _same_medium(previous, fresh)
    held: dict[str, list[ET.Element]] = {}
    for child in previous:
        if child.tag != _SIGNATURE and (same or child.tag == "category") and _says_something(child):
            held.setdefault(child.tag, []).append(child)
    return sorted(tag for tag, elements in held.items() if _carry_tag(tag, elements, fresh))


def keep_what_nfo_held(xml: str, path: Path) -> str:
    """Complete a regenerated NFO with what the file it replaces held.

    Args:
        xml: The regenerated NFO.
        path: The NFO it replaces, when there is one.

    Returns:
        The NFO to write: *xml* untouched when there is no previous NFO, when it is empty or not
        XML (what a repair is for), or when it held nothing more.

    Raises:
        OSError: The previous NFO is there and cannot be read: what it holds is unknown, so it is
            not to be written over.
    """
    try:
        previous = ET.parse(path).getroot()  # an NFO of the library: read, its values only copied
    except FileNotFoundError:
        return xml
    except ET.ParseError as exc:
        log.warning("nfo_previous_not_parsable", path=str(path), error=str(exc))
        return xml
    fresh = ET.fromstring(xml)
    carried = carry_over(previous, fresh)
    if not carried:
        return xml
    log.info("nfo_carried_over", path=str(path), tags=carried)
    return render_nfo(fresh)
