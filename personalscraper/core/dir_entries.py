"""What an entry of a listing is, answered as ``Path`` answers it.

A listing knows the type of each name without asking the disk again, and only a symbolic link is asked. But
``os.DirEntry`` raises for a link that loops on itself, where ``Path`` says « neither a file nor a folder »: one such
link would have failed the reading of its whole folder.
"""

from __future__ import annotations

import os

__all__ = ["is_dir_entry", "is_file_entry"]


def is_file_entry(entry: os.DirEntry[str]) -> bool:
    """Say whether an entry is a file, or a link to one.

    Args:
        entry: The entry of a listing.

    Returns:
        Whether it is; no for a link that leads nowhere.
    """
    try:
        return entry.is_file()
    except OSError:
        return False


def is_dir_entry(entry: os.DirEntry[str]) -> bool:
    """Say whether an entry is a folder, or a link to one.

    Args:
        entry: The entry of a listing.

    Returns:
        Whether it is; no for a link that leads nowhere.
    """
    try:
        return entry.is_dir()
    except OSError:
        return False
