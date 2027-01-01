"""The one rule that tells whether two spellings of a path name the same place, for the guards.

An accented folder has two Unicode spellings: composed (NFC, the accented letter as one code point) and
decomposed (NFD, the bare letter followed by a combining accent). The dispatch writes the composed name
it built, an HFS+ disk lists it decomposed, and a root typed in the configuration may be either, so one
path can even mix both forms. A guard that compares the bytes then misses the obligation recorded on the
folder it is asked about, and lets it go. Every guard compares through :func:`path_key` instead, applied
to the asked path and to every stored path alike: the seed-obligation lookups and the library folder lock
(:func:`personalscraper.lock._library_folder_key`); the files' footprint
(:func:`personalscraper.acquire.file_footprint.folded`) folds its resolved path with :func:`fold_text`.

:func:`exists_in_any_form` is the one function here that reads the disk: it says whether a stored path names
something that is there, on a disk that keeps names in the bytes it was given (a Linux one) as on one that
folds them (APFS, HFS+).

The case is folded as well: the library's disks are case-insensitive, and a guard that folds can only keep
more, never less. The consequence is accepted: on a case-sensitive volume, two folders whose names differ
only by letter case are one path here, so an obligation on either vetoes both, and their locks exclude
each other.
"""

from __future__ import annotations

import errno
import os
import unicodedata
from pathlib import PurePath, PurePosixPath


def fold_text(text: str) -> str:
    """Return *text* in the guards' one spelling: composed, case-folded, composed again.

    The second composition is not idle: case folding can leave a decomposed sequence (U+01F0, a "j" with
    a caron, folds to "j" followed by a combining caron), so a single pass would answer a string that is
    no longer in the form it was asked to be in.

    Args:
        text: A path's text, as written.

    Returns:
        The text composed (NFC), case-folded, and composed (NFC) again.
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())


def after_prefix(name: str, prefix: str, *, any_case: bool = False) -> str | None:
    """Return what follows *prefix* in *name*, as *name* writes it, both read in one spelling.

    THE ONE WAY TO CUT A NAME BY THE LENGTH OF ANOTHER. One accented name is longer decomposed than composed, and a
    disk lists either: cut by the other's length, a file loses letters of its own. The cut never falls between a
    letter and its combining mark.

    Args:
        name: The name to cut, in any spelling.
        prefix: What it should start with, in any spelling.
        any_case: Whether the letter case is ignored too.

    Returns:
        The rest of *name*, untouched; ``None`` when *name* does not start with *prefix*.
    """

    def read(text: str) -> str:
        """The one spelling both are compared in."""
        return fold_text(text) if any_case else unicodedata.normalize("NFC", text)

    wanted = read(prefix)
    for at in range(len(name) + 1):
        inside = at < len(name) and unicodedata.category(name[at]).startswith("M")
        if not inside and read(name[:at]) == wanted:
            return name[at:]
    return None


def one_spelling(name: str) -> bool:
    """Say whether a name has one Unicode spelling: composed and decomposed, it is the same bytes.

    A program that compares the bytes of a name it keeps composed with those an HFS+ disk lists, decomposed whatever
    was written, finds only the names this holds for.

    Args:
        name: A file's name, or a title.

    Returns:
        ``False`` for one with an accent, whichever form it is in.
    """
    return unicodedata.normalize("NFC", name) == unicodedata.normalize("NFD", name)


def path_key(path: str | PurePath) -> str:
    """Return *path* in the one spelling the guards compare: absolute, collapsed and folded.

    Nothing is read from the disk and no link is followed: a stored path is compared as written, it may
    name a folder that is gone or a disk that is not mounted, and both sides of a comparison must go
    through the same pure function.

    Args:
        path: A path; a relative one is read from the working directory.

    Returns:
        :func:`fold_text` of the path made absolute with ``.`` and ``..`` collapsed.
    """
    return fold_text(os.path.normpath(os.path.abspath(str(path))))


def is_same_or_under(candidate: str | PurePath, root: str | PurePath) -> bool:
    """Say whether *candidate* is *root* or lies below it, whatever the spelling of either.

    Compared by whole components, so ``/a/Film`` holds ``/a/Film/x`` but neither ``/a/Film-bis`` nor
    ``/a/Films``.

    Args:
        candidate: The path placed, a stored one or an asked one.
        root: The path it is placed against.

    Returns:
        ``True`` when *candidate*, spelt by :func:`path_key`, starts with every component of *root*.
    """
    root_parts = PurePosixPath(path_key(root)).parts
    return PurePosixPath(path_key(candidate)).parts[: len(root_parts)] == root_parts


def rebased(candidate: str | PurePath, root: str | PurePath, new_root: str | PurePath) -> str | None:
    """Return where *candidate* lies once the folder *root* is renamed *new_root*.

    What is below the root keeps its own spelling; nothing is read from the disk.

    Args:
        candidate: A stored path.
        root: The folder before its rename, in any spelling :func:`is_same_or_under` holds for the same.
        new_root: The folder after it.

    Returns:
        The path under *new_root*; ``None`` when *candidate* does not lie in *root*.
    """
    if not is_same_or_under(candidate, root):
        return None
    below = PurePosixPath(os.path.normpath(os.path.abspath(str(candidate)))).parts
    return str(PurePosixPath(str(new_root)).joinpath(*below[len(PurePosixPath(path_key(root)).parts) :]))


#: The errors that mean "nothing there", the only ones read as absent; any other propagates.
_ABSENT = frozenset({errno.ENOENT, errno.ENOTDIR})


def _stat(path: str) -> None:
    """Stat *path*, following links, as :meth:`pathlib.Path.exists` does.

    Args:
        path: The path to stat.

    Raises:
        OSError: The stat's own error, absent or not.
    """
    os.stat(path)


def _listdir(path: str) -> list[str]:
    """List the names in the directory *path*, as the disk holds them.

    Args:
        path: The directory to list.

    Returns:
        Its entries' names.

    Raises:
        OSError: The listing's own error, absent or not.
    """
    return os.listdir(path)


def _is_there(path: str) -> bool:
    """Say whether *path*, spelt exactly so, exists.

    Args:
        path: The path to stat.

    Returns:
        ``True`` when the stat succeeds, ``False`` when it answers ENOENT or ENOTDIR.

    Raises:
        OSError: Any other error of the stat (EACCES, EIO, ENAMETOOLONG...): unknown is not absent.
    """
    try:
        _stat(path)
    except OSError as exc:
        if exc.errno in _ABSENT:
            return False
        raise
    return True


def exists_in_any_form(path: str | PurePath) -> bool:
    """Say whether *path* exists on the disk under any spelling :func:`fold_text` holds for the same.

    Reads the disk. The path is asked as spelt first. When it misses, it is walked from its root one
    component at a time: the component as spelt is followed when it is there, and so is every name of
    its parent's listing whose fold is the component's (a byte-exact disk may hold both forms). So a row that
    names a folder composed finds it on a disk that holds it decomposed and keeps no fold of its own.

    Args:
        path: A path, absolute or read from the working directory, not collapsed (``..`` is followed as
            the disk follows it).

    Returns:
        ``True`` when some spelling of the path exists, ``False`` only when, at some component, nothing
        exists under any spelling.

    Raises:
        OSError: Any error of a stat or of a listing other than ENOENT and ENOTDIR (EACCES, EIO,
            ENAMETOOLONG...), so that a guard reading it refuses rather than call a path absent.
    """
    text = str(path) if os.path.isabs(str(path)) else os.path.join(os.getcwd(), str(path))
    if _is_there(text):
        return True
    parts = PurePosixPath(text).parts
    candidates = [parts[0]]
    for part in parts[1:]:
        wanted = fold_text(part)
        following: list[str] = []
        for parent in candidates:
            child = os.path.join(parent, part)
            spelt = _is_there(child)
            if spelt:
                following.append(child)
            # A byte-exact disk may hold the component in both forms, the rest of the path under either:
            # every sibling of the same fold is followed, the one found as spelt with them. A parent that
            # will not list, its child found as spelt, keeps that one: the walk knew no more before.
            try:
                names = _listdir(parent)
            except OSError as exc:
                if spelt or exc.errno in _ABSENT:
                    continue
                raise
            following.extend(os.path.join(parent, name) for name in names if name != part and fold_text(name) == wanted)
        if not following:
            return False
        candidates = following
    return True
