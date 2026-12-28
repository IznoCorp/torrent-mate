"""macOS-specific I/O advisory hint for the long reads (index scan, piece hashing).

:func:`disable_cache` issues ``fcntl(fd, F_NOCACHE, 1)`` on Darwin, which causes
pages read through that fd to bypass the unified buffer cache entirely: the bytes
are hashed once and the result persisted, so the page cache contributes nothing
after the read.

``F_NOCACHE`` (decimal 48) takes a single integer argument, which Python's ``fcntl``
passes correctly on arm64; ``F_RDADVISE`` takes a struct pointer through a variadic
prototype and is refused with ``ENOTTY`` there. ``os.posix_fadvise`` does not exist on
Darwin.

On non-Darwin platforms the function is a no-op: it never raises.
"""

from __future__ import annotations

import platform

# F_NOCACHE is a macOS-only fcntl command code (decimal 48, from <sys/fcntl.h>).
# When set to 1, pages read through the fd bypass the unified buffer cache.
_F_NOCACHE: int = 48

# ---------------------------------------------------------------------------
# Platform detection — performed once at import time so the hot path (inside
# the scan loop) pays zero runtime overhead after each call.
# ---------------------------------------------------------------------------
_IS_DARWIN: bool = platform.system() == "Darwin"


def disable_cache(fd: int) -> None:
    """Disable UBC caching on this fd for read-once operations.

    Issues ``fcntl(fd, F_NOCACHE, 1)`` on Darwin.  Pages read through this fd
    bypass the unified buffer cache entirely — appropriate for fingerprint
    head/tail reads where the bytes are hashed once and the digest stored in
    the indexer DB.  The page cache contributes nothing after the read is done,
    so letting macOS populate it wastes RAM and competes with Plex / n8n
    working sets.

    Unlike ``F_RDADVISE`` (which has an arm64 variadic-ABI issue documented in
    the module docstring), ``F_NOCACHE`` takes a single int argument and works
    correctly through Python's ``fcntl`` extension on arm64 Darwin — verified
    empirically on macOS 14.5 (see ACC-NTFS-B1 in audit/13-ntfs-cache-
    pressure.md).

    On non-Darwin platforms this function is a **no-op** — it returns
    immediately without any system call.  It will never raise
    :exc:`ImportError` and will never raise at runtime regardless of the host
    OS.

    Args:
        fd: An open file descriptor (as returned by ``os.open``).  Must refer
            to a regular readable file on Darwin; on non-Darwin the value is
            ignored entirely.

    Returns:
        ``None``.  Silently swallows ``OSError`` and ``ValueError`` so that
        cache-bypass failure never breaks the surrounding read path.
    """
    if not _IS_DARWIN:
        return
    try:
        import fcntl as _fcntl  # noqa: PLC0415 — fcntl exists on POSIX only

        _fcntl.fcntl(fd, _F_NOCACHE, 1)
    except (OSError, ValueError):
        # Advisory only — never propagate failures to the caller's read path.
        return
