"""Torrent family base — TorrentItem dataclass, TorrentSource and TorrentLimits value objects.

Implements DESIGN §5.1.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from personalscraper.api.torrent._layout import TorrentLayout
from personalscraper.conf.models.api_config import ProductionScope
from personalscraper.core.tags import RATIO_TAG_PREFIX, SEED_ONLY, SEED_PURE
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.conf.models.api_config import ClientScope, TorrentScope

log = get_logger("api.torrent.scope")

# Maximum bencode nesting depth. A legitimate ``.torrent`` is shallow
# (top-level dict → info dict → a few lists); anything deeper is adversarial
# and could blow the Python recursion stack (Md2 hardening).
_MAX_BENCODE_DEPTH = 100


class TorrentErrorCode(StrEnum):
    """Why a client refuses a torrent: a closed set the interface words (the contract's ``Download.errorCode``).

    The client's own text is never served: it can carry a tracker URL (and its passkey) and it is
    in the client's language, not the reader's. The mappers log it and keep only the code.
    """

    CLIENT_ERROR = "client_error"
    MISSING_FILES = "missing_files"
    LOCAL_ERROR = "local_error"
    TRACKER_ERROR = "tracker_error"
    OTHER = "other"


@dataclass
class TorrentItem:
    """A torrent tracked by a torrent client.

    Attributes:
        hash: Torrent info hash.
        name: Torrent display name.
        size_bytes: Total size in bytes.
        progress: Download progress (0.0 to 1.0).
        state: Current torrent state (e.g. "uploading", "pausedUP").
        content_path: Filesystem path to torrent content.
        category: Torrent category label, if any.
        tags: List of tag labels (default ``[]``).
        added_on: Timestamp when the torrent was added.
        ratio: Seed ratio (uploaded / downloaded). 0.0 if never seeded.
            Used by ``ingest`` to enforce ``config.ingest.min_ratio``.
        save_path: Absolute path to the torrent's save directory on disk
            (default ``""``). Populated by the qBittorrent mapper from the
            ``save_path`` field in ``torrents/info``.
        download_path: The folder the client writes the torrent's data to while it is
            incomplete (qBittorrent's incomplete folder, ``download_path`` in
            ``torrents/info``), or ``""`` when the client does not state one (default
            ``""``).
        completion_on: Unix timestamp of completion, or ``None`` if never
            completed (default ``None``). qBittorrent returns 0 or -1 for
            never-completed — the mapper normalizes values ≤ 0 to ``None``.
        error_code: Why the client reports the torrent as errored, as a closed
            :class:`TorrentErrorCode` (qBittorrent ``error`` / ``missingFiles`` states), or ``None`` when the
            torrent is healthy.
            Surfaced so a broken torrent (data vanished on disk, tracker error) is
            VISIBLE (§8) instead of bucketed as a neutral "in client" state. The
            client's own text is logged by the mapper, never carried.
        swarm_seeds: The number of complete copies (seeds) the tracker reports in
            the swarm, or ``None`` when the client does not expose it. Populated by
            the qBittorrent mapper from ``num_complete`` in ``torrents/info``.
            ``0`` means a dead swarm (no seed available); it distinguishes an
            unreachable release from one that is merely downloading slowly, which
            the auto-reswitch (reswitch #342) needs to decide whether to switch to
            another release. Optional + defaulted so every existing caller and
            mapper stays source-compatible.
        eta_seconds: Estimated seconds until completion, or ``None`` when unknown.
        download_speed: Current download speed in bytes per second, or ``None``
            when the client does not serve it (default ``None``). Populated by the
            qBittorrent mapper from ``dlspeed`` in ``torrents/info``. ``0`` means the torrent is
            not advancing, which the watcher uses to keep it out of the quiescence gate's count.
        seeding_time_s: Seconds the client reports the torrent as really seeded
            (qBittorrent ``seeding_time``), or
            ``None`` when absent or negative. The seed-obligation sweep reads it
            instead of guessing from the completion date.
        uploaded_bytes: Total bytes uploaded for this torrent over its lifetime, as the
            client reports it, or ``None`` when the client does not serve it (default
            ``None``). qBittorrent ``uploaded``.
        downloaded_bytes: Total bytes downloaded for this torrent over its lifetime, or
            ``None`` when not served (default ``None``). qBittorrent ``downloaded``.
        upload_speed: Current upload speed in bytes per second, or ``None`` when not
            served (default ``None``); a genuine ``0`` means « not uploading ». qBittorrent
            ``upspeed``.
        swarm_leechers: The number of incomplete copies (leechers) the tracker reports in
            the swarm, or ``None`` when unknown (default ``None``). qBittorrent
            ``num_incomplete``.
        tracker_url: The announce URL of the tracker the client is using for this torrent,
            or ``None`` when it reports none (default ``None``). qBittorrent ``tracker``.
            It usually embeds the account's passkey: it stays out of ``repr`` (so out of
            logs and tracebacks) and is only ever compared by host, never logged or served.
    """

    hash: str
    name: str
    size_bytes: int
    progress: float
    state: str
    content_path: Path | None = None
    category: str | None = None
    tags: list[str] = field(default_factory=list)
    added_on: datetime | None = None
    ratio: float = 0.0
    save_path: str = ""
    download_path: str = ""
    completion_on: int | None = None
    error_code: TorrentErrorCode | None = None
    swarm_seeds: int | None = None
    # Estimated seconds until completion, as the client reports it. None when
    # unknown (qBit sentinel 8640000, or absent).
    eta_seconds: int | None = None
    # Current download speed in bytes per second, as the client reports it. None
    # when unknown (field not served by the client); a genuine 0 means « not
    # advancing » and is distinct from None.
    download_speed: int | None = None
    seeding_time_s: int | None = None
    # The T3 facts of a client entry (K5). All None unless the client serves them.
    uploaded_bytes: int | None = None
    downloaded_bytes: int | None = None
    upload_speed: int | None = None
    swarm_leechers: int | None = None
    # Carries the account's passkey: repr=False keeps it out of logs and tracebacks.
    tracker_url: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class TorrentSource:
    """Discriminated torrent source (D1/§5.1).

    Attributes:
        magnet: Magnet URI string.
        file_bytes: Raw ``.torrent`` file bytes.
    """

    magnet: str | None = None
    file_bytes: bytes | None = None

    def __post_init__(self) -> None:
        """Validate exactly one field is set.

        Empty-but-present values (``magnet=""`` / ``file_bytes=b""``) are treated
        as *not set* (Md4): an empty magnet or zero-byte ``.torrent`` carries no
        usable source, so the exactly-one invariant rejects neither/both AND
        empty values.

        Raises:
            ValueError: Both or neither (incl. empty) fields are set.
        """
        # ``or None`` collapses falsy empties ("" / b"") to None for the check.
        has_magnet = (self.magnet or None) is not None
        has_bytes = (self.file_bytes or None) is not None
        if has_magnet == has_bytes:
            raise ValueError("TorrentSource requires exactly one of magnet or file_bytes")

    @classmethod
    def from_magnet(cls, uri: str) -> TorrentSource:
        """Build from magnet URI.

        Args:
            uri: Magnet URI string.

        Returns:
            TorrentSource with magnet set.
        """
        return cls(magnet=uri)

    @classmethod
    def from_file(cls, data: bytes) -> TorrentSource:
        """Build from raw .torrent bytes.

        Args:
            data: Raw ``.torrent`` file bytes.

        Returns:
            TorrentSource with file_bytes set.
        """
        return cls(file_bytes=data)

    @cached_property
    def info_hash(self) -> str:
        """Derive info_hash from source (D6).

        Returns:
            Lowercase hex SHA-1 info_hash.

        Raises:
            ValueError: Cannot extract hash.
        """
        if self.magnet is not None:
            return _parse_magnet_hash(self.magnet)
        assert self.file_bytes is not None
        return _bencode_info_hash(self.file_bytes)


@dataclass(frozen=True)
class TorrentLimits:
    """Transfer limits for a newly added torrent (D2/§5.1).

    All fields optional; all-None = no-op. Passing a non-None instance to a
    client without TorrentLimiter raises UnsupportedCapabilityError (D8).

    Attributes:
        ratio: Stop seeding at this upload/download ratio.
        seed_time_minutes: Stop seeding after N minutes.
        up_bytes_per_s: Upload cap in bytes/s.
        down_bytes_per_s: Download cap in bytes/s.
    """

    ratio: float | None = None
    seed_time_minutes: int | None = None
    up_bytes_per_s: int | None = None
    down_bytes_per_s: int | None = None


def is_own(item: TorrentItem, scope: ClientScope | None) -> bool:
    """Say whether a torrent is this instance's, by where the client files it.

    The one rule of ownership in a shared client: every reader of it goes through this.

    Args:
        item: A torrent of the client.
        scope: The instance's scope; ``None`` = the whole client (today).

    Returns:
        ``True`` without a scope; under production's, unless the torrent's category is a
        sandbox's; under a sandbox's, when it is that category.
    """
    if scope is None:
        return True
    category = getattr(item, "category", None)
    if isinstance(scope, ProductionScope):
        return not in_sandbox(category, scope.sandbox_categories)
    return category == scope.category


def client_name(client: object) -> str:
    """Name a torrent client, as its errors name it.

    Args:
        client: The client.

    Returns:
        Its ``provider_name`` (``qbittorrent``), ``torrent_client`` for one that declares none.
    """
    # Read on the class: a mock answers any attribute, a real client declares it.
    name = getattr(type(client), "provider_name", None)
    return name if isinstance(name, str) else "torrent_client"


def scoped(items: Iterable[TorrentItem], scope: ClientScope | None) -> list[TorrentItem]:
    """Keep the torrents an instance owns in a shared client.

    Args:
        items: Torrents as listed by the client.
        scope: The instance's scope; ``None`` = the whole client (today).

    Returns:
        The items :func:`is_own` keeps, in the client's order.
    """
    return [item for item in items if is_own(item, scope)]


def in_sandbox(category: str | None, sandbox_categories: tuple[str, ...]) -> bool:
    """Tell whether a torrent's category is a sandbox's, or a qBittorrent subcategory of one.

    Args:
        category: The torrent's category; ``None`` or empty = uncategorised, which is prod's.
        sandbox_categories: The categories that belong to the sandboxes.

    Returns:
        True when *category* equals a sandbox category or lies under it (``tm-dev/x``; the
        prefix is ``tm-dev/``, so ``tm-devX`` is not under ``tm-dev``).
    """
    if not category:
        return False
    return any(category == s or category.startswith(s + "/") for s in sandbox_categories)


def is_ratio(item: TorrentItem) -> bool:
    """Say whether a torrent is kept for the ratio alone (RWK), whichever environment added it.

    Args:
        item: A torrent of the client.

    Returns:
        Whether one of its tags starts with ``rwk-``; ``False`` for a torrent whose tags were not read.
    """
    return any(tag.startswith(RATIO_TAG_PREFIX) for tag in getattr(item, "tags", None) or [])


def triage_skip_reason(item: TorrentItem, scope: ClientScope | None) -> str | None:
    """Say why an instance's triage must leave a torrent alone, if it must.

    The one rule every triage reader (ingest, watcher, sort guard, deferred
    listing, cross-seed source selection) applies. Unscoped (v0 prod), the
    legacy rule: a ``seed-pure`` torrent is skipped. Scoped, ``seed-pure`` is not
    read, as every torrent a sandbox adds may carry it for v0, and ``seed-only``
    (a cross-seed) is read beside the instance tags. A sandbox triages a torrent
    of its category that carries every instance tag; production triages every
    torrent outside the sandboxes, tagged or not. A ratio torrent (:func:`is_ratio`) is
    never triaged, whatever the scope.

    Args:
        item: A torrent of the client.
        scope: The instance's scope; ``None`` = the whole client (today).

    Returns:
        ``None`` when the torrent is to be triaged; else the reason code:
        ``"seed_pure"`` (unscoped), ``"not_own"`` (scoped, not this instance's), ``"ratio"`` (kept
        for the ratio alone) or ``"seed_only"`` (scoped, an own cross-seed).
    """
    # Read defensively: a degenerate provider response may omit the tags (then
    # the torrent carries none) or carry ``None``.
    tags = getattr(item, "tags", None) or []
    if scope is None:
        if is_ratio(item):
            return "ratio"
        return "seed_pure" if SEED_PURE in tags else None
    if not is_own(item, scope):
        return "not_own"
    tagged = all(tag in tags for tag in scope.instance_tags)
    if not tagged and not isinstance(scope, ProductionScope):
        return "not_own"
    if is_ratio(item):
        return "ratio"
    if tagged and SEED_ONLY in tags:
        return "seed_only"
    return None


def tags_to_take(item: TorrentItem, scope: ClientScope | None) -> list[str]:
    """Return the tags production puts on a torrent it takes that was added by hand.

    Args:
        item: A torrent production is taking.
        scope: The instance's scope.

    Returns:
        Production's instance tags the torrent does not carry; empty under any other scope, whose
        torrents carry theirs from the add.
    """
    if not isinstance(scope, ProductionScope):
        return []
    return [tag for tag in scope.instance_tags if tag not in item.tags]


class HashLookup(Protocol):
    """The slice of a torrent client a by-hash reader needs."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents matching *hashes* (any state)."""
        ...


class WholeHashLookup(Protocol):
    """Capability: a by-hash lookup that leaves the client's own scope aside.

    A client built scoped answers :meth:`HashLookup.get_by_hashes` with its own torrents alone, so a
    hash another instance holds would read as absent. :func:`lookup_scoped` reads through this
    instead, to tell the two apart.
    """

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents matching *hashes*, whoever's they are."""
        ...


class WholeHashLister(Protocol):
    """Capability: the hash of every entry the client holds, whoever's, scope aside."""

    def get_all_hashes_whole(self) -> set[str]:
        """Return the hash of every entry the client holds, the other instances' included."""
        ...


def whole_hashes(client: object) -> set[str]:
    """List the hash of every entry the client holds, whoever's: the other instances' included.

    A scoped client's ``get_all_hashes`` answers its own torrents alone, so a guard that asks « is it in the
    client » or « does another entry hold these files » reads through this. A client with no scope to leave
    aside (no ``get_all_hashes_whole``) lists everything through ``get_all_hashes``. Looked up on the class: a
    mock answers any attribute, a real client declares it.

    Args:
        client: A client answering ``get_all_hashes``, and ``get_all_hashes_whole`` when it is scoped.

    Returns:
        The hashes, in the client's own case.

    Raises:
        Exception: Whatever the client raises when it cannot list.
    """
    if callable(getattr(type(client), "get_all_hashes_whole", None)):
        return cast("WholeHashLister", client).get_all_hashes_whole()
    return cast("TorrentLister", client).get_all_hashes()


def list_whole(client: object) -> list[TorrentItem]:
    """List every entry the client holds, whoever's: the other instances' included (for reading, never acting).

    Args:
        client: A client answering ``get_by_hashes`` and ``get_all_hashes``, and their ``_whole`` twins when scoped.

    Returns:
        Every entry of the whole client.

    Raises:
        Exception: Whatever the client raises when it cannot list.
    """
    hashes = whole_hashes(client)
    if callable(getattr(type(client), "get_by_hashes_whole", None)):
        return cast("WholeHashLookup", client).get_by_hashes_whole(hashes)
    return cast("HashLookup", client).get_by_hashes(hashes)


def lookup_scoped(
    client: HashLookup, hashes: set[str], scope: ClientScope | None
) -> tuple[list[TorrentItem], set[str]]:
    """Look up torrents by hash, keeping to the ones an instance owns.

    For the by-hash readers and writers fed from a store: a stored hash may name a
    torrent that now sits in another instance's category, which this instance must
    never pause, delete nor settle. Each such hash is logged and handed back apart,
    so a caller can tell « held by another instance » from « absent from the client ».

    Args:
        client: A client answering ``get_by_hashes``.
        hashes: The info hashes taken from a store.
        scope: The instance's scope; ``None`` = the whole client (today).

    Returns:
        ``(own, foreign)``: the torrents to act on, and the lowercase hashes found
        in the client that are not this instance's. With *scope* ``None`` it is
        ``(client.get_by_hashes(hashes), set())`` and nothing is logged.
    """
    # A scoped client lists its own torrents alone: the whole-client read is what shows a foreign one.
    # Looked up on the class: a mock answers any attribute, a real client declares it.
    whole = scope is not None and callable(getattr(type(client), "get_by_hashes_whole", None))
    items = cast("WholeHashLookup", client).get_by_hashes_whole(hashes) if whole else client.get_by_hashes(hashes)
    if scope is None:
        return list(items), set()
    own = scoped(items, scope)
    own_ids = {id(item) for item in own}
    foreign = {item.hash.lower() for item in items if id(item) not in own_ids}
    category = None if isinstance(scope, ProductionScope) else scope.category
    for info_hash in sorted(foreign):
        log.warning("torrent.scope.foreign_hash_skipped", info_hash=info_hash, category=category)
    return own, foreign


def scoped_hashes(client: TorrentLister, scope: ClientScope | None) -> set[str]:
    """Return the info hashes an instance owns in a shared client.

    Under a sandbox's scope a client that lists by category (:class:`CategoryLister`,
    qBittorrent) is asked for that category alone, so the request does not carry
    every hash of the shared client. A client without categories
    cannot filter server-side: it keeps the earlier path, listing its hashes and
    looking those torrents up, then keeping the scope's category. Production's
    scope takes that path too: it is every torrent but the sandboxes'.

    Args:
        client: A client answering ``get_all_hashes`` and ``get_by_hashes``, and
            ``get_by_category`` when it files torrents by category.
        scope: The instance's scope; ``None`` = the whole client (today).

    Returns:
        ``client.get_all_hashes()`` when *scope* is ``None`` (no per-torrent
        lookup); else the hashes of the torrents the instance owns.
    """
    from personalscraper.api.torrent._contracts import CategoryLister  # noqa: PLC0415 — _contracts imports this module

    if scope is None:
        return client.get_all_hashes()
    if not isinstance(scope, ProductionScope) and isinstance(client, CategoryLister):
        # The category is re-checked here: a client filter may match more than the exact category.
        return {item.hash for item in scoped(client.get_by_category(scope.category), scope)}
    hashes = client.get_all_hashes()
    if not hashes:
        return hashes
    return {item.hash for item in scoped(client.get_by_hashes(hashes), scope)}


def is_under_download_root(path: str, scope: TorrentScope) -> bool:
    """Say whether *path* lies under the scope's ``download_root``.

    Both sides are normalised (``..`` and a trailing slash cannot fool it). An empty
    path is never under the root.

    Args:
        path: A save path, as a client reports it.
        scope: The instance's scope.

    Returns:
        ``True`` when *path* is the root or below it.
    """
    return bool(path.strip()) and Path(os.path.normpath(path)).is_relative_to(
        Path(os.path.normpath(scope.download_root))
    )


def category_refusal(client: object, scope: ClientScope | None, *, check_save_path: bool = True) -> str | None:
    """Say why a scoped add must not be sent: its category is not what the scope assumes.

    The scope's category is never sent with a save path — the client's own category
    entry decides where the torrent lands. An add under a category the client does
    not define would land in the client's default save path, in the other
    instance's area. So before a scoped add the category must exist and file its
    torrents under the scope's ``download_root``. Fail closed: anything that cannot
    prove it refuses. Nothing is created.

    A client without categories is not asked and keeps its earlier
    path. Without a scope the client is not asked either, nor under production's,
    which files under no category.

    Args:
        client: The torrent client about to receive the add.
        scope: The instance's scope; ``None`` = the whole client (today).
        check_save_path: ``False`` for an add that sends its own explicit save path
            (the cross-seed injection): the category's save path then says nothing
            about where the data lands, and only the category's existence is checked.

    Returns:
        ``None`` when the add may proceed, else the refusal reason:
        ``category_missing`` (the client defines no such category) or
        ``category_save_path`` (its save path is not under ``download_root``).

    Raises:
        ApiError: The client could not be read; the add must not be sent either.
    """
    from personalscraper.api.torrent._contracts import CategoryReader  # noqa: PLC0415 — _contracts imports this module

    if scope is None or isinstance(scope, ProductionScope) or not isinstance(client, CategoryReader):
        return None
    categories = client.get_categories()
    if scope.category not in categories:
        log.warning("torrent.scope.category_missing", category=scope.category)
        return "category_missing"
    save_path = categories[scope.category]
    if check_save_path and not is_under_download_root(save_path, scope):
        log.warning(
            "torrent.scope.category_save_path_outside_root",
            category=scope.category,
            save_path=save_path,
            download_root=str(scope.download_root),
        )
        return "category_save_path"
    return None


def _parse_magnet_hash(uri: str) -> str:
    """Extract lowercase hex btih from a magnet URI.

    Supports both BEP-9 btih encodings:

    * 40-char hex (``urn:btih:<40 hex>``) — returned lower-cased verbatim.
    * 32-char base32 (``urn:btih:<32 base32>``) — base32-decoded to 20 raw
      bytes then hex-encoded (lower-case). Case-insensitive per RFC 4648.

    Args:
        uri: Magnet URI string.

    Returns:
        Lowercase hex info_hash.

    Raises:
        ValueError: No btih parameter found.
    """
    m = re.search(r"urn:btih:([0-9a-fA-F]{40})", uri)
    if m:
        return m.group(1).lower()
    # Base32 btih (BEP-9): exactly 32 chars from the RFC 4648 base32 alphabet.
    m = re.search(r"urn:btih:([A-Za-z2-7]{32})(?![A-Za-z2-7])", uri)
    if m:
        return base64.b32decode(m.group(1).upper()).hex()
    raise ValueError(f"Cannot extract btih from magnet URI: {uri!r}")


def _bencode_str(data: bytes, pos: int) -> tuple[bytes, int]:
    """Read a bencoded byte-string (``<len>:<bytes>``) starting at ``pos``.

    Used to read the *keys* of the top-level dict structurally (C1) — never
    relies on scanning for a substring inside arbitrary value bytes.

    Args:
        data: Full bencode bytes.
        pos: Index of the leading length digit.

    Returns:
        A ``(value, end)`` pair: the decoded byte-string and the index one past
        it.

    Raises:
        ValueError: Not a string here, or the declared length overruns the buffer.
    """
    if pos >= len(data) or not (b"0" <= data[pos : pos + 1] <= b"9"):
        raise ValueError(f"expected a bencoded string at {pos}")
    col = data.index(b":", pos)
    length = int(data[pos:col])
    start = col + 1
    end = start + length
    if end > len(data):
        raise ValueError("bencode string truncated")
    return data[start:end], end


def _bencode_info_hash(data: bytes) -> str:
    """SHA-1 of the top-level ``info`` dict inside a .torrent file (D6, C1).

    Walks the top-level bencoded dictionary *structurally* — confirming the
    leading ``d`` token, then reading each ``key/value`` pair where the key is a
    bencoded byte-string and the value spans ``_bencode_end``. The hash is taken
    over the raw bytes of the value whose key is exactly ``b"info"`` at the top
    level. A substring ``4:info`` buried inside a sibling value (e.g. a tracker-
    or user-controlled ``comment``/``announce`` field) is therefore ignored —
    fixing the flat ``data.find(b"4:info")`` info-hash forgery/crash bug.

    Args:
        data: Raw ``.torrent`` bytes.

    Returns:
        Lowercase hex SHA-1 of the ``info`` value.

    Raises:
        ValueError: Not a bencoded dict, malformed bencode, or no top-level
            ``info`` key.
    """
    if data[:1] != b"d":
        raise ValueError("not a bencoded dict")
    pos = 1
    while pos < len(data) and data[pos : pos + 1] != b"e":
        key, pos = _bencode_str(data, pos)
        value_start = pos
        value_end = _bencode_end(data, value_start)
        if key == b"info":
            return hashlib.sha1(data[value_start:value_end]).hexdigest()
        pos = value_end
    raise ValueError("No 'info' key in .torrent bencode")


def _bencode_end(data: bytes, pos: int, depth: int = 0) -> int:
    """Return index one past end of bencoded value at pos.

    Args:
        data: Full bencode bytes.
        pos: Start position of a value.
        depth: Current nesting depth (recursion guard, Md2).

    Returns:
        First byte after the value.

    Raises:
        ValueError: Unknown token, truncated data, out-of-bounds string length,
            or nesting beyond ``_MAX_BENCODE_DEPTH``.
    """
    if depth > _MAX_BENCODE_DEPTH:
        raise ValueError("bencode nesting too deep")
    if pos >= len(data):
        raise ValueError("bencode truncated")
    tok = data[pos : pos + 1]
    if tok in (b"d", b"l"):
        pos += 1
        while True:
            if pos >= len(data):
                raise ValueError("bencode truncated")
            if data[pos : pos + 1] == b"e":
                break
            pos = _bencode_end(data, pos, depth + 1)
        return pos + 1
    if tok == b"i":
        return data.index(b"e", pos + 1) + 1
    if b"0" <= tok <= b"9":
        col = data.index(b":", pos)
        end = col + 1 + int(data[pos:col])
        if end > len(data):
            raise ValueError("bencode string truncated")
        return end
    raise ValueError(f"Unknown bencode token {tok!r} at {pos}")


def _bencode_int(data: bytes, pos: int) -> tuple[int, int]:
    """Parse a bencoded integer at ``pos``, returning ``(value, next_pos)``.

    Args:
        data: Full bencode bytes.
        pos: Index of the leading ``i`` token.

    Returns:
        A ``(value, end)`` pair: the decoded integer and the index one past
        the closing ``e``.

    Raises:
        ValueError: Not an integer here, the integer is empty, or it is
            truncated (no closing ``e``).
    """
    if pos >= len(data) or data[pos : pos + 1] != b"i":
        raise ValueError(f"expected a bencoded integer at {pos}")
    try:
        end = data.index(b"e", pos + 1)
    except ValueError:
        raise ValueError(f"truncated bencoded integer at {pos}") from None
    if end == pos + 1:
        raise ValueError(f"empty bencoded integer at {pos}")
    return int(data[pos + 1 : end]), end + 1


def _parse_path_list(data: bytes, pos: int) -> tuple[list[bytes], int]:
    """Parse a bencoded list of byte-string path components.

    Args:
        data: Full bencode bytes.
        pos: Index of the leading ``l`` token of the path list.

    Returns:
        A ``(components, next_pos)`` pair: the list of byte-string components
        (one per path segment) and the index one past the closing ``e``.

    Raises:
        ValueError: Not a list here, or any component is not a byte-string.
    """
    if pos >= len(data) or data[pos : pos + 1] != b"l":
        raise ValueError(f"expected a bencoded list at {pos}")
    pos += 1
    components: list[bytes] = []
    while pos < len(data) and data[pos : pos + 1] != b"e":
        comp, pos = _bencode_str(data, pos)
        components.append(comp)
    pos += 1  # skip the closing 'e'
    return components, pos


def _parse_files_list(data: bytes, pos: int) -> tuple[list[tuple[str, int]], int]:
    """Parse the ``info.files`` list of file-entry dicts.

    Each file entry is a dict with at least ``length`` (int) and ``path``
    (list of byte-string components).  Extra keys are skipped silently via
    :func:`_bencode_end`.

    Args:
        data: Full bencode bytes.
        pos: Index of the leading ``l`` token of the files list.

    Returns:
        A ``(files, next_pos)`` pair: ordered list of ``(relative_path, size)``
        tuples and the index one past the closing ``e`` of the files list.

    Raises:
        ValueError: Malformed bencode, or a file entry missing ``length`` or
            ``path``.
    """
    if pos >= len(data) or data[pos : pos + 1] != b"l":
        raise ValueError(f"expected a bencoded list at {pos}")
    pos += 1
    files: list[tuple[str, int]] = []
    while pos < len(data) and data[pos : pos + 1] != b"e":
        # Each element is a dict: d...e
        if pos >= len(data) or data[pos : pos + 1] != b"d":
            raise ValueError(f"expected a bencoded dict in files list at {pos}")
        pos += 1  # skip the leading 'd'
        f_len: int | None = None
        f_path: list[bytes] | None = None
        while pos < len(data) and data[pos : pos + 1] != b"e":
            key_bytes, pos = _bencode_str(data, pos)
            if key_bytes == b"length":
                f_len, pos = _bencode_int(data, pos)
            elif key_bytes == b"path":
                f_path, pos = _parse_path_list(data, pos)
            else:
                # Skip unknown keys (e.g. "path.utf-8", "attr", "sha1").
                pos = _bencode_end(data, pos)
        pos += 1  # skip the closing 'e' of the file-entry dict
        if f_len is None or f_path is None:
            raise ValueError("file entry missing 'length' or 'path'")
        rel_path = "/".join(p.decode("utf-8") for p in f_path)
        files.append((rel_path, f_len))
    pos += 1  # skip the closing 'e' of the files list
    return files, pos


def _parse_info_walk(data: bytes, info_start: int, info_end: int) -> TorrentLayout:
    """Walk the ``info`` dict structurally and return a :class:`TorrentLayout`.

    Extracts ``name``, ``piece length``, ``files`` (multi-file) or ``length``
    (single-file), and optionally ``meta version``.  Skips unknown keys via
    :func:`_bencode_end`.

    Args:
        data: Full bencode bytes.
        info_start: Index of the leading ``d`` of the info dict.
        info_end: Index one past the closing ``e`` of the info dict.

    Returns:
        A populated TorrentLayout.

    Raises:
        ValueError: Missing required keys, malformed bencode, or empty file list.
    """
    pos = info_start + 1  # skip the leading 'd'
    name: str | None = None
    piece_length: int | None = None
    files: list[tuple[str, int]] | None = None
    single_length: int | None = None
    meta_version: int = 1

    while pos < info_end and data[pos : pos + 1] != b"e":
        key_bytes, pos = _bencode_str(data, pos)
        if key_bytes == b"name":
            val_bytes, pos = _bencode_str(data, pos)
            name = val_bytes.decode("utf-8")
        elif key_bytes == b"piece length":
            piece_length, pos = _bencode_int(data, pos)
        elif key_bytes == b"length":
            single_length, pos = _bencode_int(data, pos)
        elif key_bytes == b"meta version":
            meta_version, pos = _bencode_int(data, pos)
        elif key_bytes == b"files":
            files, pos = _parse_files_list(data, pos)
        else:
            pos = _bencode_end(data, pos)

    if name is None:
        raise ValueError("info dict missing 'name' key")
    if piece_length is None:
        raise ValueError("info dict missing 'piece length' key")

    if files is not None:
        if not files:
            raise ValueError("info.files list is empty")
        files_tuple: tuple[tuple[str, int], ...] = tuple(files)
        total_size = sum(size for _, size in files_tuple)
    elif single_length is not None:
        files_tuple = ((name, single_length),)
        total_size = single_length
    else:
        raise ValueError("info dict missing both 'files' and 'length' keys")

    return TorrentLayout(
        name=name,
        piece_length=piece_length,
        files=files_tuple,
        total_size=total_size,
        meta_version=meta_version,
    )


def parse_torrent_layout(data: bytes) -> TorrentLayout:
    """Parse a ``.torrent`` file's ``info`` dict into a :class:`TorrentLayout`.

    Walks the top-level bencode dict structurally (same pattern as
    :func:`_bencode_info_hash`) to locate the ``info`` dict, then extracts
    ``name``, ``piece length``, ``files`` (multi-file) or ``length``
    (single-file), and optionally ``meta version``.

    Args:
        data: Raw ``.torrent`` file bytes (full bencode).

    Returns:
        A populated TorrentLayout.

    Raises:
        ValueError: Malformed bencode, missing required keys, or nesting
            beyond the depth cap.
    """
    if data[:1] != b"d":
        raise ValueError("not a bencoded dict")
    pos = 1
    while pos < len(data) and data[pos : pos + 1] != b"e":
        key, pos = _bencode_str(data, pos)
        value_start = pos
        value_end = _bencode_end(data, value_start)
        if key == b"info":
            return _parse_info_walk(data, value_start, value_end)
        pos = value_end
    raise ValueError("No 'info' key in .torrent bencode")


# NOTE — provider-ids feature, sub-phase 13.1 :
# The historical monolithic ``TorrentClient(Protocol)`` defined here
# was dropped in favour of the 7 atomic capability protocols hosted in
# ``personalscraper.api.torrent._contracts``. The factory returns
# ``QBitClient`` directly ; callers type their
# dependency via the atomic protocol they actually consume, and those
# that need authentication assert ``AuthenticatedClient`` via isinstance
# (DESIGN §4 — Composition par client). The former composite
# ``TorrentClientFull`` was also dropped in 0.16.0 (MUST-14, CF-B).
