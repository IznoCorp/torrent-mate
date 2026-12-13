"""Pure config-introspection helpers for the configuration service.

Side-effect-free helpers over a config directory: content hashing and the
``local.json5`` shadow computation. They perform no request work.
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def _sha256(path: Path) -> str:
    """Return the hex-encoded SHA-256 digest of *path* contents.

    Args:
        path: Absolute path to a file.

    Returns:
        64-character lowercase hex string.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _compute_shadowed_keys(owned_keys: list[str], local_keys_set: set[str]) -> list[str]:
    """Return the subset of *owned_keys* that are overridden by local.json5.

    Args:
        owned_keys: Keys owned by a specific file.
        local_keys_set: Keys present in local.json5.

    Returns:
        Sorted list of keys present in both sets.
    """
    return sorted(set(owned_keys) & local_keys_set)
