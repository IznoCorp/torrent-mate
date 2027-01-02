"""Generic file-backed JSON cache with per-entry TTL.

Extracted from ``keywords_cache.py`` to serve as a shared primitive for
TMDB video responses, YouTube search results, and any future cached data.

Cache file format: a JSON object where each key maps to::

    {
        "value":       <any JSON-serialisable value>,
        "cached_at":   "2026-04-23T03:12:04.123456",  # UTC ISO 8601
        "ttl_seconds": 86400
    }

Entries with ``cached_at`` older than ``ttl_seconds`` are treated as cache
misses. Writes are atomic: temp file + ``os.replace``.

Concurrent-write safety (I7):
``set`` and ``invalidate`` hold an exclusive advisory lock on a
sibling ``.lock`` file for the duration of their read-modify-write cycle via
``fcntl.flock(LOCK_EX | LOCK_NB)`` with a bounded retry loop.  The lock
prevents two concurrent processes (e.g. a cron pipeline and a manual CLI
invocation) from interleaving their read-modify-write cycles and silently
dropping each other's entries.  On non-Unix platforms (Windows) the ``fcntl``
module is absent and best-effort atomic writes are used instead.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import warnings
from datetime import UTC as UTC  # re-exported: other modules import it from here
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

from personalscraper.logger import get_logger

logger = get_logger(__name__)

T = TypeVar("T")

# ---------------------------------------------------------------------------
# fcntl import — optional, not available on Windows
# ---------------------------------------------------------------------------
try:
    import fcntl as _fcntl

    _FCNTL_AVAILABLE = True
except ImportError:  # pragma: no cover — Windows only
    _fcntl = None  # type: ignore[assignment]
    _FCNTL_AVAILABLE = False
    warnings.warn(
        "fcntl is unavailable on this platform — JsonTTLCache will use best-effort atomic writes without a file lock.",
        stacklevel=1,
    )

# Bounded lock-acquisition parameters — match state.py for consistency.
_LOCK_MAX_ATTEMPTS = 3
_LOCK_RETRY_SLEEP_SEC = 0.5


def check_ttl(
    cached_at: datetime,
    ttl_seconds: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Return True if ``cached_at`` is within ``ttl_seconds`` of ``now``.

    Shared helper used by both ``JsonTTLCache`` and
    ``scraper/keywords_cache.py`` so TTL arithmetic has a single source of
    truth. All datetimes must be timezone-aware (UTC recommended).

    A naive ``cached_at`` is promoted to UTC via ``replace(tzinfo=UTC)``.
    **WARNING for legacy callers**: this works correctly only when the naive
    timestamp was *written* in UTC. ``keywords_cache.py`` historically wrote
    naive *local* timestamps via ``datetime.now().isoformat()``; on non-UTC
    machines, calling this helper directly with such timestamps would
    misrepresent them and produce a wrong elapsed duration (especially across
    DST boundaries). ``keywords_cache`` therefore converts local-naive
    timestamps to UTC-aware values *before* calling ``check_ttl()`` by
    preserving the naive-local elapsed duration explicitly. New caches should
    write UTC-aware timestamps natively (as ``JsonTTLCache.set()`` does).

    Args:
        cached_at: Timestamp stored alongside the cached value. Aware values
            recommended; naive values are treated as UTC (see warning above).
        ttl_seconds: Entry lifetime in seconds (``0`` means always expired).
        now: Override for ``datetime.now(UTC)`` in tests. Must be aware if
            provided.

    Returns:
        ``True`` if the entry is still fresh (elapsed < ttl_seconds),
        ``False`` otherwise.
    """
    if cached_at.tzinfo is None:
        cached_at = cached_at.replace(tzinfo=UTC)
    current = now if now is not None else datetime.now(UTC)
    return (current - cached_at).total_seconds() < ttl_seconds


def _is_over(entry: dict[str, Any]) -> bool:
    """Say whether an entry's lifetime ended.

    Args:
        entry: The entry as the file holds it.

    Returns:
        Whether it did; ``False`` for one that cannot be read, which its own reading reports.
    """
    try:
        return not check_ttl(datetime.fromisoformat(str(entry["cached_at"])), int(entry["ttl_seconds"]))
    except (KeyError, ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Shared persistence primitives
#
# Single source of truth for the corrupt-backup / load / atomic-save cycle
# reused by both ``JsonTTLCache`` (below) and ``scraper/keywords_cache.py``
# (MECHANICAL-DUP-03). Each caller supplies its own ``logger`` and
# ``event_prefix`` so log event names stay caller-specific
# (``json_ttl_cache_*`` vs ``keywords_cache_*``).
# ---------------------------------------------------------------------------


def backup_corrupt_json(path: Path, *, logger: Any, event_prefix: str, reason: str) -> None:
    """Copy a backing file aside before it is overwritten by a fresh save.

    Without this, a parse failure followed by a write silently destroys every
    prior entry. The backup keeps a forensic copy at
    ``<stem>.corrupt-<unix_ts><suffix>`` (preserving the original suffix so the
    file remains recognisable as a JSON cache).

    Args:
        path: Path to the (corrupt) backing file to preserve.
        logger: Structlog-style logger to emit warnings/errors on.
        event_prefix: Event-name prefix (e.g. ``"json_ttl_cache"``).
        reason: Short tag used in the log (e.g. ``parse_error:JSONDecodeError``).
    """
    # Compute event names outside the log calls (static-safe form for the
    # logging convention: literal-or-variable event name, kwargs for data).
    backed_up_event = event_prefix + "_corrupt_backup"
    failed_event = event_prefix + "_corrupt_backup_failed"
    try:
        # Include the original suffix so the forensic copy is recognisable.
        ts = int(time.time())
        backup = path.with_name(f"{path.stem}.corrupt-{ts}{path.suffix}")
        shutil.copy(path, backup)
        logger.warning(
            backed_up_event,
            original=str(path),
            backup=str(backup),
            reason=reason,
        )
    except OSError as exc:
        logger.error(
            failed_event,
            path=str(path),
            error=str(exc),
            reason=reason,
            exc_info=True,
        )


def load_json_dict(path: Path, *, logger: Any, event_prefix: str) -> dict[str, Any]:
    """Read ``path`` and return its parsed dict-of-dict entries.

    Returns an empty dict if the file does not exist or cannot be parsed. On a
    parse error (or a non-object root), the corrupt file is backed up to a
    sibling ``<stem>.corrupt-<ts><suffix>`` before returning ``{}``.

    ``OSError`` (broken mount, EBUSY, stale NFS handle) does NOT trigger a
    backup because the file is likely intact but temporarily inaccessible;
    creating ``.corrupt-*`` files on every transient I/O hiccup would flood the
    directory.  Mirrors the pattern used by ``state.py:_load``.

    Args:
        path: Path to the backing JSON file.
        logger: Structlog-style logger to emit warnings/errors on.
        event_prefix: Event-name prefix (e.g. ``"json_ttl_cache"``).

    Returns:
        Parsed JSON dict (only dict-valued entries kept); empty dict on any error.
    """
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            backup_corrupt_json(path, logger=logger, event_prefix=event_prefix, reason="root_not_object")
            return {}
        return {k: v for k, v in raw.items() if isinstance(v, dict)}
    except (json.JSONDecodeError, ValueError) as exc:
        # Corrupt JSON — back up the file before the next write overwrites it.
        backup_corrupt_json(path, logger=logger, event_prefix=event_prefix, reason=f"parse_error:{type(exc).__name__}")
        load_failed_event = event_prefix + "_load_failed"
        logger.error(
            load_failed_event,
            path=str(path),
            error=str(exc),
            hint="starting with empty cache",
            exc_info=True,
        )
        return {}
    except OSError as exc:
        # Transient I/O error (broken mount, EBUSY, stale NFS handle).
        # Do NOT backup — the file is likely healthy but temporarily unreachable.
        read_failed_event = event_prefix + "_read_failed"
        logger.warning(
            read_failed_event,
            path=str(path),
            errno=exc.errno,
            error=str(exc),
            exc_info=True,
        )
        return {}


def atomic_write_json(path: Path, data: Any) -> None:
    """Write ``data`` to ``path`` via a temp file + ``os.replace``.

    The write is atomic on POSIX systems: the temp file is fully written and
    flushed before ``os.replace`` performs the rename, so no reader can observe
    a partial write. On failure the orphaned temp file is unlinked and the
    original ``OSError`` is re-raised.

    Args:
        path: Destination backing file.
        data: JSON-serialisable object to persist.

    Raises:
        OSError: If the temp file cannot be created or the replace fails.
    """
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=parent,
        suffix=".tmp",
        delete=False,
    ) as tmp:
        json.dump(data, tmp, ensure_ascii=False, indent=2)
        tmp_path = tmp.name

    try:
        os.replace(tmp_path, path)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class JsonTTLCache:
    """Generic file-backed key/value cache with per-entry TTL.

    Stores arbitrary JSON-serialisable values. Each entry carries its own
    ``ttl_seconds`` so callers can mix short-lived and long-lived entries
    in the same backing file.

    Atomic writes are implemented via ``tempfile.NamedTemporaryFile`` +
    ``os.replace`` — the backing file is never left partially written.

    Read-modify-write operations (``set``, ``invalidate``) hold
    an exclusive ``fcntl`` advisory lock on a sibling ``.lock`` file for the
    duration of the operation so concurrent processes cannot drop entries.

    Attributes:
        _path: Absolute Path to the backing JSON file.
        _lock_path: Path to the advisory lock file (sibling ``.lock``).
    """

    def __init__(self, path: Path) -> None:
        """Initialize the cache backed by ``path``.

        The file and its parent directory are created on the first ``set()``
        call.

        Args:
            path: Absolute path to the backing JSON file.
        """
        self._path = path
        self._lock_path = path.with_suffix(".lock")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, key: str) -> Any | None:
        """Return the cached value or ``None`` on miss / expiry.

        Args:
            key: Cache key string.

        Returns:
            The stored value, or ``None`` if the key is absent, the entry
            has expired, or the backing file cannot be parsed.
        """
        return self._live(key, self._load().get(key))

    def under(self, prefix: str) -> dict[str, Any]:
        """Return every live entry whose key starts with a prefix.

        Args:
            prefix: The prefix.

        Returns:
            Their values by key, in the order they were first written.
        """
        found = {key: self._live(key, entry) for key, entry in self._load().items() if key.startswith(prefix)}
        return {key: value for key, value in found.items() if value is not None}

    @staticmethod
    def _live(key: str, entry: dict[str, Any] | None) -> Any | None:
        """Read an entry's value while it holds.

        Args:
            key: Its key, which the log names.
            entry: The entry as the file holds it.

        Returns:
            Its value; ``None`` when it is absent, malformed or expired.
        """
        if entry is None:
            return None

        try:
            cached_at = datetime.fromisoformat(str(entry["cached_at"]))
            ttl_seconds = int(entry["ttl_seconds"])
        except (KeyError, ValueError, TypeError) as exc:
            logger.warning("json_ttl_cache_entry_malformed", key=key, error=str(exc))
            return None

        if not check_ttl(cached_at, ttl_seconds):
            return None

        return entry.get("value")

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        """Write or overwrite a cache entry atomically, and take away those whose time is over.

        Acquires an exclusive advisory lock on the sibling ``.lock`` file for
        the duration of the read-modify-write cycle so concurrent processes do
        not drop each other's entries.

        Args:
            key: Cache key string.
            value: JSON-serialisable value to store.
            ttl_seconds: Entry lifetime in seconds from now.
        """

        def _write(data: dict[str, Any]) -> None:
            for one in [name for name, entry in data.items() if _is_over(entry)]:
                del data[one]
            data[key] = {
                "value": value,
                "cached_at": datetime.now(UTC).isoformat(),
                "ttl_seconds": ttl_seconds,
            }

        self._locked_update(_write)

    def invalidate(self, key: str) -> None:
        """Remove a single entry from the cache.

        A no-op if the key does not exist.

        Args:
            key: Cache key to remove.
        """

        def _remove(data: dict[str, Any]) -> None:
            data.pop(key, None)

        self._locked_update(_remove)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _acquire_lock(self, lock_fh: Any) -> None:
        """Acquire an exclusive non-blocking flock with a bounded retry budget.

        Mirrors the pattern from ``TrailerStateStore._acquire_lock`` in
        ``trailers/state.py`` (C7 fix).  Attempts ``_LOCK_MAX_ATTEMPTS`` times
        with ``_LOCK_RETRY_SLEEP_SEC`` between each attempt.

        Args:
            lock_fh: Open file handle to the ``.lock`` sibling file.

        Raises:
            OSError: If the lock cannot be acquired within the retry budget.
        """
        assert _fcntl is not None  # caller gates on _FCNTL_AVAILABLE
        for attempt in range(_LOCK_MAX_ATTEMPTS):
            try:
                _fcntl.flock(lock_fh, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                return  # Lock acquired.
            except OSError:
                # LOCK_NB raises BlockingIOError (OSError subclass) when the
                # lock is held by another process.
                if attempt < _LOCK_MAX_ATTEMPTS - 1:
                    time.sleep(_LOCK_RETRY_SLEEP_SEC)
        # Budget exhausted — surface as an OSError so the caller degrades
        # gracefully (skip locking, still write best-effort).
        raise OSError(
            f"json_ttl_cache: could not acquire lock on {self._lock_path} after {_LOCK_MAX_ATTEMPTS} attempts"
        )

    def _locked_update(self, mutate: Any) -> None:
        """Read the backing file, apply ``mutate(data)``, and write back.

        Acquires the exclusive advisory lock before reading so the full
        read-modify-write cycle is serialised against concurrent processes.
        Falls back to unlocked best-effort on non-Unix platforms or when the
        lock cannot be acquired.

        Args:
            mutate: Callable that mutates the ``data`` dict in place.  The
                return value is ignored; side effects on ``data`` are used.
        """
        if _FCNTL_AVAILABLE and _fcntl is not None:
            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with self._lock_path.open("a") as lock_fh:
                    try:
                        self._acquire_lock(lock_fh)
                    except OSError:
                        # Could not acquire lock — fall back to best-effort.
                        logger.warning(
                            "json_ttl_cache_lock_failed",
                            lock_path=str(self._lock_path),
                            hint="falling back to unlocked write",
                        )
                        data = self._load()
                        mutate(data)
                        self._atomic_save(data)
                        return
                    try:
                        data = self._load()
                        mutate(data)
                        self._atomic_save(data)
                    finally:
                        _fcntl.flock(lock_fh, _fcntl.LOCK_UN)
            except OSError as exc:
                # Lock-file open / UNLOCK failures — best-effort write.
                logger.warning(
                    "json_ttl_cache_lock_error",
                    lock_path=str(self._lock_path),
                    error=str(exc),
                    hint="falling back to unlocked write",
                )
                data = self._load()
                mutate(data)
                self._atomic_save(data)
        else:
            # Best-effort on non-Unix platforms.
            data = self._load()
            mutate(data)
            self._atomic_save(data)

    def _load(self) -> dict[str, Any]:
        """Read the backing file and return its parsed contents.

        Thin wrapper over the shared :func:`load_json_dict` primitive so the
        corrupt-backup / parse / transient-I/O handling has a single source of
        truth (MECHANICAL-DUP-03).

        Returns:
            Parsed JSON dict; empty dict on any error.
        """
        return load_json_dict(self._path, logger=logger, event_prefix="json_ttl_cache")

    def _atomic_save(self, data: dict[str, Any]) -> None:
        """Write ``data`` to the backing file via temp file + os.replace.

        Thin wrapper over the shared :func:`atomic_write_json` primitive.

        Args:
            data: Dict to serialise as JSON.

        Raises:
            OSError: If the temp file cannot be created or the replace fails.
        """
        atomic_write_json(self._path, data)
