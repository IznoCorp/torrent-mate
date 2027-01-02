"""Anti-split provenance: resolve a followed series' TVDB id for a staging show.

When a followed series' episodes are grabbed and ingested, the scrape must land
them under the SAME TVDB id as the follow — not a duplicate TVDB entry the free
match might pick (the Rooster incident: tvdb 452575 "ニワトリ・ファイター" vs the
follow's 457770 "Rooster", which split the show and broke the acquisition
reconcile). This module reverse-looks-up the follow's tvdb from the grabbed
``wanted`` queue by matching the folder's episodes.

**Precision-first** (a wrong force writes the wrong show, so the bar is high). An
id is asserted ONLY when a single followed series:

1. **covers ALL** the folder's episodes with its grabbed wanted (not just one —
   a coincidental shared ``S01E06`` cannot force), and
2. its **title matches** the folder (rapidfuzz token-set guard), and
3. its **year agrees** with the folder's year when the folder carries one (so a
   different-year remake — ``Doctor Who (1963)`` vs a followed ``Doctor Who``
   2005 — cannot force), and no release in it states a year before the show began
   (``Doctor.Who.2005.S01E01`` vs a followed ``Doctor Who`` of 2023).

A LATER year in a release is no contradiction here: it may be the season's, or the
episode's (``Long.Show.2024.S01E110`` of a show of 1996). Nothing here dates an
episode: the scrape, which reads the provider's dates, gives the id up when they
deny it (``scrape_tvshow_forced``).

WHAT PROVES THE IDENTITY IS THE FOLLOW THAT GRABBED EVERY EPISODE, not the title:
« Rooster Fighter » is the followed « Rooster » because that follow alone asked for
what the folder holds. The title and the year only refuse; they never suffice.

Any ambiguity (two follows qualify), partial coverage, title/year mismatch, or
error yields ``None`` — the caller then free-matches, never blocked. Pure (folder
name + child filenames + the passed-in queue snapshot), so it is golden-testable.

See ``[[project_tvdb_duplicate_split_reconcile_break]]``.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from personalscraper.core.letters import title_letters
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.episode_names import covered_episodes
from personalscraper.logger import get_logger
from personalscraper.namesakes import of_another_show, stated_show_year

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.acquire.domain import WantedItem

logger = get_logger(__name__)

#: Trailing ``(YYYY)`` or bare ``YYYY`` year in a folder name (1900-2099).
_YEAR_RE: re.Pattern[str] = re.compile(r"\b(19|20)\d{2}\b")

#: The year in brackets a folder's name ends with.
_FOLDER_YEAR_RE: re.Pattern[str] = re.compile(r"\s*\(\d{4}\)\s*$")

#: Minimum rapidfuzz token-set score between the folder title and the follow
#: title for the provenance to be trusted (anti-collision guard).
_TITLE_MATCH_THRESHOLD = 80


def _folder_episodes(show_dir: Path) -> set[tuple[int, int]]:
    """Return the ``(season, episode)`` set parsed from a folder's file tree.

    Recursive (one level of ``Saison NN/`` nesting is common on a re-scrape) and
    multi-episode aware (``S01E06E07`` and ``S01E06-E07`` yield both ``(1,6)`` and
    ``(1,7)``), each name read as the dispatch reads it.
    """
    found: set[tuple[int, int]] = set()
    try:
        walk = list(show_dir.rglob("*"))
    except OSError:
        return found
    for child in walk:
        found.update(covered_episodes(child.name, marked_only=True))
    return found


def _videos(show_dir: Path) -> list[Path]:
    """Return the video files of a folder, at any depth."""
    return [one for one in show_dir.rglob("*") if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS]


def _within(show_dir: Path) -> list[Path]:
    """Return the entries of a folder and its videos, whose names a release gave."""
    return [*show_dir.iterdir(), *_videos(show_dir)]


def _folder_year(folder_name: str) -> int | None:
    """Return the year embedded in a folder name, or ``None``."""
    match = _YEAR_RE.search(folder_name)
    return int(match.group(0)) if match is not None else None


def _years_agree(show_dir: Path, follow_year: int | None) -> bool:
    """Tell whether the year a folder and its releases state leaves room for a followed show.

    Args:
        show_dir: The staging show directory.
        follow_year: The followed show's year, ``None`` when it is not known.

    Returns:
        ``False`` for the folder of a different-year remake, and for one holding a release dated before the show. A
        later year the sort took from a release in the folder is that release's, not the show's.
    """
    folder_year = _folder_year(show_dir.name)
    if follow_year is None:
        return True
    videos = _videos(show_dir)
    if any(of_another_show(show_dir, videos, follow_year, {}, doubts=False)):
        return False
    if folder_year is None or folder_year == follow_year:
        return True
    return folder_year > follow_year and any(stated_show_year(one.name) == folder_year for one in _within(show_dir))


def _title_tokens(text: str) -> set[str]:
    """Lowercased alphanumeric word tokens of a title (punctuation stripped)."""
    return {tok for tok in re.findall(r"[a-z0-9]+", text.lower()) if tok}


def _title_matches(folder_name: str, follow_title: str) -> bool:
    """Whether the folder title is similar enough to the follow title.

    Two ways to match (either suffices):

    1. rapidfuzz ``token_set_ratio`` ≥ threshold — the general fuzzy guard.
    2. **Subset (#29)**: every token of the folder name is contained in the
       follow title. A generic release folder (``"Star Trek"``) is a
       less-specific name of a longer followed title (``"Star Trek: Strange New
       Worlds"``) — a strong, non-coincidental match that ``token_set_ratio``
       scores LOW (61.5) because the follow's extra words dilute it. Accepting
       the subset is safe: ``resolve_followed_tvdb`` still requires ONE follow to
       cover ALL the folder's episodes (coverage-all uniqueness is the real
       anti-collision guard), so a folder matching several Star Trek follows by
       title still only forces the one that grabbed exactly these episodes.

    Fail-soft: any error → ``False`` (abstain).
    """
    try:
        from rapidfuzz import fuzz  # noqa: PLC0415 — local import keeps module load light

        if fuzz.token_set_ratio(folder_name, follow_title) >= _TITLE_MATCH_THRESHOLD:
            return True
        folder_tokens = _title_tokens(folder_name)
        follow_tokens = _title_tokens(follow_title)
        return bool(folder_tokens) and folder_tokens <= follow_tokens
    except Exception:  # noqa: BLE001 — fail-soft: a fuzzy error must not force an id
        return False


def resolve_followed_tvdb(
    show_dir: Path,
    grabbed: list[WantedItem],
    follow_titles: dict[int, str],
    follow_years: dict[int, int | None] | None = None,
) -> int | None:
    """Resolve the follow's TVDB id for a staging show folder, or ``None``.

    Returns an id ONLY when exactly one followed series covers ALL the folder's
    episodes with grabbed wanted, matches the folder title, and (if the folder
    carries a year) agrees on the year. Any ambiguity, gap, mismatch, or error
    yields ``None`` — the caller free-matches (precision-first, fail-soft).

    Args:
        show_dir: The staging show directory (its files carry ``SxxEyy``).
        grabbed: Snapshot of ``grabbed`` wanted rows (episode kind, provider ids).
        follow_titles: Map ``followed_id -> title`` for the title guard.
        follow_years: Map ``followed_id -> year | None`` for the year guard
            (optional — absent/None disables the year check for that follow).

    Returns:
        The follow's TVDB series id, or ``None`` when it cannot be asserted.
    """
    years = follow_years or {}
    try:
        episodes = _folder_episodes(show_dir)
        if not episodes:
            return None

        # Group each followed series' grabbed (season, episode) set, keyed by its
        # tvdb id, keeping only follows whose title (and year, when present) match.
        by_tvdb: dict[int, set[tuple[int, int]]] = {}
        for item in grabbed:
            if item.kind != "episode" or item.season is None or item.episode is None:
                continue
            tvdb = item.media_ref.tvdb_id
            if tvdb is None:
                continue
            title = follow_titles.get(item.followed_id)
            if not title or not _title_matches(show_dir.name, title):
                continue
            if not _years_agree(show_dir, years.get(item.followed_id)):
                continue  # different-year remake — not this show
            by_tvdb.setdefault(tvdb, set()).add((item.season, item.episode))

        # A follow QUALIFIES only if it covers EVERY episode in the folder — a
        # coincidental single shared episode cannot force the wrong show.
        qualifying = [tvdb for tvdb, eps in by_tvdb.items() if episodes <= eps]
        if len(qualifying) != 1:
            return None
        # A partial or shared title is no identity: a followed show that grabbed nothing here, called exactly as
        # the folder is and of no other year, is as likely as the one that did. Not known: free match.
        chosen = {item.followed_id for item in grabbed if item.media_ref.tvdb_id == qualifying[0]}
        named = title_letters(_FOLDER_YEAR_RE.sub("", show_dir.name))
        stated = _folder_year(show_dir.name)
        # The folder's year, when it is the chosen show's own, leaves out the namesakes of another year.
        exact_year = stated is not None and any(years.get(one) == stated for one in chosen if one is not None)
        others = {
            followed_id
            for followed_id, title in follow_titles.items()
            if title_letters(title) == named
            and _years_agree(show_dir, years.get(followed_id))
            and not (exact_year and years.get(followed_id) not in (None, stated))
        }
        return None if others - chosen else qualifying[0]
    except Exception as exc:  # noqa: BLE001 — fail-soft: never block the scrape
        logger.warning("scrape_follow_tvdb_resolve_failed", error=str(exc))
        return None
