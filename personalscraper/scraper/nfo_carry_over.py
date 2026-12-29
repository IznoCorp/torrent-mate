"""What an NFO already held and its regeneration does not rebuild, carried into the new one.

A rescrape writes a whole new NFO over the previous one. The generator writes what the provider
answered and what it knows of the file: the trailer address the trailers step wrote, the category
the application filed the medium under, the watched state, a film's set, the IMDb rating of an
earlier scrape or an element another tool wrote are in no answer, and were lost (seen on dev,
2026-12-26). THE RULE: A RESCRAPE NEVER REMOVES INFORMATION. What the provider answers refreshes
the value; what it does not answer stays as the previous NFO said it.
"""

import copy
import re
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

from personalscraper.api.metadata._tmdb_parsers import is_placeholder_episode_title
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import read_nfo_roots
from personalscraper.scraper.nfo_generator import render_nfo

log = get_logger("scraper.nfo_carry_over")

#: Lists: what the provider answers, then every previous entry it no longer lists.
_LISTS = frozenset({"genre", "tag", "country", "studio", "credits", "director", "thumb", "actor"})

#: Rows told apart by an attribute: a previous row of a key the new NFO says nothing for stays.
_ROW_KEYS = {"uniqueid": "type", "rating": "name"}

#: The value the generator writes for a figure nobody answered.
_BLANK_FIGURES = frozenset({"0", "0.0"})

#: Elements that never hold a word: there, « None » is a figure or an id an older version wrote for none.
_NEVER_A_WORD = frozenset(
    {"runtime", "uniqueid", "id", "imdbid", "tmdbid", "tvdbid", "season", "episode", "value", "votes", "year"}
)

#: Where an NFO older than ``<uniqueid>`` names a provider's id. A digits-only ``<id>`` says no provider.
_OLD_IDS = {"imdbid": "imdb", "tmdbid": "tmdb", "tvdbid": "tvdb"}

#: An IMDb id, which ``<id>`` held for a film.
_IMDB_ID = re.compile(r"tt\d+", re.IGNORECASE)

#: The root of an episode's NFO, the one kind of which a file may hold several.
_EPISODE = "episodedetails"

#: Titles any show may give its first episode: sharing one ties nothing.
_ANY_FIRST_EPISODE = frozenset({"pilot", "pilote"})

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
    if element.tag in _NEVER_A_WORD and text.casefold() == "none":
        return False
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


def _pair_namesakes(
    now: list[ET.Element], held: list[ET.Element]
) -> tuple[list[tuple[ET.Element, ET.Element]], list[ET.Element]]:
    """Pair the actors of one name in the new NFO with those of the previous one.

    One name on each side is one person. Several are told apart by their role; a role the new NFO does not
    say is taken in the order of the list. A held actor nothing pairs stays an entry of its own: its picture
    is never given to a namesake.

    Args:
        now: The new NFO's actors of that name.
        held: The previous NFO's.

    Returns:
        The pairs ``(new, held)``, and the held actors left without one.
    """
    if len(now) == len(held) == 1:
        return [(now[0], held[0])], []
    free, left = list(now), list(held)
    pairs: list[tuple[ET.Element, ET.Element]] = []
    for by_role in (True, False):
        for element in list(left):
            wanted = _text(element.find("role")).casefold() if by_role else ""
            entry = next((one for one in free if _text(one.find("role")).casefold() == wanted), None)
            if entry is None:
                continue
            pairs.append((entry, element))
            free.remove(entry)
            left.remove(element)
    return pairs, left


def _carry_entries(held: list[ET.Element], parent: ET.Element, tag: str) -> bool:
    """Carry the entries of a list the new NFO no longer has, after its own.

    Args:
        held: The entries of the NFO on disk that say something.
        parent: The element holding the new entries.
        tag: The entries' tag.

    Returns:
        True when an entry, or a detail of one, was carried.
    """
    there: dict[str, list[ET.Element]] = {}
    for element in parent.findall(tag):
        there.setdefault(_entry(element), []).append(element)
    before: dict[str, list[ET.Element]] = {}
    for element in held:
        before.setdefault(_entry(element), []).append(element)
    completed: list[bool] = []
    alone: list[ET.Element] = []
    for name, entries in before.items():
        if tag == "actor":
            pairs, unpaired = _pair_namesakes(there.get(name, []), entries)
            completed += [_complete(now, element) for now, element in pairs]
            alone += unpaired
        elif name not in there:
            alone += entries
    gone = [copy.deepcopy(element) for element in alone]
    if gone:
        _place(parent, gone)
    return bool(gone) or any(completed)


def _ids(root: ET.Element) -> dict[str, str]:
    """Read the provider ids an NFO names, in ``<uniqueid>`` or in the elements older than it.

    Args:
        root: The NFO's root.

    Returns:
        The id under each provider's name.
    """
    ids = {(row.get("type") or "").lower(): _text(row) for row in root.findall("uniqueid") if _says_something(row)}
    for tag, provider in _OLD_IDS.items():
        for element in root.findall(tag):
            if _says_something(element):
                ids.setdefault(provider, _text(element))
    for element in root.findall("id"):
        if _IMDB_ID.fullmatch(_text(element)):
            ids.setdefault("imdb", _text(element))
    return ids


def _names(root: ET.Element, *tags: str) -> set[str]:
    """Read the titles an NFO says under some tags, as two spellings of one title compare.

    Args:
        root: The NFO's root.
        tags: The tags.

    Returns:
        The titles, without case, accents, punctuation nor the year in brackets at their end.
    """
    said = (re.sub(r"\s*\(\d{4}\)$", "", _text(element)) for tag in tags for element in root.findall(tag))
    plain = ("".join(c for c in unicodedata.normalize("NFKD", title).casefold() if c.isalnum()) for title in said)
    return {title for title in plain if title}


def _year(root: ET.Element) -> int | None:
    """Read the year an NFO gives its medium.

    Args:
        root: The NFO's root.

    Returns:
        The year, or ``None`` when it says none.
    """
    for tag in ("year", "premiered", "releasedate", "aired"):
        said = _text(root.find(tag))[:4]
        if said.isascii() and said.isdigit() and int(said) > 0:
            return int(said)
    return None


def _tied_without_ids(previous: ET.Element, fresh: ET.Element, ids_named: bool) -> bool:
    """Tell whether two NFOs that name no provider in common can be about one film or one show.

    Args:
        previous: The root of the NFO on disk.
        fresh: The root of the regenerated one.
        ids_named: Whether the previous NFO names an id at a provider the new one does not.

    Returns:
        False when their years are more than one apart, or when nothing they both say ties them while the
        previous one names an id or another title. A title translated since, in the same year, is a tie.
    """
    before, now = _year(previous), _year(fresh)
    if before is not None and now is not None and abs(before - now) > 1:
        return False
    if before is not None and before == now:
        return True
    was, is_now = _names(previous, "title", "originaltitle"), _names(fresh, "title", "originaltitle")
    return bool(was & is_now) or not (ids_named or (was and is_now))


def _episode_tied_without_ids(previous: ET.Element, fresh: ET.Element, ids_named: bool) -> bool:
    """Tell whether two NFOs of one episode number that name no provider in common can be of one show.

    Args:
        previous: The root of the NFO on disk.
        fresh: The root of the regenerated one.
        ids_named: Whether the previous NFO names an id at a provider the new one does not.

    Returns:
        True when they name the same show, or give the episode the same title of its own. Else False when
        they name two shows, or when the previous one names an id that nothing ties to the new one.
    """
    show_was, show_is = _names(previous, "showtitle"), _names(fresh, "showtitle")
    if show_was & show_is:
        return True
    number = _text(fresh.find("episode"))
    own = not is_placeholder_episode_title(_text(fresh.find("title")), int(number) if number.isdigit() else 0)
    if own and (_names(previous, "title") & _names(fresh, "title")) - _ANY_FIRST_EPISODE:
        return True
    return not (ids_named or (show_was and show_is))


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


def _tells_another(previous: ET.Element, fresh: ET.Element) -> bool:
    """Tell whether the previous NFO of a film or a show tells another one, whatever ids it names.

    A sheet written from another medium's answer, whose ids alone were repaired since, keeps that medium's plot,
    genres and posters: carried over, they would never leave.

    Args:
        previous: The root of the NFO on disk.
        fresh: The root of the regenerated one.

    Returns:
        True when they share no title and their years are more than one apart. A translation keeps the year.
    """
    before, now = _year(previous), _year(fresh)
    was, is_now = _names(previous, "title", "originaltitle"), _names(fresh, "title", "originaltitle")
    return (
        before is not None and now is not None and abs(before - now) > 1 and bool(was and is_now) and not was & is_now
    )


def _same_medium(previous: ET.Element, fresh: ET.Element) -> bool:
    """Tell whether two NFOs can be about one medium.

    Args:
        previous: The root of the NFO on disk.
        fresh: The root of the regenerated one.

    Returns:
        False when they are of two kinds, name two episode numbers, or agree on no provider's id while
        contradicting one, or when the previous one tells another medium under the right ids. When they name
        no provider in common, their titles and years decide.
    """
    if previous.tag != fresh.tag:
        return False
    if fresh.tag == _EPISODE and not all(
        _text(previous.find(tag)) in ("", _text(fresh.find(tag))) for tag in ("season", "episode")
    ):
        return False
    before, now = _ids(previous), _ids(fresh)
    agree = [now[provider].casefold() == value.casefold() for provider, value in before.items() if provider in now]
    if agree:
        return any(agree) and not (fresh.tag != _EPISODE and _tells_another(previous, fresh))
    tied = _episode_tied_without_ids if fresh.tag == _EPISODE else _tied_without_ids
    return tied(previous, fresh, bool(before))


def _is_default(row: ET.Element) -> bool:
    """Tell whether a row is its list's default one; Kodi writes ``default="false"`` on the others.

    Args:
        row: The row.

    Returns:
        True for ``default="true"``.
    """
    return (row.get("default") or "").strip().lower() == "true"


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
    named = [row for row in parent.findall(tag) if _is_default(row)]
    asked = [row for row in carried if _is_default(row)]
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
    ids = _ids(fresh)
    held: dict[str, list[ET.Element]] = {}
    for child in previous:
        if ids.get(_OLD_IDS.get(child.tag, ""), _text(child)) != _text(child):
            continue  # the new NFO names another id at that provider
        if child.tag != _SIGNATURE and (same or child.tag == "category") and _says_something(child):
            held.setdefault(child.tag, []).append(child)
    return sorted(tag for tag, elements in held.items() if _carry_tag(tag, elements, fresh))


def keep_what_nfo_held(xml: str, path: Path) -> str:
    """Complete a regenerated NFO with what the file it replaces held.

    A file covering several episodes may hold one root for each of them: the regenerated NFO takes the place
    of its own episode's, the others stay.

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
        roots = read_nfo_roots(path)
    except FileNotFoundError:
        return xml
    except ET.ParseError as exc:
        log.warning("nfo_previous_not_parsable", path=str(path), error=str(exc))
        return xml
    if not roots:
        log.warning("nfo_previous_holds_nothing", path=str(path))
        return xml
    fresh = ET.fromstring(xml)
    at = next((index for index, root in enumerate(roots) if _same_medium(root, fresh)), None)
    carried = carry_over(roots[at or 0], fresh)
    several = at is not None and fresh.tag == _EPISODE
    written = [fresh if index == at else root for index, root in enumerate(roots)] if several else [fresh]
    first, *others = [root for root in written if root.tag == fresh.tag]
    if not carried and not others:
        return xml
    log.info("nfo_carried_over", path=str(path), tags=carried, episodes=1 + len(others))
    return render_nfo(first, *others)
