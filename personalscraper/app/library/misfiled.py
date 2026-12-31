"""The filed media whose category differs from what today's rules choose, read from the index and stored facts.

A category is decided once, when the medium is filed; the rules and the genre tables change since. This judges each
filed medium again on what is already written down: the genres and countries of the sheet in its folder, a
``.category`` file, a category a person chose. The sheet's own ``<category source="personalscraper">`` is what an
earlier run decided, and is not read. A provider is asked in one case alone: an animation whose country no sheet says,
which is what tells an anime from a cartoon. What cannot be judged is said, never guessed. Nothing is written.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.library.listing import on_a_mounted_volume
from personalscraper.conf.classifier import classify, tvdb_genres_named
from personalscraper.core._contracts import MediaType
from personalscraper.core.media_types import MEDIA_FOLDER_DEPTH
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.library_view import parse_ids
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import glob_nfo_candidates, read_nfo_root
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig

log = get_logger("app.library.misfiled")

#: Asks a provider where a series comes from: the kind and the ids, two-letter codes back, ``None`` when unanswered.
type AskCountries = Callable[[str, Mapping[str, int | str]], tuple[str, ...] | None]

#: TMDB's movie genre ids, by the names a sheet gives them: a sheet holds no id.
_MOVIE_GENRE_OF_NAME: Final[Mapping[str, int]] = {
    "animation": 16,
    "documentary": 99,
    "documentaire": 99,  # french-ok: TMDB's own genre name in the scrape's language
}

#: The countries the anime rule may name, by the names a sheet gives them.
_COUNTRY_OF_NAME: Final[Mapping[str, str]] = {
    "japan": "JP",
    "japon": "JP",  # french-ok: TMDB's own country name in the scrape's language
    "china": "CN",
    "chine": "CN",  # french-ok: TMDB's own country name in the scrape's language
    "south korea": "KR",
}

#: Which provider ids name a medium, the preferred first, by its kind.
_REF_ORDER: Final[Mapping[str, tuple[str, ...]]] = {"show": ("tvdb", "tmdb", "imdb"), "movie": ("tmdb", "imdb", "tvdb")}


class Why(StrEnum):
    """Why a medium is not judged, or a move not made."""

    AMBIGUOUS = "ambiguous"
    ANOTHER_MEDIUM = "another_medium"
    CHOSEN_BY_HAND = "chosen_by_hand"
    CORRECTION = "correction"
    DELETION = "deletion"
    DISK_NOT_MOUNTED = "disk_not_mounted"
    FILING = "filing"
    FOLDER_UNREACHABLE = "folder_unreachable"
    INDEX_DOUBT = "index_doubt"
    INDEX_OWED = "index_owed"
    JOURNEY = "journey"
    LOCKED = "locked"
    NO_COUNTRY = "no_country"
    NO_GENRE = "no_genre"
    NO_RULE = "no_rule"
    NO_SHEET = "no_sheet"
    NOT_MISFILED = "not_misfiled"
    NOTHING_TO_UNDO = "nothing_to_undo"
    OTHER_DISK = "other_disk"
    OUTSIDE_SANDBOX = "outside_sandbox"
    PENDING = "pending"
    RECORD_UNREADABLE = "record_unreadable"
    RECORDS_UNREADABLE = "records_unreadable"
    RULE_UNREAD = "rule_unread"
    SEEDING = "seeding"
    SEEDING_UNKNOWN = "seeding_unknown"
    SEVERAL_FOLDERS = "several_folders"
    SHARED_FOLDER = "shared_folder"
    STOPPED = "stopped"
    TARGET_INDEXED = "target_indexed"
    TARGET_TAKEN = "target_taken"
    UNDO_TAKES_NO_SELECTION = "undo_takes_no_selection"
    UNKNOWN_CATEGORY = "unknown_category"


@dataclass(frozen=True)
class Filed:
    """One filed medium, where the index holds it.

    Attributes:
        item_id: Its index row.
        kind: ``"movie"`` or ``"show"``.
        title: Its title.
        ids: Its provider ids.
        category: The category its folder is in.
        disk_id: The index's disk.
        disk_label: That disk's name.
        root: The disk's root, as the index spells it.
        folder: ``<category folder>/<media folder>`` below the root.
        size_bytes: What its live files weigh, by the index.
    """

    item_id: int
    kind: str
    title: str
    ids: Mapping[str, int | str]
    category: str
    disk_id: int
    disk_label: str
    root: Path
    folder: str
    size_bytes: int

    @property
    def ref(self) -> str:
        """Its name for ``--only``: ``<provider>:<id>``."""
        provider = next((one for one in _REF_ORDER[self.kind] if one in self.ids), None)
        return "" if provider is None else f"{provider}:{self.ids[provider]}"

    def named(self, ref: str) -> bool:
        """Whether *ref* (``<provider>:<id>``) is one of its ids.

        Args:
            ref: What was typed.

        Returns:
            Whether it names this medium.
        """
        provider, _, value = ref.partition(":")
        return provider in self.ids and str(self.ids[provider]) == value


@dataclass(frozen=True)
class Misfiled:
    """A medium today's rules would file elsewhere.

    Attributes:
        medium: It.
        target: The category they choose.
        same_disk: Whether its disk takes that category.
        by_default: Whether no genre names a category, so that the default is what they choose.
    """

    medium: Filed
    target: str
    same_disk: bool
    by_default: bool


@dataclass(frozen=True)
class Unjudged:
    """A medium that could not be judged.

    Attributes:
        medium: It.
        why: The reason.
    """

    medium: Filed
    why: Why


@dataclass(frozen=True)
class Listing:
    """What the library holds against today's rules.

    Attributes:
        misfiled: The media to move, by title.
        unjudged: Those no verdict could be given on.
    """

    misfiled: tuple[Misfiled, ...]
    unjudged: tuple[Unjudged, ...]


def disk_of(config: Config, root: Path) -> DiskConfig | None:
    """The configured disk the index's root is.

    Args:
        config: The configuration.
        root: The root.

    Returns:
        It, or ``None``.
    """
    wanted = fold_text(str(root))
    return next((disk for disk in config.disks if fold_text(str(disk.path)) == wanted), None)


def filed_media(config: Config, db_path: Path) -> list[tuple[Filed, int]]:
    """Every identified medium the index holds live files of, with how many media folders they lie in.

    Args:
        config: The configuration, naming the category folders.
        db_path: ``library.db``, opened read-only.

    Returns:
        Each medium at its first folder, and the number of its folders; by title.
    """
    with closing(connect_read_only(db_path)) as conn:
        items = {
            row[0]: row
            for row in conn.execute("SELECT id, kind, title, category_id, external_ids_json FROM media_item")
        }
        rows = conn.execute(
            "SELECT COALESCE(r.item_id, s.item_id), d.id, d.label, d.mount_path, d.is_mounted, p.rel_path,"
            " f.size_bytes FROM media_file f JOIN media_release r ON r.id = f.release_id"
            " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
            " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id WHERE f.deleted_at IS NULL"
        ).fetchall()
    held: dict[int, dict[tuple[int, str], tuple[str, str | None, str, int]]] = {}
    for item_id, disk_id, label, mount, mounted, rel_path, size in rows:
        parts = rel_path.strip("/").split("/")[:MEDIA_FOLDER_DEPTH]
        if item_id not in items or len(parts) < MEDIA_FOLDER_DEPTH:
            continue
        folder = "/".join(parts)
        folders = held.setdefault(item_id, {})
        key = (disk_id, fold_text(folder))
        former = folders.get(key)
        folders[key] = (label, mount if mounted else None, folder, size + (former[3] if former else 0))
    found: list[tuple[Filed, int]] = []
    for item_id, folders in held.items():
        _, kind, title, category, ids_json = items[item_id]
        ids = parse_ids(ids_json)
        if not ids:
            continue
        (disk_id, _), (label, mount, folder, size) = sorted(folders.items())[0]
        name = fold_text(folder.split("/")[0])
        here = [one for one, said in config.categories.items() if fold_text(said.folder_name) == name]
        category = category if category in here or not here else here[0]
        medium = Filed(item_id, kind, title, ids, category, disk_id, label, Path(mount or ""), folder, size)
        found.append((medium, len(folders)))
    return sorted(found, key=lambda one: (fold_text(one[0].title), one[0].item_id))


def list_misfiled(config: Config, db_path: Path, ask_countries: AskCountries) -> Listing:
    """Judge every filed medium against today's rules.

    Args:
        config: The configuration, holding the rules.
        db_path: ``library.db``, opened read-only.
        ask_countries: Asked where an animation comes from when its sheet does not say.

    Returns:
        The media to move, and those not judged.
    """
    written = WrittenFiles(config.app_db_path)
    misfiled: list[Misfiled] = []
    unjudged: list[Unjudged] = []
    for medium, folders in filed_media(config, db_path):
        disk = disk_of(config, medium.root)
        if disk is None or not disk.path.is_dir() or not on_a_mounted_volume(disk.path.resolve()):
            unjudged.append(Unjudged(medium, Why.DISK_NOT_MOUNTED))
        elif folders > 1:
            unjudged.append(Unjudged(medium, Why.SEVERAL_FOLDERS))
        elif not any(
            fold_text(one.folder_name) == fold_text(medium.folder.split("/")[0]) for one in config.categories.values()
        ):
            unjudged.append(Unjudged(medium, Why.UNKNOWN_CATEGORY))
        else:
            verdict = _judge(config, medium, written, ask_countries)
            if isinstance(verdict, Why):
                unjudged.append(Unjudged(medium, verdict))
                continue
            target, by_default = verdict
            # Two categories may share one folder: nothing moves then.
            if fold_text(config.category(target).folder_name) != fold_text(medium.folder.split("/")[0]):
                misfiled.append(Misfiled(medium, target, target in disk.categories, by_default))
    return Listing(tuple(misfiled), tuple(unjudged))


def sheet_of(folder: Path, kind: str) -> Path | None:
    """The sheet that describes a medium's folder.

    Args:
        folder: The media folder.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        ``tvshow.nfo`` of a show, the film's first NFO; ``None`` when there is none.
    """
    if kind == "show":
        sheet = folder / "tvshow.nfo"
        return sheet if sheet.is_file() else None
    return next(iter(sorted(glob_nfo_candidates(folder))), None)


def _said(config: Config, medium: Filed, written: WrittenFiles) -> ET.Element | str | Why:
    """Read what the folder itself says: a category a person chose, or the sheet the rules are applied to.

    Args:
        config: The configuration.
        medium: The medium.
        written: What says whether a person chose a sheet's category.

    Returns:
        The category chosen there, the sheet's root, or why neither can be read.
    """
    folder = medium.root / medium.folder
    try:
        chosen = folder / ".category"
        if chosen.is_file():
            said = chosen.read_text(encoding="utf-8").strip().lower()
            if said in config.all_category_ids:
                return said
        sheet = sheet_of(folder, medium.kind)
        if sheet is None:
            return Why.NO_SHEET
        if written.chosen_by_person(sheet):
            return Why.CHOSEN_BY_HAND
        root = read_nfo_root(sheet)
    except (OSError, ET.ParseError) as exc:
        log.warning("app.library.misfiled_sheet_unread", folder=str(folder), error=str(exc))
        return Why.NO_SHEET
    hand = next((one.text.strip() for one in root.iter("category") if one.get("source") is None and one.text), None)
    if hand in config.all_category_ids:
        return hand
    return root


def _ruled_by_what_is_not_kept(config: Config, category: str, media_type: MediaType) -> bool:
    """Whether a rule on the source's path or on keywords, neither of which is kept, can choose a category.

    Args:
        config: The rules.
        category: The category.
        media_type: The medium's type.

    Returns:
        Whether it can.
    """
    return any(
        rule.category == category
        and rule.applies_to in (media_type, "both")
        and bool(rule.path_contains or rule.path_regex or rule.tmdb_keyword)
        for rule in config.category_rules
    )


def _judge(config: Config, medium: Filed, written: WrittenFiles, ask_countries: AskCountries) -> tuple[str, bool] | Why:
    """Say which category today's rules choose for one medium.

    Args:
        config: The rules.
        medium: The medium.
        written: What says whether a person chose a sheet's category.
        ask_countries: Asked where an animation comes from.

    Returns:
        The category and whether it is the default for want of a naming genre, or why none can be told.
    """
    root = _said(config, medium, written)
    if isinstance(root, Why):
        return root
    if isinstance(root, str):
        return root, False
    names = [one.text for one in root.findall("genre") if one.text]
    if not names:
        return Why.NO_GENRE
    media_type = MediaType.TV if medium.kind == "show" else MediaType.MOVIE
    countries: tuple[str, ...] = tuple(
        code
        for one in root.findall("country")
        if one.text and (code := _COUNTRY_OF_NAME.get(one.text.strip().lower(), one.text.strip().upper()))
    )
    anime = config.anime_rule
    animated = any("animation" in one.lower() for one in names)
    if anime.enabled and anime.applies_to in (media_type, "both") and animated and not countries:
        said_countries = ask_countries(medium.kind, medium.ids)
        if not said_countries:
            return Why.NO_COUNTRY
        countries = said_countries
    movie_ids = [found for one in names if (found := _MOVIE_GENRE_OF_NAME.get(one.strip().lower())) is not None]
    title = root.findtext("title") or medium.title
    target, reason = classify(
        config,
        media_type=media_type,
        title=title,
        tmdb_genres=names,
        tmdb_genre_ids=movie_ids or None if media_type == MediaType.MOVIE else None,
        tvdb_genre_ids=tvdb_genres_named(names) if media_type == MediaType.TV else None,
        origin_country=list(countries) or None,
    )
    if target is None:
        return Why.NO_GENRE
    if target != medium.category and not reason.startswith("category_rules"):
        if _ruled_by_what_is_not_kept(config, medium.category, media_type):
            return Why.RULE_UNREAD
        if medium.category not in _reachable(config):
            return Why.NO_RULE
    return target, reason.startswith("default")


def _reachable(config: Config) -> set[str]:
    """The categories some rule or table can choose: any other was chosen by a person.

    Args:
        config: The rules.

    Returns:
        Their ids.
    """
    tables = config.genre_mapping
    return {
        *tables.tmdb_movies.values(),
        *tables.tmdb_tv.values(),
        *tables.tvdb.values(),
        tables.default_movies_category,
        tables.default_tv_category,
        config.anime_rule.maps_to,
        *(rule.category for rule in config.category_rules),
    }
