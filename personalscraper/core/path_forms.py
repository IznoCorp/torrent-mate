"""The one rule that tells whether two spellings of a path name the same place, for the guards.

An accented folder has two Unicode spellings: composed (NFC, the accented letter as one code point) and
decomposed (NFD, the bare letter followed by a combining accent). The dispatch writes the composed name
it built, an HFS+ disk lists it decomposed, and a root typed in the configuration may be either, so one
path can even mix both forms. A guard that compares the bytes then misses the obligation recorded on the
folder it is asked about, and lets it go. Every guard compares through :func:`path_key` instead, applied
to the asked path and to every stored path alike: the seed-obligation lookups and the library folder lock
(:func:`personalscraper.lock._library_folder_key`); the files' footprint
(:func:`personalscraper.acquire.file_footprint.folded`) folds its resolved path with :func:`fold_text`.

The case is folded as well: the library's disks are case-insensitive, and a guard that folds can only keep
more, never less. The consequence is accepted: on a case-sensitive volume, two folders whose names differ
only by letter case are one path here, so an obligation on either vetoes both, and their locks exclude
each other.
"""

from __future__ import annotations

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
