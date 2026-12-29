"""A real image of the library is never lost to one the application took from a video.

A scrape that found no poster at any provider leaves one taken from the video in the staged folder. The library may
hold a real one for the same medium, from another day or put there by a person: it stays, or follows the new copy.
Whatever it is named: every name Plex reads counts, and an episode's image is known by its episode's number.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import IMAGE_SUFFIXES, artwork_names, season_of_poster
from personalscraper.core.image_file import (
    ImageState,
    PlaceKept,
    drop_image,
    image_state,
    judged,
    place_image,
    take_place,
)
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.dispatch._transfer import list_tree_entries, remove_emptied_tree
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, is_merge_landing, season_number_from_dir
from personalscraper.scraper.episode_manager import episode_name_span
from personalscraper.scraper.held_images import (
    best_of,
    episode_images,
    images_of_season,
    season_folders,
    season_posters,
)
from personalscraper.verify.unplaced import is_unplaced

__all__ = [
    "carry_real_images",
    "holds_images_alone",
    "keep_images_alone",
    "keep_real_images",
    "restore_real_images",
    "settle_image_backup",
]

log = get_logger("dispatcher.images")

#: The images a scrape puts at the root of a medium's folder, by their kind in its inventory.
_KINDS: Final = ("poster", "landscape")
#: What an image taken from the video, or a broken one, never replaces.
_KEPT: Final = (ImageState.REAL, ImageState.UNREAD)


def carry_real_images(parked: Path, dest: Path) -> None:
    """Move the replaced film's real posters and landscapes into its new copy, when that one has no real one.

    An image the new copy holds for real is never written over, and one the application took from the video never
    replaces the library's, judged or not. A library image that could not be judged takes no other image's place. A
    move that fails changes nothing of the replacement, nor of the next image: the old one goes with the old copy, as
    it always did.

    Args:
        parked: The replaced copy, parked.
        dest: The new copy, in place.
    """
    for kind in _KINDS:
        try:
            if parked.is_dir():
                _carry(kind, parked, dest)
        except (OSError, PlaceKept) as exc:
            log.warning("replace_image_not_carried", kind=kind, dest=str(dest), error=str(exc), exc_info=True)


def _carry(kind: str, parked: Path, dest: Path) -> None:
    """Move the replaced film's images of one kind.

    Args:
        kind: The kind.
        parked: The replaced copy.
        dest: The new copy.

    Raises:
        OSError: A folder could not be listed, or a file not moved.
        PlaceKept: What is at the place now is not to be written over.
    """
    there = {name: judged(dest / name) for name in _named(dest, kind)}
    if not all(one.state.replaceable for one in there.values()):
        return
    held = {name: image_state(parked / name, decode=True) for name in _named(parked, kind)}
    real = [name for name, state in held.items() if state is ImageState.REAL]
    kept = real or [name for name, state in held.items() if state is ImageState.UNREAD]
    if not kept:
        return
    # A bare name (``poster.jpg``) is a person's or another tool's: theirs is the one shown.
    kept.sort(key=lambda name: "-" in name)
    given_up = [name for name, one in there.items() if real or one.state is ImageState.STAND_IN]
    # The new copy's own name is kept when it has one: it goes by the title the folder now bears.
    place = next((name for name in given_up if Path(name).suffix == Path(kept[0]).suffix), kept[0])
    if place in given_up or not os.path.lexists(dest / place):
        take_place(parked / kept[0], dest / place, known=there.get(place), only_free=place not in given_up)
        log.info("replace_image_carried", image=str(dest / place), judged=bool(real))
        for name in given_up:
            if name != place:
                drop_image(dest / name, there[name])
    for name in kept[1:]:
        if not os.path.lexists(dest / name):
            take_place(parked / name, dest / name, only_free=True)


def _named(folder: Path, kind: str) -> list[str]:
    """List a folder's images of one kind, under every name one is read by.

    Args:
        folder: The folder.
        kind: The kind.

    Returns:
        Their names.

    Raises:
        OSError: The folder could not be listed.
    """
    return artwork_names([one.name for one in folder.iterdir() if one.is_file()], kind)


def keep_real_images(source: Path, dest: Path, leave: frozenset[Path] = frozenset()) -> frozenset[Path]:
    """Ready a staged show so that its merge loses no image its library folder holds.

    Only the staging is written to. An image taken from the video goes when the library shows the same thing for real.
    An episode's gives its place to a copy of the library's image, and so does an empty place: the merge moves the
    former episode away with all it goes with. An image of the library that cannot be read cannot be copied: it stays
    where it is, and no staged one of its name is merged over it.

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*: no image of it is touched.

    Returns:
        The library's images the merge must leave where they are.

    Raises:
        OSError: A folder could not be read, or a staged file not removed.
    """
    if not dest.is_dir():
        return frozenset()
    stay: set[Path] = set()
    for season_dir in sorted(one for one in source.iterdir() if one.is_dir() and SEASON_DIR_RE.match(one.name)):
        filed = [one for one in sorted(season_dir.iterdir()) if not is_unplaced(one.relative_to(source), leave)]
        _keep_episode_images(season_dir, filed, dest, stay)
    for image in _images_below(source):
        if is_unplaced(image.relative_to(source), leave):
            continue
        known = judged(image, image_state)
        if image.parent == source and known.state is ImageState.STAND_IN:
            real, state = best_of(_shown_alike(image, source, dest), decode=True)
            if state in _KEPT and drop_image(image, known):
                log.info("merge_stand_in_dropped", image=image.name, kept=str(real))
                continue
        theirs = dest / image.relative_to(source)
        if os.path.lexists(theirs) and not _readable(theirs):
            image.unlink()
            stay.add(theirs)
            log.warning("merge_image_not_written_over", image=str(theirs))
    return frozenset(stay)


def _keep_episode_images(season_dir: Path, entries: list[Path], dest: Path, stay: set[Path]) -> None:
    """Copy into a staged season the real images its episodes lack and the library holds.

    Args:
        season_dir: The staged season.
        entries: What it holds that is filed.
        dest: The show's library folder.
        stay: Receives the library's images that cannot be read.

    Raises:
        OSError: A folder could not be read, or a staged file not written.
    """
    season = season_number_from_dir(season_dir.name)
    if season is None:
        return
    staged = images_of_season(entries)
    library = [images_of_season(place.iterdir()) for place in season_folders(dest, season)]
    for video in entries:
        if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS or is_trailer_filename(video.name):
            continue
        span = episode_name_span(video.name)
        theirs = [one for held in library for one in held.get(span, [])] if span is not None else []
        if span is None or not theirs:
            continue
        stay.update(one for one in theirs if not _readable(one))
        ours = {one: judged(one) for one in staged.get(span, [])}
        if any(not one.state.replaceable for one in ours.values()):
            continue  # The last arrival's own is real: it is the one kept.
        real, state = best_of([one for one in theirs if one not in stay], decode=True)
        if real is None or state not in _KEPT:
            continue
        place = video.with_name(f"{video.stem}-thumb{real.suffix}")
        try:
            content = real.read_bytes()
        except OSError as exc:
            log.warning("merge_image_not_kept", image=str(real), error=str(exc))
            stay.add(real)
            continue
        place_image(place, content, known=ours.get(place))
        log.info("merge_real_image_kept", image=place.name, kept=str(real))
        for one, known in ours.items():
            if one != place:
                drop_image(one, known)


def restore_real_images(backup: Path, dest: Path, moved_back: Callable[[Path, Path], None] | None = None) -> bool:
    """Put back, once a show is merged, the real images its merge moved away and nothing real replaces.

    A person may have put one there while the merge ran, which copies for minutes: the backup then holds the only copy.

    Args:
        backup: The merge's backup.
        dest: The show's library folder, merged.
        moved_back: Called with the former and the new place of each image put back.

    Returns:
        Whether the backup holds no such image any more: it is then free to go.
    """
    settled = True
    try:
        moved = _images_below(backup)
    except OSError as exc:
        log.warning("merge_backup_images_unread", backup=str(backup), error=str(exc))
        return False
    for image in moved:
        try:
            if image_state(image, decode=True) not in _KEPT:
                continue
            free = _place_of(image, backup, dest)
            if free is None:
                continue
            alike = _shown_alike(image, backup, dest) or [free]
            shown, state = best_of([one for one in alike if os.path.lexists(one)], decode=True)
            if state in _KEPT:
                continue
            place = shown.with_suffix(image.suffix) if shown is not None else free
            known = judged(shown) if shown is not None else None
            place.parent.mkdir(parents=True, exist_ok=True)
            take_place(image, place)
            if moved_back is not None:
                moved_back(image, place)
            if shown is not None and known is not None and place != shown:
                drop_image(shown, known)
            log.info("merge_real_image_restored", image=str(place))
        except (OSError, PlaceKept) as exc:
            log.warning("merge_real_image_not_restored", image=str(image), error=str(exc))
            settled = False
    return settled


def holds_images_alone(backup: Path) -> bool:
    """Whether a merge's backup is what a finished merge keeps when the disk refused to give a real image back.

    A merge stopped before its end holds the files of the episodes it replaces too, or images alone: those are then
    settled by the same rule, the one every merge follows.

    Args:
        backup: The ``.merge_backup`` folder.

    Returns:
        Whether every file of it is an image, all its folders being read.
    """
    if backup.is_symlink():
        return False
    files, unread = list_tree_entries(backup)
    return bool(files) and not unread and all(_is_image(one) for one in files)


def keep_images_alone(backup: Path) -> None:
    """Remove from a finished merge's backup all but its images: the episodes it replaced are not to come back.

    Args:
        backup: The ``.merge_backup`` folder.

    Raises:
        OSError: A file could not be removed.
    """
    for file in list_tree_entries(backup)[0]:
        if not _is_image(file):
            file.unlink()


def settle_image_backup(backup: Path, dest: Path, moved_back: Callable[[Path, Path], None] | None = None) -> bool:
    """Try again to give back the images a merge kept, then remove the backup: it blocks its show's next merge.

    Args:
        backup: A backup that holds images alone (:func:`holds_images_alone`).
        dest: The show's library folder.
        moved_back: As :func:`restore_real_images` takes it.

    Returns:
        Whether it is gone; ``False`` leaves every image it still holds.
    """
    if not restore_real_images(backup, dest, moved_back):
        return False
    try:
        # What is left is broken, of the video, or replaced by a real one: what a merge removes with its backup.
        for file in list_tree_entries(backup)[0]:
            file.unlink()
    except OSError as exc:
        log.warning("merge_image_backup_not_removed", backup=str(backup), error=str(exc))
        return False
    return remove_emptied_tree(backup)


def _is_image(file: Path) -> bool:
    """Whether a file of a backup is an image, an interrupted copy of one left out.

    Args:
        file: It.

    Returns:
        Whether it is.
    """
    return file.suffix.lower() in IMAGE_SUFFIXES and not file.is_symlink() and not is_merge_landing(file)


def _place_of(image: Path, backup: Path, dest: Path) -> Path | None:
    """Say where an image a merge moved away goes back, when nothing shows the same thing.

    Args:
        image: It.
        backup: The merge's backup.
        dest: The show's library folder, merged.

    Returns:
        Its former place, or beside the file its episode has now; ``None`` for the image of an episode's file that no
        longer is, which goes with it.

    Raises:
        OSError: A folder could not be listed.
    """
    span = episode_name_span(image.name) if SEASON_DIR_RE.match(image.parent.name) else None
    if span is None:
        return dest / image.relative_to(backup)
    season = dest / image.parent.relative_to(backup)
    if not season.is_dir():
        return None
    for video in sorted(season.iterdir()):
        if (
            video.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and not is_trailer_filename(video.name)
            and episode_name_span(video.name) == span
        ):
            return video.with_name(f"{video.stem}-thumb{image.suffix}")
    return None


def _images_below(folder: Path) -> list[Path]:
    """List the image files below a folder, links left out.

    Args:
        folder: The folder.

    Returns:
        Them, in order.

    Raises:
        OSError: The folder could not be listed.
    """
    return sorted(
        one
        for one in folder.rglob("*")
        if one.suffix.lower() in IMAGE_SUFFIXES and not one.is_symlink() and one.is_file()
    )


def _readable(image: Path) -> bool:
    """Whether the disk gives a file whole.

    Args:
        image: The file.

    Returns:
        Whether it does.
    """
    try:
        with image.open("rb") as file:
            while file.read(1 << 20):
                pass
    except OSError:
        return False
    return True


def _shown_alike(image: Path, source: Path, dest: Path) -> list[Path]:
    """List the library's images of what a staged one shows.

    Args:
        image: The staged image.
        source: The staged show.
        dest: Its library folder.

    Returns:
        Them.

    Raises:
        OSError: A folder could not be listed.
    """
    if image.parent == source:
        season = season_of_poster(image.name)
        if season is not None:
            return season_posters(dest, season)
        kind = next((kind for kind in _KINDS if image.name in artwork_names([image.name], kind)), None)
        return [dest / name for name in _named(dest, kind)] if kind is not None else []
    season = season_number_from_dir(image.parent.name) if SEASON_DIR_RE.match(image.parent.name) else None
    span = episode_name_span(image.name)
    if season is None or span is None:
        return []
    return [one for place in season_folders(dest, season) for one in episode_images(place, span)]
