"""The images a library holds stay when its medium is filed again: one rule for a film replaced and a show merged.

A real image of the library, or one nothing can judge, is a person's choice or a provider's: the one a filing brings
gives way to it. It takes an empty place alone, a broken image's, or one the application took from the video. « The last
arrival is kept » is said of the videos. Whatever an image is named: every name Plex reads counts, and an episode's
image is known by its episode's number.

Only the SAME medium comes here: a filing into a folder whose sheet names another one, or none, is refused before
anything moves (``_identity.py``).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

from personalscraper.core.artwork_naming import ARTWORK_KIND_RES, IMAGE_SUFFIXES, artwork_names, season_of_poster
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
from personalscraper.episode_names import episode_span
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, is_merge_landing, season_number_from_dir
from personalscraper.scraper.episode_manager import may_be_another_special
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
    "images_brought",
    "keep_images_alone",
    "keep_real_images",
    "restore_real_images",
    "settle_image_backup",
]

log = get_logger("dispatcher.images")

#: What the library holds that an image of the staging never replaces.
_KEPT: Final = (ImageState.REAL, ImageState.UNREAD)


def carry_real_images(parked: Path, dest: Path) -> None:
    """Move the replaced film's images into its new copy, over those the new copy brought.

    A move that fails changes nothing of the replacement, nor of the images of another kind.

    Args:
        parked: The replaced copy, parked.
        dest: The new copy, in place.
    """
    for kind in ARTWORK_KIND_RES:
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
    held = {name: image_state(parked / name, decode=True) for name in _named(parked, kind)}
    # The real ones first, and of them a bare name (``poster.jpg``): a person's or another tool's.
    kept = sorted(
        (name for name, state in held.items() if state in _KEPT),
        key=lambda name: (held[name] is not ImageState.REAL, "-" in name),
    )
    if not kept:
        return
    brought = {name: judged(dest / name) for name in _named(dest, kind)}
    # « Poster.JPG » and « poster.jpg » are one file on the disks the library lies on.
    spelled = {name.casefold(): name for name in brought}
    taken: set[str] = set()
    for name in kept:
        place = spelled.get(name.casefold(), name)
        if len(kept) == 1 and place not in brought:
            # The new copy's own name is kept when it has one: it goes by the title its video now bears.
            place = next((one for one in brought if Path(one).suffix.lower() == Path(name).suffix.lower()), name)
        known = brought.get(place)
        take_place(parked / name, dest / place, known=known, only_free=known is None, gives_way=known is not None)
        taken.add(place)
        log.info("replace_image_carried", image=str(dest / place), judged=held[name] is ImageState.REAL)
    for name, known in brought.items():
        if name not in taken:
            drop_image(dest / name, known, gives_way=True)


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

    Only the staging is written to. A staged image goes when the library shows the same thing for real. An episode's
    gives its place to a copy of the library's image, and so does an empty place: the merge moves the former episode
    away with all it goes with. An image of the library that cannot be read cannot be copied: it stays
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
        theirs = dest / image.relative_to(source)
        if _season_dir_of(image, source) is None or episode_span(image.name) is None:
            known = judged(image, image_state)
            alike = _shown_alike(image, source, dest) or ([theirs] if os.path.lexists(theirs) else [])
            held, state = best_of(alike, decode=True)
            if state in _KEPT and drop_image(image, known, gives_way=True):
                log.info("merge_library_image_kept", image=image.name, kept=str(held), staged=known.state.value)
                continue
        if os.path.lexists(theirs) and not _readable(theirs):
            image.unlink()
            stay.add(theirs)
            log.warning("merge_image_not_written_over", image=str(theirs))
    return frozenset(stay)


def _keep_episode_images(season_dir: Path, entries: list[Path], dest: Path, stay: set[Path]) -> None:
    """Copy into a staged season the images the library holds of its episodes, over those it brings.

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
        span = episode_span(video.name)
        theirs = [
            one
            for held in library
            for one in (held.get(span, []) if span is not None else [])
            if not may_be_another_special(video.name, _named_as_video(one, video.suffix))
        ]
        if span is None or not theirs:
            continue
        stay.update(one for one in theirs if not _readable(one))
        held = {one: image_state(one, decode=True) for one in theirs if one not in stay}
        ours = {
            one: judged(one)
            for one in staged.get(span, [])
            if not may_be_another_special(video.name, _named_as_video(one, video.suffix))
        }
        spelled = {one.name.casefold(): one for one in ours}
        taken: set[Path] = set()
        kept = [one for one, state in held.items() if state in _KEPT]
        for one in sorted(kept, key=lambda one: held[one] is not ImageState.REAL):
            named = f"{video.stem}{'-thumb' if one.stem.endswith('-thumb') else ''}{one.suffix}"
            place = spelled.get(named.casefold(), video.with_name(named))
            if place in taken:
                continue
            try:
                content = one.read_bytes()
            except OSError as exc:
                log.warning("merge_image_not_kept", image=str(one), error=str(exc))
                stay.add(one)
                continue
            place_image(place, content, known=ours.get(place), gives_way=place in ours)
            taken.add(place)
            log.info("merge_library_image_kept", image=place.name, kept=str(one))
        if taken:
            for one, known in ours.items():
                if one not in taken:
                    drop_image(one, known, gives_way=True)


def images_brought(source: Path) -> frozenset[bytes]:
    """Tell the images a filing brings from any other, by their content.

    Args:
        source: The staged show, merged.

    Returns:
        The digest of each; one that cannot be read is left out.
    """
    try:
        return frozenset(digest for one in _images_below(source) if (digest := _digest(one)) is not None)
    except OSError:
        return frozenset()


def _digest(image: Path) -> bytes | None:
    """Digest a file.

    Args:
        image: The file.

    Returns:
        It; ``None`` when it cannot be read.
    """
    try:
        return hashlib.sha256(image.read_bytes()).digest()
    except OSError:
        return None


def restore_real_images(
    backup: Path,
    dest: Path,
    moved_back: Callable[[Path, Path], None] | None = None,
    brought: frozenset[bytes] = frozenset(),
) -> bool:
    """Put back, once a show is merged, the real images its merge moved away.

    A person may have put one there while the merge ran, which copies for minutes: the backup then holds the only copy.
    It takes the place of nothing, of a broken image, of one of the video and of the one the merge brought; any other
    came since, and stays.

    Args:
        backup: The merge's backup.
        dest: The show's library folder, merged.
        moved_back: Called with the former and the new place of each image put back.
        brought: What the merge brought (:func:`images_brought`).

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
            digests = {one: _digest(one) for one in alike if os.path.lexists(one)}
            own = _digest(image)
            if own is not None and own in digests.values():
                continue
            shown, state = best_of(digests, decode=True)
            if state in _KEPT and any(image_state(one) in _KEPT and digests[one] not in brought for one in digests):
                continue
            place = free if shown is None else shown
            if place.suffix.lower() != image.suffix.lower():
                place = place.with_suffix(image.suffix)
            known = judged(shown) if shown is not None else None
            place.parent.mkdir(parents=True, exist_ok=True)
            take_place(image, place, known=known if place == shown else None, gives_way=place == shown)
            if moved_back is not None:
                moved_back(image, place)
            if shown is not None and known is not None and place != shown:
                drop_image(shown, known, gives_way=True)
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
        Its former place, or beside the file its episode has now; ``None`` for the image of an episode no file of the
        season is any more, which goes with it.

    Raises:
        OSError: A folder could not be listed.
    """
    span = episode_span(image.name) if SEASON_DIR_RE.match(image.parent.name) else None
    if span is None:
        return dest / image.relative_to(backup)
    season = dest / image.parent.relative_to(backup)
    if not season.is_dir():
        return None
    videos = [
        video
        for video in sorted(season.iterdir())
        if video.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and not is_trailer_filename(video.name)
        and episode_span(video.name) == span
    ]
    for video in videos:
        if not may_be_another_special(video.name, _named_as_video(image, video.suffix)):
            return video.with_name(f"{video.stem}-thumb{image.suffix}")
    # Of a special's number, and maybe of none of its files: AT A DOUBT AN IMAGE IS KEPT, under the name it had.
    return season / image.name if videos else None


def _named_as_video(image: Path, ending: str = ".mkv") -> str:
    """The name an episode's image has in common with its video.

    Args:
        image: It.
        ending: The extension of the video it is compared with; the same for two images.

    Returns:
        The name of the video it would be beside.
    """
    return f"{image.stem.removesuffix('-thumb')}{ending}"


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


def _season_dir_of(image: Path, show: Path) -> int | None:
    """The season of the folder an image is in.

    Args:
        image: It.
        show: Its show's folder.

    Returns:
        It; ``None`` for one that lies in no season's folder.
    """
    if image.parent == show or not SEASON_DIR_RE.match(image.parent.name):
        return None
    return season_number_from_dir(image.parent.name)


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
    poster_of = season_of_poster(image.name)
    if poster_of is not None and (image.parent == source or _season_dir_of(image, source) == poster_of):
        return season_posters(dest, poster_of)
    if image.parent == source:
        kind = next((kind for kind in ARTWORK_KIND_RES if image.name in artwork_names([image.name], kind)), None)
        return [dest / name for name in _named(dest, kind)] if kind is not None else []
    season = _season_dir_of(image, source)
    span = episode_span(image.name)
    if season is None or span is None:
        return []
    return [
        one
        for place in season_folders(dest, season)
        for one in episode_images(place, span)
        if not may_be_another_special(_named_as_video(image), _named_as_video(one))
    ]
