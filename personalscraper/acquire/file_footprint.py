"""Which paths deleting a client entry's files would touch, and whether another entry holds any of them.

One rule for every deletion of a torrent with its files: the operator's « Retirer de qBittorrent »
(:mod:`personalscraper.app.trackers.removal`) and the reswitch of a dead grab
(:mod:`personalscraper.acquire._reswitch`). A rooted entry's footprint is its content path; a rootless
one's (a multi-file torrent with no root folder, whose content path is its save folder) is its own
files, listed by the client when it can, else its whole save folder; an entry with no known location
touches everywhere. Unsure is wide, and wider keeps.

Paths are compared resolved, Unicode-composed and case-folded: the filesystem is case-insensitive, and
macOS and NTFS reach one accented folder under a composed (NFC) or a decomposed (NFD) name.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.path_forms import fold_text
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem

log = get_logger("acquire.file_footprint")

#: A footprint no location bounds: it overlaps every other.
ANYWHERE: Final = ("/",)


def folded(path: Path) -> str:
    """Return *path* made comparable to a library root: resolved, Unicode-composed and case-folded.

    The filesystem is case-insensitive, macOS and NTFS reach one accented folder under a composed (NFC)
    or a decomposed (NFD) name, and a guard errs towards keeping files: two paths that differ only by
    letter case or by Unicode form are the same path here. The text is folded by the guards' one rule
    (:func:`~personalscraper.core.path_forms.fold_text`); unlike the seed-obligation lookups, the path is
    resolved first, as a client's path may reach the library through a link.

    Args:
        path: A path, existing or not.

    Returns:
        Its resolved text, composed and case-folded.
    """
    return fold_text(str(path.resolve()))


def is_inside(inner: str, outer: str) -> bool:
    """Say whether the folded path *inner* is *outer* or sits below it.

    Args:
        inner: A folded path.
        outer: A folded path.

    Returns:
        ``True`` when *inner* is *outer* or a descendant of it.
    """
    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def overlaps(path: Path, root: str) -> bool:
    """Say whether deleting *path* could touch the library disk *root*.

    It does when the path is the root or below it (library media), and when the root is below the path
    (a folder that holds a disk).

    Args:
        path: The path to place.
        root: A folded library root.

    Returns:
        ``True`` when either contains the other.
    """
    path_folded = folded(path)
    return is_inside(path_folded, root) or is_inside(root, path_folded)


def overlap(one: Sequence[str], other: Sequence[str]) -> bool:
    """Say whether two footprints share a path: one of either is the other's, inside it, or above it.

    Args:
        one: Folded paths.
        other: Folded paths.

    Returns:
        ``True`` when deleting the one could touch the other.
    """
    return any(is_inside(a, b) or is_inside(b, a) for a in one for b in other)


def is_rootless(item: TorrentItem) -> bool:
    """Say whether a torrent's content path is its save folder (a multi-file torrent with no root folder).

    Args:
        item: A client entry.

    Returns:
        ``True`` when the content path, folded, is the save path.
    """
    return (
        item.content_path is not None
        and bool(item.save_path)
        and folded(item.content_path) == folded(Path(item.save_path))
    )


class FileFootprints:
    """Reads entries' footprints from one client, asking each entry's files at most once.

    Built for one deletion: the client's file lists are cached for its lifetime.

    Attributes:
        _client: The download client; its ``list_files``, when it has one, lists an entry's files.
        _listings: The files the client listed for each entry, by lower-case hash.
    """

    def __init__(self, client: object) -> None:
        """Wire the reader to the client.

        Args:
            client: The download client.
        """
        self._client = client
        self._listings: dict[str, tuple[tuple[str, int], ...]] = {}

    def held_elsewhere(self, asked: TorrentItem, leaving: Iterable[str], listed: Iterable[TorrentItem]) -> bool:
        """Say whether an entry that stays in the client holds any of the files deleting *asked*'s would take.

        Args:
            asked: The entry whose files deletion would take.
            leaving: The lower-case hashes of every entry leaving with it.
            listed: Every entry the client holds, whoever's.

        Returns:
            ``True`` when the files must stay.
        """
        gone = set(leaving)
        footprint = self.footprint(asked)
        # The client lists a rootless entry's files only when its folder could touch ours: one call each.
        return any(
            overlap(footprint, self.footprint(item, listing=False)) and overlap(footprint, self.footprint(item))
            for item in listed
            if item.hash.lower() not in gone
        )

    def footprint(self, item: TorrentItem, *, listing: bool = True) -> tuple[str, ...]:
        """Return the folded paths deleting *item*'s files would touch.

        A rooted entry's content path; a rootless one's own files, listed by the client when it can, else
        its whole save folder; an entry with no known location, everywhere. Unsure is wide: wider keeps.

        Args:
            item: A client entry.
            listing: ``False`` takes a rootless entry's whole folder without asking the client its files.

        Returns:
            Folded paths.
        """
        if item.content_path is None:
            return (folded(Path(item.save_path)),) if item.save_path else ANYWHERE
        if not is_rootless(item):
            return (folded(item.content_path),)
        folder = Path(item.save_path)
        names = self.files_of(item.hash) if listing else []
        if not names:
            return (folded(folder),)
        return tuple(folded(folder / name) for name in names)

    def same_files(self, one: TorrentItem, other: TorrentItem) -> bool:
        """Say whether the client lists the same files, of the same sizes, for two entries.

        Args:
            one: A client entry.
            other: Another.

        Returns:
            ``True`` only when both lists are known, non-empty and equal.
        """
        listed = self._listing(one.hash)
        return bool(listed) and listed == self._listing(other.hash)

    def files_of(self, info_hash: str) -> list[str]:
        """List an entry's files, relative to its save folder, when the client can say them.

        Args:
            info_hash: The entry's hash.

        Returns:
            The relative paths; empty when the client lists no files or does not answer.
        """
        return [name for name, _size in self._listing(info_hash)]

    def _listing(self, info_hash: str) -> tuple[tuple[str, int], ...]:
        """Ask the client an entry's files once, through its ``list_files`` when it has one.

        Args:
            info_hash: The entry's hash.

        Returns:
            Its ``(relative path, size)`` pairs, sorted; empty when the client lists no files or does not
            answer.
        """
        key = info_hash.lower()
        if key not in self._listings:
            self._listings[key] = self._ask_files(info_hash)
        return self._listings[key]

    def _ask_files(self, info_hash: str) -> tuple[tuple[str, int], ...]:
        """Ask the client an entry's files.

        Args:
            info_hash: The entry's hash.

        Returns:
            The sorted ``(relative path, size)`` pairs; empty when the client lists none or does not answer.
        """
        list_files = getattr(self._client, "list_files", None)
        if list_files is None:
            return ()
        try:
            return tuple(sorted((str(name), int(size)) for name, size in list_files(info_hash)))
        except Exception as exc:  # noqa: BLE001 — fail-safe: an unlisted entry is judged as unknown
            log.warning("acquire.file_footprint.files_unlisted", info_hash=info_hash, error=type(exc).__name__)
            return ()
