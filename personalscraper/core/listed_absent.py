"""The one positive reading that an entry is gone from a disk: its parent lists, and lacks it.

A stat answering « no such file » is not proof: an NTFS ghost entry (macFUSE, an NFC/NFD
inconsistency) is listed by its directory yet cannot be stat'd nor unlinked, and a disk that dropped
off its volume answers « no such file » for everything under its stale mount path. Only a listing
that succeeds and lacks the name says the entry went. The library deletion (``app/library/deleting``)
and the drain of a deletion event (``indexer/drift``) both read it here, so they cannot drift apart.
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path


def listed_absent(path: Path, root: Path) -> bool:
    """Read, positively, that *path* is no longer below *root*.

    The parent of *path* lists without error and no name in it is *path*'s, compared NFC and
    casefolded. A parent that is itself gone (« no such file » on its listing) is read the same way
    one level up, never above *root*. Any other answer — a listing refused, a name listed that does
    not resolve (a ghost) — is not read as gone.

    Args:
        path: The entry, below *root*.
        root: The highest directory listed (a disk's mount point).

    Returns:
        ``True`` only when a listing at or below *root* shows the entry (or one of its parents) absent.
    """
    child = path
    while root in child.parents:
        try:
            names = os.listdir(child.parent)
        except FileNotFoundError:
            child = child.parent
            continue
        except OSError:
            return False
        wanted = _spelling(child.name)
        return all(_spelling(one) != wanted for one in names)
    return False


def _spelling(name: str) -> str:
    """Fold *name* the way the disks compare names: NFC, then casefolded.

    Args:
        name: A directory entry's name.

    Returns:
        The folded name.
    """
    return unicodedata.normalize("NFC", name).casefold()
