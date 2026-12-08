"""Read-rate throttling for the indexer scanner.

DESIGN §11.6: an optional ``indexer.scan.read_rate_mb_per_sec`` setting caps
the bandwidth used by fingerprint and mediainfo reads to avoid starving
co-resident processes (Plex, Time Machine, etc.) on shared spinning disks.

The throttle itself is :class:`~personalscraper.core.read_throttle.TokenBucket`.
This module holds the one instance the scanner's read sites consult.

A single :class:`~personalscraper.core.read_throttle.TokenBucket` instance is
shared across every scanner worker thread (see
:func:`personalscraper.indexer.scanner.__init__.scan`).  When the configured
rate is ``None``, ``acquire`` is a near-zero-cost passthrough — no lock is taken
on the fast path.

Active-bucket lookup
--------------------

Read sites in :mod:`personalscraper.indexer.fingerprint` and
:mod:`personalscraper.indexer.mediainfo` cannot easily receive a bucket
parameter without a sweeping signature change across the scanner package.
Instead, ``scan()`` calls :func:`set_active_bucket` once before spawning
workers, and the read sites call :func:`acquire` which dereferences the
process-global bucket.  Workers spawned by ``ThreadPoolExecutor`` share the
same module reference, so the bucket is implicitly shared.

Tests use the same API: instantiate a :class:`TokenBucket` (optionally with
a fake clock and sleep injection), call :func:`set_active_bucket`, exercise
the read site, then :func:`set_active_bucket(None)` to reset.
"""

from __future__ import annotations

import threading

from personalscraper.core.read_throttle import TokenBucket

# ---------------------------------------------------------------------------
# Process-wide active bucket
# ---------------------------------------------------------------------------

_active_bucket: TokenBucket | None = None
_active_bucket_lock = threading.Lock()


def set_active_bucket(bucket: TokenBucket | None) -> None:
    """Install the bucket consulted by :func:`acquire`.

    ``scan()`` calls this once at the start of a scan run (before spawning
    worker threads) and again with ``None`` at the end to clear state.
    Tests use the same hook to install a deterministic bucket and to
    restore the default ``None`` state after each test.

    Args:
        bucket: The bucket to install, or ``None`` to disable throttling.
    """
    global _active_bucket
    with _active_bucket_lock:
        _active_bucket = bucket


def get_active_bucket() -> TokenBucket | None:
    """Return the currently installed bucket, or ``None`` if none is set."""
    with _active_bucket_lock:
        return _active_bucket


def acquire(n_bytes: int) -> None:
    """Acquire ``n_bytes`` tokens from the active bucket if one is set.

    No-op when no bucket is installed (the common case in production runs
    where ``read_rate_mb_per_sec`` is ``None`` and in any test that does
    not exercise the throttle path).

    Args:
        n_bytes: Number of bytes the caller is about to read.
    """
    bucket = _active_bucket  # snapshot — avoids holding the install-lock
    if bucket is None:
        return
    bucket.acquire(n_bytes)
