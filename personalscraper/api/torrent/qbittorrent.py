"""qBittorrent client composing the atomic torrent capability protocols.

Wraps qbittorrentapi.Client with anti-ban protection (lockout file, pre-check)
and maps qBit API responses to TorrentItem dataclasses. Composes
:class:`TorrentLister`, :class:`TorrentInspector`, :class:`AuthenticatedClient`,
:class:`TorrentStateInspector`, :class:`TorrentController`, :class:`TorrentAdder`,
:class:`TorrentLimiter`, :class:`GlobalRateLimiter`, :class:`TorrentTagger`, and :class:`TorrentInjector` from
:mod:`personalscraper.api.torrent._contracts` (DESIGN §4 — phase 13, D1/D2/D8).

Provider-specific exceptions (QBitAuthLockoutError, LoginFailed, Forbidden403Error,
APIConnectionError) are preserved — they carry actionable user guidance in the
ingest step. This is the allowed escape hatch documented in _base.py.
"""

from __future__ import annotations

import fcntl
import os
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, Final, NoReturn

import qbittorrentapi
import requests

from personalscraper.api._contracts import ApiError, ProviderName
from personalscraper.api.torrent._base import (
    TorrentErrorCode,
    TorrentItem,
    TorrentLimits,
    TorrentSource,
    _bencode_info_hash,
    in_sandbox,
    is_own,
)
from personalscraper.api.torrent._contracts import (
    AuthenticatedClient,
    CategoryLister,
    CategoryReader,
    GlobalRateLimiter,
    HeldCategoryReader,
    TorrentAdder,
    TorrentController,
    TorrentInjector,
    TorrentInspector,
    TorrentLimiter,
    TorrentLister,
    TorrentStateInspector,
    TorrentTagger,
    WholeFilesReader,
)
from personalscraper.api.torrent._errors import (
    QBitAuthLockoutError,
    TorrentAuthError,
    TorrentUnreachableError,
)
from personalscraper.conf.environment import Environment, current_environment
from personalscraper.conf.models.api_config import ClientScope, ProductionScope, TorrentClientEntry
from personalscraper.logger import get_logger

log = get_logger("api.torrent.qbittorrent")

_LOCKOUT_DURATION_SECONDS = 3600

# How long a sign-in waits for the one under way: what a request waits for its answer. A client that accepts the
# connection and never answers holds the first; the others then say it does not answer.
_REQUEST_TIMEOUT_SECONDS: Final = 30
_SIGN_IN_WAIT_SECONDS = _REQUEST_TIMEOUT_SECONDS
_SIGN_IN_LOOK_SECONDS: Final = 0.1

# The categories of the dev and preprod sandboxes that share prod's qBittorrent (their
# ``torrent.clients.qbittorrent.scope``). An instance with no scope of its own (prod) never lists
# them, whatever its config says: a sandbox's download must not hold prod's quiescence gate, nor
# its completions enter prod's work set, its ingest or its web's torrent list (hotfix #1221).
_SANDBOX_CATEGORIES: tuple[str, ...] = ("tm-dev", "tm-preprod")


def lockout_path(env: Environment | None = None) -> Path:
    """Locate the auth lockout file of an environment.

    Prod keeps the historical name, so nothing changes in production; every other
    environment writes its own file, so a preprod lockout never blocks prod's logins.

    Args:
        env: The environment; ``None`` reads ``PERSONALSCRAPER_ENV``.

    Returns:
        ``~/.cache/personalscraper/qbit_auth_lockout`` for prod,
        ``~/.cache/personalscraper/qbit_auth_lockout-<env>`` otherwise.

    Raises:
        EnvironmentSettingError: ``env`` is ``None`` and the variable is invalid.
    """
    env = env if env is not None else current_environment()
    name = "qbit_auth_lockout" if env is Environment.PROD else f"qbit_auth_lockout-{env.value}"
    return Path.home() / ".cache" / "personalscraper" / name


# The narrow set of qbittorrentapi exceptions that ``add`` / ``inject`` translate
# to a uniform ApiError (via ``_map_qbit_api_error``). A bare
# ``APIConnectionError`` / generic ``APIError`` is deliberately EXCLUDED so it
# keeps propagating uncaught (historical behaviour) — only these observable,
# actionable failures are mapped (D8). A real 401 on ``torrents_add`` is
# ``Unauthorized401Error`` (HTTP401Error MRO), a DISTINCT class from
# ``LoginFailed`` (neither subclasses the other), so both are listed.
# ``torrents/trackers``: the status of a tracker that answered, and how the entries that are no
# tracker (DHT, PeX, LSD) begin.
_TRACKER_WORKING = 2
_PSEUDO_TRACKER = "** ["

_QBIT_ADD_ERRORS: tuple[type[qbittorrentapi.APIError], ...] = (
    qbittorrentapi.Forbidden403Error,
    qbittorrentapi.Unauthorized401Error,
    qbittorrentapi.LoginFailed,
    qbittorrentapi.UnsupportedMediaType415Error,
    qbittorrentapi.TorrentFileError,
)

# ``QBitAuthLockoutError`` is defined in ``_errors.py`` (its canonical home, to
# break the ``qbittorrent.py`` ↔ ``_errors.py`` import cycle) and imported above
# because ``_check_lockout`` raises it. Import it from ``_errors`` in new code.


class QBitClient(
    TorrentLister,
    CategoryLister,
    HeldCategoryReader,
    CategoryReader,
    TorrentInspector,
    WholeFilesReader,
    AuthenticatedClient,
    TorrentStateInspector,
    TorrentController,
    TorrentAdder,
    TorrentLimiter,
    GlobalRateLimiter,
    TorrentTagger,
    TorrentInjector,
):
    """qBittorrent client wrapping qbittorrentapi.Client.

    Composes the full set of atomic torrent capabilities
    (:class:`TorrentLister`, :class:`CategoryLister`, :class:`HeldCategoryReader`, :class:`CategoryReader`,
    :class:`TorrentInspector`,
    :class:`AuthenticatedClient`, :class:`TorrentStateInspector`,
    :class:`TorrentController`, :class:`TorrentAdder`,
    :class:`TorrentLimiter`, :class:`GlobalRateLimiter`,
    :class:`TorrentTagger`,
    :class:`TorrentInjector`). Login is handled by :func:`build_client` —
    this class assumes an already-authenticated underlying client.
    """

    REQUIRED_CREDS: ClassVar[list[str]] = ["QBIT_USERNAME", "QBIT_PASSWORD"]
    provider_name = ProviderName.QBITTORRENT.value
    # No scope until ``__init__`` gives one: a client made without it (a test double) writes whole-client.
    _scope: ClientScope | None = None

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        *,
        hidden_categories: tuple[str, ...] = (),
        scope: ClientScope | None = None,
    ) -> None:
        """Initialize the qBittorrent API client.

        Args:
            host: qBittorrent Web UI hostname.
            port: qBittorrent Web UI port.
            username: Login username.
            password: Login password.
            hidden_categories: Categories (and their subcategories) the listings leave out: the
                sandboxes' torrents, for an instance that has no scope of its own.
            scope: A sandbox's scope: every listing keeps the torrents it owns (:func:`is_own`), so
                the client is scoped by construction and a call site that forgets ``scoped()`` cannot
                leak another instance's torrents. :meth:`held_category` stays whole-client.
        """
        self._host = host
        self._port = port
        self._hidden_categories = hidden_categories
        self._scope = scope
        self._client = qbittorrentapi.Client(
            host=host,
            port=port,
            username=username,
            password=password,
            REQUESTS_ARGS={"timeout": _REQUEST_TIMEOUT_SECONDS},
            VERIFY_WEBUI_CERTIFICATE=False,
        )
        # The library signs in by itself on any call whose session is not open (a client taken up late, a session
        # that expired): those logins keep to the lockout as :meth:`login` does, or a refused password would be
        # tried again at every look and have this machine's address banned.
        _SignInGuard(self._client)

    # -- Protocol: queries ---------------------------------------------------

    def get_completed(self) -> list[TorrentItem]:
        """List all completed torrents.

        Returns:
            TorrentItem list for torrents with progress == 1.0.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_info(status_filter="completed")
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("get_completed", exc)
        return [_torrent_item(t) for t in raw if not self._hidden(t)]

    def get_all_hashes(self) -> set[str]:
        """Return the set of all torrent info hashes in qBittorrent.

        Returns:
            Set of torrent hash strings (any state).

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        return self._all_hashes("get_all_hashes", own_only=True)

    def get_all_hashes_whole(self) -> set[str]:
        """Return the hash of every torrent the client holds, whoever's, scope aside.

        A guard that asks « does the client hold it, or does anything share its files » must read the
        whole client: a scoped client's :meth:`get_all_hashes` leaves the other instances' torrents out.
        The hidden categories still apply. The result is for reading, never for acting on.

        Returns:
            The hashes of the whole client, the other instances' included.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        return self._all_hashes("get_all_hashes_whole", own_only=False)

    def _all_hashes(self, op: str, *, own_only: bool) -> set[str]:
        """List the hashes, with or without the scope's filter.

        Args:
            op: The public method's name, for the neutral error.
            own_only: Keep to the scope's own torrents.

        Returns:
            The hashes, the hidden categories left out.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_info()
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error(op, exc)
        return {t.hash for t in raw if not (self._hidden(t) if own_only else self._hidden_category(t))}

    def connection_status(self) -> str:
        """Read the client's own network connection from its transfer info.

        Returns:
            qBittorrent's ``connection_status`` word (``connected``, ``firewalled``, ``disconnected``),
            or ``""`` when the transfer info carries none.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            info = self._client.transfer_info()
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("connection_status", exc)
        status = info.get("connection_status") if hasattr(info, "get") else None
        return status if isinstance(status, str) else ""

    def transfer_rate(self) -> int | None:
        """Read what the whole client transfers now, from its transfer info.

        Returns:
            The download and upload rates summed, in bytes per second, or ``None`` when the transfer info
            does not carry both as whole numbers.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            info = self._client.transfer_info()
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("transfer_rate", exc)
        rates = [info.get(key) if hasattr(info, "get") else None for key in ("dl_info_speed", "up_info_speed")]
        if not all(isinstance(rate, int) and not isinstance(rate, bool) for rate in rates):
            return None
        return sum(rates)  # type: ignore[arg-type]

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the :class:`TorrentItem` records for a specific hash set.

        Includes in-progress torrents (any state), unlike :meth:`get_completed`.

        Args:
            hashes: Info hashes to fetch. An empty set short-circuits to ``[]``
                (a bare ``torrents_info`` with no filter would return *all*
                torrents — never what the caller wants here).

        Returns:
            The matching torrents as :class:`TorrentItem` records (order and
            completeness follow whatever qBittorrent returns for the filter).

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        return self._by_hashes("get_by_hashes", hashes, own_only=True)

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the torrents matching *hashes* whoever's they are, scope aside.

        A guard that must tell « another instance holds it » from « the client lost it »
        (:func:`~personalscraper.api.torrent._base.lookup_scoped`) reads through this: a scoped client's
        :meth:`get_by_hashes` leaves the other instances' torrents out, which would read as absent. The
        hidden categories still apply. The result is for reading, never for acting on.

        Args:
            hashes: Info hashes to fetch; an empty set answers ``[]``.

        Returns:
            The matching torrents, the other instances' included.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        return self._by_hashes("get_by_hashes_whole", hashes, own_only=False)

    def _by_hashes(self, op: str, hashes: set[str], *, own_only: bool) -> list[TorrentItem]:
        """Look torrents up by hash, with or without the scope's filter.

        Args:
            op: The public method's name, for the neutral error.
            hashes: Info hashes to fetch.
            own_only: Keep to the scope's own torrents (a scoped client's listings).

        Returns:
            The matching torrents, the hidden categories left out.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        if not hashes:
            return []
        try:
            raw = self._client.torrents_info(torrent_hashes=list(hashes))
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error(op, exc)
        return [_torrent_item(t) for t in raw if not (self._hidden(t) if own_only else self._hidden_category(t))]

    def every_torrent(self) -> list[TorrentItem]:
        """List every torrent of the client, whichever environment added it.

        Neither the scope nor the hidden categories apply: RWK's one ceiling counts every environment's ratio
        torrents. For reading, never for acting on.

        Returns:
            Every torrent, any state.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_info()
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("every_torrent", exc)
        return [_torrent_item(torrent) for torrent in raw]

    def held_category(self, info_hash: str) -> str | None:
        """Return the category under which qBittorrent holds *info_hash*, hidden categories included.

        Prod's grab guard reads a sandbox's torrent through this, the listings hiding it.

        Args:
            info_hash: The torrent's info hash.

        Returns:
            Its category (``""`` when uncategorised), or ``None`` when the client does not hold it.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_info(torrent_hashes=[info_hash])
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("held_category", exc)
        for torrent in raw:
            if str(torrent.hash).lower() == info_hash.lower():
                category = getattr(torrent, "category", None)
                return category if isinstance(category, str) else ""
        return None

    def _hidden(self, torrent: qbittorrentapi.TorrentDictionary) -> bool:
        """Tell whether the listings leave *torrent* out: a sandbox's, or not the scope's own.

        Args:
            torrent: A raw qBittorrent torrent record.

        Returns:
            True when its category is a hidden one or a subcategory of one, or when the client has
            a scope and the torrent is not its own.
        """
        return self._hidden_category(torrent) or self._not_own(torrent)

    def _hidden_category(self, torrent: qbittorrentapi.TorrentDictionary) -> bool:
        """Tell whether *torrent* sits in a hidden category, as a sandbox's.

        Args:
            torrent: A raw qBittorrent torrent record.

        Returns:
            True when its category is a hidden one or a subcategory of one.
        """
        category = getattr(torrent, "category", None)
        return in_sandbox(category if isinstance(category, str) else None, self._hidden_categories)

    def _not_own(self, torrent: qbittorrentapi.TorrentDictionary) -> bool:
        """Tell whether a scoped client leaves *torrent* out as another instance's.

        Args:
            torrent: A raw qBittorrent torrent record.

        Returns:
            True when the client has a scope and the torrent is not its own; never without a scope.
        """
        return self._scope is not None and not is_own(_torrent_item(torrent), self._scope)

    def _foreign(self, op: str, info_hash: str) -> bool:
        """Tell whether a by-hash write would reach another instance's torrent, and say so.

        A scoped client writes only what is its own: a hash another instance's category holds is
        refused with a warning, as :func:`~personalscraper.api.torrent._base.lookup_scoped` logs a
        foreign hash it skips. A hash the client does not hold is left to the write, which does
        nothing to it.

        Args:
            op: The write's name, for the neutral error.
            info_hash: The torrent's info hash.

        Returns:
            True when the client has a scope and holds the hash outside it; never without a scope.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        if self._scope is None:
            return False
        try:
            raw = self._client.torrents_info(torrent_hashes=[info_hash])
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error(op, exc)
        for torrent in raw:
            if str(torrent.hash).lower() == info_hash.lower() and self._not_own(torrent):
                category = None if isinstance(self._scope, ProductionScope) else self._scope.category
                log.warning("torrent.scope.foreign_hash_skipped", info_hash=info_hash.lower(), category=category, op=op)
                return True
        return False

    def get_by_category(self, category: str) -> list[TorrentItem]:
        """Return the torrents qBittorrent files under *category*, in any state.

        One ``torrents/info?category=<c>`` request: qBittorrent filters, so the
        request does not grow with the size of the shared client.

        Args:
            category: The category to list. qBittorrent treats an empty value as
                "uncategorised", so a blank one is refused rather than sent.

        Returns:
            The torrents of that category as :class:`TorrentItem` records.

        Raises:
            ValueError: *category* is blank.
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        if not category.strip():
            raise ValueError("category: the category is empty")
        try:
            raw = self._client.torrents_info(category=category)
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("get_by_category", exc)
        return [_torrent_item(t) for t in raw if not self._not_own(t)]

    def get_categories(self) -> dict[str, str]:
        """Return the categories qBittorrent defines, with their save paths.

        One ``torrents/categories`` request.

        Returns:
            Category name → ``savePath`` (``""`` when the category has none).

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_categories()
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("get_categories", exc)
        categories: dict[str, str] = {}
        for name, entry in raw.items():
            save_path = entry.get("savePath") if isinstance(entry, Mapping) else None
            categories[name] = save_path if isinstance(save_path, str) else ""
        return categories

    def is_seeding(self, torrent: TorrentItem) -> bool:
        """Check if a torrent is actively seeding.

        Uses state_enum.is_uploading which covers uploading, stalledUP,
        forcedUP, and queuedUP states.

        Args:
            torrent: The torrent to check.

        Returns:
            True if the torrent is seeding.

        Raises:
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_info(hashes=torrent.hash)
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("is_seeding", exc)
        if not raw:
            return False
        return raw[0].state_enum.is_uploading

    def get_content_path(self, torrent: TorrentItem) -> Path:
        """Resolve the filesystem path of a torrent's content.

        Args:
            torrent: The torrent to resolve.

        Returns:
            Path to the torrent's content on disk.

        Raises:
            ApiError: Torrent hash not found in qBittorrent.
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            raw = self._client.torrents_info(hashes=torrent.hash)
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("get_content_path", exc)
        if not raw:
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=404,
                message=f"Torrent {torrent.hash} not found",
            )
        return Path(raw[0].content_path)

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return ``(name, size)`` for every file in a torrent.

        Wraps qBittorrent ``torrents/files`` endpoint via
        :meth:`qbittorrentapi.Client.torrents_files`.

        Args:
            info_hash: V1 info-hash of an active torrent.

        Returns:
            Ordered list of ``(relative_path, byte_size)`` for each file.

        Raises:
            ApiError: Torrent hash not found in qBittorrent (404) or
                auth/connection failure.
        """
        try:
            files = self._client.torrents_files(torrent_hash=info_hash)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("list_files", exc, not_found_id=info_hash) from exc
        return [(entry.name, entry.size) for entry in files]

    def whole_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return the files asked for and wholly downloaded; one deselected or still coming is left out.

        Args:
            info_hash: V1 info-hash of an active torrent.

        Returns:
            Each one's path under the torrent's save path, and its size in bytes.

        Raises:
            ApiError: Torrent hash not found in qBittorrent (404), or another refusal.
            TorrentAuthError: qBittorrent rejected the session (401/403).
            TorrentUnreachableError: qBittorrent could not be reached.
        """
        try:
            files = self._client.torrents_files(torrent_hash=info_hash)
        except qbittorrentapi.NotFound404Error as exc:
            raise _map_qbit_api_error("whole_files", exc, not_found_id=info_hash) from exc
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            _raise_neutral_torrent_error("whole_files", exc)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("whole_files", exc, not_found_id=info_hash) from exc
        whole: list[tuple[str, int]] = []
        for one in files:
            size, done = one.get("size"), one.get("progress")
            # A field the answer lacks says nothing of the file: it is left out.
            if one.get("priority") and isinstance(size, int) and isinstance(done, int | float) and done >= 1:
                whole.append((str(one["name"]), size))
        return whole

    def properties(self, info_hash: str) -> dict[str, object]:
        """Return the raw ``torrents/properties`` dict for *info_hash*.

        Wraps qBittorrent ``torrents/properties`` endpoint via
        :meth:`qbittorrentapi.Client.torrents_properties`.

        Args:
            info_hash: V1 info-hash of an active torrent.

        Returns:
            The full properties dictionary. The ``piece_size`` key is
            the torrent's ``piece_length`` in bytes.

        Raises:
            ApiError: Torrent hash not found in qBittorrent (404) or
                auth/connection failure.
        """
        try:
            props = self._client.torrents_properties(torrent_hash=info_hash)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("properties", exc, not_found_id=info_hash) from exc
        return dict(props)

    def announced(self, info_hash: str) -> bool:
        """Say whether one of the torrent's trackers has answered an announce.

        Wraps ``torrents/trackers``. DHT, PeX and LSD are listed there too and are no tracker. A
        tracker's URL carries the passkey: nothing of the answer is logged.

        Args:
            info_hash: V1 info-hash of a torrent of the client.

        Returns:
            ``True`` when a tracker's status is « working ».

        Raises:
            ApiError: Torrent hash not found in qBittorrent (404) or auth/connection failure.
        """
        try:
            trackers = self._client.torrents_trackers(torrent_hash=info_hash)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("announced", exc, not_found_id=info_hash) from exc
        return any(entry.status == _TRACKER_WORKING and not entry.url.startswith(_PSEUDO_TRACKER) for entry in trackers)

    # -- Protocol: mutations -------------------------------------------------

    def pause(self, hash: str) -> None:
        """Pause a torrent by hash.

        Args:
            hash: Torrent info hash.
        """
        if self._foreign("pause", hash):
            return
        self._client.torrents_pause(torrent_hashes=hash)

    def resume(self, hash: str) -> None:
        """Resume a torrent by hash.

        Args:
            hash: Torrent info hash.

        Raises:
            ApiError: Provider-uniform error on auth/connection failure.
        """
        if self._foreign("resume", hash):
            return
        try:
            self._client.torrents_resume(torrent_hashes=hash)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("resume", exc) from exc

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Delete a torrent by hash.

        Args:
            hash: Torrent info hash.
            delete_files: If True, also delete the downloaded files.

        Raises:
            ApiError: Provider-uniform error on auth/connection failure.
        """
        if self._foreign("delete", hash):
            return
        try:
            self._client.torrents_delete(torrent_hashes=hash, delete_files=delete_files)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("delete", exc) from exc

    def add(
        self,
        source: TorrentSource,
        *,
        category: str | None = None,
        tags: Sequence[str] = (),
        paused: bool = False,
        limits: TorrentLimits | None = None,
        save_path: Path | None = None,
    ) -> str:
        """Add a torrent to qBittorrent (D1/D6/D7/D8).

        Applies category, tags, paused state, and limits inline in one
        torrents_add call. A duplicate add raises ``Conflict409Error``, which
        is mapped to idempotent success returning the existing info_hash (D7).
        The ``torrents_add`` return value is inspected: a str ``"Ok."`` is
        success and a str ``"Fails."`` (generic failure — bad magnet, disk
        full, bad save path) raises ``ApiError`` so the failure is observable
        rather than a silent fake-success (D8). A non-str result (the
        ``TorrentsAddedMetadata`` mapping returned by qBit Web API v2.14.0+ on
        a 2xx body) is treated as success, since HTTP failures are already
        raised as typed exceptions before the result is read. 401/403 and
        corrupt-payload (415 / torrent-file) errors also surface as ApiError.

        D10: qBit uses its own default save path; only a torrent that has a folder of its own (a ratio
        torrent) names one, with automatic management off so the category does not move it.

        Args:
            source: TorrentSource — magnet or file bytes.
            category: Category label.
            tags: Tag strings.
            paused: Add in paused state if True.
            limits: Optional transfer limits applied inline (D8 — qBit
                composes TorrentLimiter, so limits are always honored).
            save_path: The folder the torrent's data goes to; ``None`` = the client's own.

        Returns:
            info_hash of the added (or already-present) torrent.

        Raises:
            ApiError: qBittorrent returns 401/403, a corrupt-payload error
                (415 / torrent-file), another HTTP error, or a non-``"Ok."``
                result (e.g. ``"Fails."``).
            TorrentUnreachableError: The connection broke (an :class:`ApiError`):
                whether qBittorrent took the torrent is not known.
        """
        kwargs: dict[str, object] = {
            "category": category,
            "tags": list(tags),
            "is_paused": paused,
            **_limit_kwargs(limits),
        }
        if save_path is not None:
            kwargs["save_path"] = str(save_path)
            kwargs["use_auto_torrent_management"] = False
        if source.magnet is not None:
            kwargs["urls"] = source.magnet
        else:
            kwargs["torrent_files"] = source.file_bytes
        try:
            result = self._client.torrents_add(**kwargs)  # type: ignore[arg-type,type-var]
        except qbittorrentapi.Conflict409Error:
            # The torrent is already present — qBit signals a duplicate by
            # raising 409. This is the real D7 path: idempotent success.
            log.debug("qbit_add_duplicate", info_hash=source.info_hash)
            return source.info_hash
        except _QBIT_ADD_ERRORS as exc:
            # Auth + corrupt-payload + torrent-file: qBittorrent took nothing. A
            # real 401 on torrents_add is Unauthorized401Error (HTTP401Error
            # MRO) — a DISTINCT class from LoginFailed, so both are listed.
            # ``_map_qbit_api_error`` produces the uniform ApiError (D8).
            raise _map_qbit_api_error("add", exc) from exc
        except qbittorrentapi.HTTPError as exc:
            # Any other HTTP answer keeps its status: a 4xx refused the torrent,
            # a 5xx (a gateway's included) says nothing of whether it was taken.
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=exc.http_status_code,
                message=f"qBittorrent add failed: {exc}",
            ) from exc
        except (qbittorrentapi.APIConnectionError, requests.ConnectionError) as exc:
            # The connection broke: the torrent may be in the client. The caller
            # asks it, and one release's broken add never ends a whole pass.
            _raise_neutral_torrent_error("add", exc)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("add", exc) from exc
        # torrents_add has two success shapes (qbittorrent-api 2025.11.x):
        #   * a plain-text body → the str "Ok." (current qBit) or "Fails." on a
        #     generic failure (bad magnet, disk full, bad save path);
        #   * a JSON body → a ``TorrentsAddedMetadata`` mapping (qBit Web API
        #     v2.14.0+). The lib only returns that object on a 2xx response —
        #     every HTTP failure (401/403/409/415/4xx/5xx) is already raised as
        #     a typed exception above and caught. So a NON-str result is always
        #     a success; only a str must be matched against the "Ok." sentinel
        #     (case/period-tolerant). A "Fails." string raises so we never
        #     report a silent fake-success (D8); a metadata object must NOT be
        #     str()-compared (it would never equal "ok" → a successful add would
        #     be misreported as failure — review #3).
        if not isinstance(result, str) or result.strip().rstrip(".").lower() == "ok":
            return source.info_hash
        raise ApiError(
            provider=ProviderName.QBITTORRENT,
            http_status=0,
            message=f"qBittorrent add failed (result={result!r})",
        )

    def inject(
        self,
        torrent_bytes: bytes,
        *,
        save_path: str,
        recheck: bool = True,
        paused: bool = True,
        category: str | None = None,
        tags: Sequence[str] = (),
    ) -> str:
        """Inject a .torrent at *save_path*, add paused, optionally recheck.

        Uses :meth:`qbittorrentapi.Client.torrents_add` with *save_path*,
        ``is_skip_checking=False``, ``use_download_path=False`` (the data stays on
        *save_path* whatever the check finds), and ``is_paused`` per *paused*. The info-hash
        is computed from *torrent_bytes* via :func:`_bencode_info_hash` before the
        add — needed for idempotent return on duplicate (Conflict409) and for the
        recheck. A duplicate add (``Conflict409Error``) is idempotent success
        (same contract as :meth:`add`): return the computed *info_hash*, and issue
        the recheck only on a torrent held as this add asked. A ``"Fails."`` result from
        ``torrents_add`` maps to ``ApiError`` (same as :meth:`add`).

        Recheck (via :meth:`~qbittorrentapi.Client.torrents_recheck`) is issued
        but NOT polled for completion — state polling is the caller's
        responsibility (CrossSeedService, Phase 4).

        Args:
            torrent_bytes: Raw .torrent file content.
            save_path: Absolute path to existing data directory.
            recheck: Run recheck after adding (default True). Does NOT poll —
                the caller must verify completion.
            paused: Add in paused state (default True).
            category: Category to file the torrent under; ``None`` sends none.
            tags: Tags to add the torrent with; empty sends none.

        Returns:
            The torrent's v1 info-hash.

        Raises:
            ApiError: qBittorrent returns 401/403, a corrupt-payload error
                (415 / torrent-file), or a ``"Fails."`` result.
        """
        info_hash = _bencode_info_hash(torrent_bytes)
        kwargs: dict[str, object] = {
            "torrent_files": torrent_bytes,
            "save_path": save_path,
            "is_skip_checking": False,
            "is_paused": paused,
            # The data is already on save_path and may be another torrent's: with the client's
            # incomplete folder on, a check ending under 100 % would move it there.
            "use_download_path": False,
        }
        # Sent only when set: an unscoped inject names no category and no tag.
        if category is not None:
            kwargs["category"] = category
        if tags:
            kwargs["tags"] = list(tags)
        try:
            result = self._client.torrents_add(**kwargs)  # type: ignore[arg-type,type-var]
        except qbittorrentapi.Conflict409Error:
            # Duplicate — idempotent success (same contract as add() D7).
            log.debug("qbit_inject_duplicate", info_hash=info_hash)
            if recheck and self._held_as_asked(info_hash, category, tags):
                self._recheck_safe(info_hash)
            return info_hash
        except _QBIT_ADD_ERRORS as exc:
            # Same narrow catch set as add(): auth + corrupt-payload +
            # torrent-file only. ``_map_qbit_api_error`` builds the uniform
            # ApiError (D8); a bare connection error still propagates.
            raise _map_qbit_api_error("inject", exc) from exc
        # Same result handling as add(): "Ok." / TorrentsAddedMetadata → success;
        # "Fails." → ApiError.
        if isinstance(result, str) and result.strip().rstrip(".").lower() != "ok":
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=0,
                message=f"qBittorrent inject failed (result={result!r})",
            )
        if recheck:
            self._recheck_safe(info_hash)
        return info_hash

    def _held_as_asked(self, info_hash: str, category: str | None, tags: Sequence[str]) -> bool:
        """Whether the torrent held under a hash is filed and tagged as an add asked.

        The instances sharing a client file and tag their own: a torrent held otherwise is another's. An
        add that asks neither shares the client with nobody.

        Args:
            info_hash: The duplicate's hash.
            category: The category the add asked for, if any.
            tags: The tags it asked for.

        Returns:
            ``False`` also when the torrent cannot be read: nothing then says it is ours.
        """
        if category is None and not tags:
            return True
        try:
            held = self.get_by_hashes({info_hash})
        except Exception as exc:  # noqa: BLE001 — unread: left alone
            log.warning("qbit_recheck_skipped", info_hash=info_hash, error=type(exc).__name__)
            return False
        return any((category is None or one.category == category) and set(tags) <= set(one.tags) for one in held)

    def _recheck_safe(self, info_hash: str) -> None:
        """Issue a recheck, logging but not raising on transient failure.

        The recheck after a successful add is best-effort: a transient
        auth/connection error during the recheck call must NOT report the
        injection as failed.  The caller's verify poll is the arbiter of
        whether the injected torrent successfully rechecked.

        Args:
            info_hash: V1 info-hash of the torrent to recheck.
        """
        try:
            self._client.torrents_recheck(torrent_hashes=info_hash)
        except qbittorrentapi.Forbidden403Error as exc:
            log.warning(
                "qbit_recheck_transient",
                info_hash=info_hash,
                error="forbidden",
                detail=str(exc),
            )
        except (qbittorrentapi.LoginFailed, qbittorrentapi.Unauthorized401Error) as exc:
            log.warning(
                "qbit_recheck_transient",
                info_hash=info_hash,
                error="unauthorized",
                detail=str(exc),
            )
        except qbittorrentapi.APIConnectionError as exc:
            log.warning(
                "qbit_recheck_transient",
                info_hash=info_hash,
                error="connection",
                detail=str(exc),
            )

    def apply_limits(self, info_hash: str, limits: TorrentLimits) -> None:
        """Apply transfer limits to an existing torrent (D2/§5.4).

        Only non-None fields trigger API calls. For share limits, only the
        fields that are explicitly set are included in the call — no ``-2``
        global-reset sentinel is sent for an unspecified field. When all
        fields of ``TorrentLimits`` are None, no API calls are made at all
        (true no-op).

        Args:
            info_hash: Lowercase hex info_hash of the target torrent.
            limits: Limits to apply.
        """
        if self._foreign("apply_limits", info_hash):
            return
        share_kwargs: dict[str, object] = {}
        if limits.ratio is not None:
            share_kwargs["ratio_limit"] = limits.ratio
        if limits.seed_time_minutes is not None:
            share_kwargs["seeding_time_limit"] = limits.seed_time_minutes
        if share_kwargs:
            self._client.torrents_set_share_limits(torrent_hashes=info_hash, **share_kwargs)  # type: ignore[arg-type]
        if limits.up_bytes_per_s is not None:
            self._client.torrents_set_upload_limit(torrent_hashes=info_hash, limit=limits.up_bytes_per_s)
        if limits.down_bytes_per_s is not None:
            self._client.torrents_set_download_limit(torrent_hashes=info_hash, limit=limits.down_bytes_per_s)

    def apply_global_limits(
        self,
        up_bytes_per_s: int | None = None,
        down_bytes_per_s: int | None = None,
    ) -> None:
        """Set global transfer limits via qBittorrent API (O4/D5).

        Args:
            up_bytes_per_s: Global upload rate limit in bytes/sec. None is a no-op.
            down_bytes_per_s: Global download rate limit in bytes/sec. None is a no-op.

        Raises:
            ApiError: Provider-uniform error on auth/connection failure —
                same broad translation as the sister mutation methods
                (``resume`` / ``delete``): a bare ``APIConnectionError``
                must surface as the repo :class:`ApiError` so the
                orchestrator's fail-soft ``except ApiError`` catches it
                (D5: a dead client never blocks the run).
        """
        try:
            if down_bytes_per_s is not None:
                self._client.transfer_set_download_limit(down_bytes_per_s)
            if up_bytes_per_s is not None:
                self._client.transfer_set_upload_limit(up_bytes_per_s)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("apply_global_limits", exc) from exc

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Add tags to an existing torrent in qBittorrent (idempotent).

        Wraps ``qbittorrentapi.torrents_addTags``. Tags already present on
        the torrent are silently ignored by the qBittorrent API — idempotent
        by the server's own semantics.

        Args:
            info_hash: Lowercase-hex info hash of the target torrent.
            tags: Tag strings to add.
        """
        if not tags or self._foreign("add_tags", info_hash):
            return
        try:
            self._client.torrents_addTags(torrent_hashes=info_hash, tags=",".join(tags))
        except qbittorrentapi.APIError as exc:
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=502,
                message=f"qBittorrent add_tags failed: {exc}",
            ) from exc

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Remove tags from an existing torrent in qBittorrent (idempotent).

        Wraps ``qbittorrentapi.torrents_removeTags``. Absent tags are silently
        ignored by the qBittorrent API — idempotent by the server's own
        semantics.

        Args:
            info_hash: Lowercase-hex info hash of the target torrent.
            tags: Tag strings to remove.
        """
        if not tags or self._foreign("remove_tags", info_hash):
            return
        try:
            self._client.torrents_removeTags(torrent_hashes=info_hash, tags=",".join(tags))
        except qbittorrentapi.APIError as exc:
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=502,
                message=f"qBittorrent remove_tags failed: {exc}",
            ) from exc

    def set_location(self, hashes: Sequence[str], location: Path) -> None:
        """Have qBittorrent move torrents' files; the move goes on after the call returns.

        On one volume it is a rename: nothing is read, and nothing is checked again.

        Args:
            hashes: The torrents; one this scope does not own is left out.
            location: Their new save path.

        Raises:
            ApiError: qBittorrent refused (no right on the folder, or it cannot create it).
        """
        owned = [one for one in hashes if not self._foreign("set_location", one)]
        if not owned:
            return
        try:
            self._client.torrents_setLocation(torrent_hashes=owned, location=str(location))
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("set_location", exc) from exc

    def set_category(self, info_hash: str, category: str) -> None:
        """Set a torrent's category; ``""`` removes it.

        Args:
            info_hash: The torrent; one this scope does not own is left as it is.
            category: The category.

        Raises:
            ApiError: qBittorrent refused.
        """
        if self._foreign("set_category", info_hash):
            return
        try:
            self._client.torrents_setCategory(torrent_hashes=info_hash, category=category)
        except qbittorrentapi.APIError as exc:
            raise _map_qbit_api_error("set_category", exc) from exc

    # -- Auth ----------------------------------------------------------------

    def login(self) -> None:
        """Log in to qBittorrent API.

        Checks for a lockout file before attempting auth. A login that fails
        writes a lockout file (:class:`_SignInGuard`) to prevent
        cron/launchd from accumulating failed attempts that trigger
        qBittorrent's IP ban.

        Raises:
            QBitAuthLockoutError: Recent auth failure lockout is active.
            ApiError: Provider-uniform error per DESIGN §1.1. http_status=401 for invalid
                credentials (`LoginFailed`), 403 for IP-ban (`Forbidden403Error`).
        """
        _check_lockout()
        try:
            self._client.auth_log_in()
        except qbittorrentapi.LoginFailed as exc:
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=401,
                message=f"qBittorrent login failed: {exc}",
            ) from exc
        except qbittorrentapi.Forbidden403Error as exc:
            log.error("qbit_ip_banned", hint="Unban IP in qBit > Preferences > Web UI, or restart qBit")
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=403,
                message=f"qBittorrent IP banned: {exc}",
            ) from exc
        log.debug("qbit_connected", host=self._host, port=self._port)

    def logout(self) -> None:
        """Log out from qBittorrent API."""
        try:
            self._client.auth_log_out()
        except (qbittorrentapi.APIConnectionError, OSError) as e:
            # Logout failure on a long-lived qBit daemon is always abnormal
            # (network drop, daemon killed). Log at warning — a debug event
            # would be silently dropped by prod log tiers.
            log.warning("qbit_logout_failed", error=str(e))


# -- Factory entry point -----------------------------------------------------


def build_client(name: str, entry: TorrentClientEntry, env: Mapping[str, str], *, connect: bool = True) -> QBitClient:
    """Construct a QBitClient, and authenticate it.

    Args:
        name: Provider name (must be ``"qbittorrent"``).
        entry: Client configuration from torrent.json5.
        env: Credential source.
        connect: Reach qBittorrent and sign in now. ``False`` contacts nothing: the first call that needs the
            client signs in, within the lockout, and raises what the listings raise while it cannot.

    Returns:
        A QBitClient instance, authenticated when *connect*.

    Raises:
        ApiError: Provider-uniform error per DESIGN §1.1. http_status=0 for missing creds
            or unreachable host (network), 401 for bad credentials, 403 for IP-ban.
        QBitAuthLockoutError: Auth lockout active from prior failure.
    """
    username = env.get("QBIT_USERNAME", "")
    password = env.get("QBIT_PASSWORD", "")
    if not username or not password:
        raise ApiError(
            provider=ProviderName.QBITTORRENT,
            http_status=0,
            message="Missing QBIT_USERNAME or QBIT_PASSWORD",
        )

    if connect:
        try:
            resp = requests.get(f"http://{entry.host}:{entry.port}/", timeout=5)
            log.debug("qbit_pre_check_ok", status=resp.status_code)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=0,
                message=f"qBittorrent unreachable at {entry.host}:{entry.port}: {exc}",
            ) from exc

    # A sandbox lists only its own category through its scope; an instance without one (prod)
    # leaves the sandboxes out at the source, configured or not.
    configured = entry.production_scope.sandbox_categories if entry.production_scope else entry.sandbox_categories
    hidden = () if entry.scope is not None else tuple(dict.fromkeys((*_SANDBOX_CATEGORIES, *configured)))
    client = QBitClient(entry.host, entry.port, username, password, hidden_categories=hidden, scope=entry.scope)
    if connect:
        client.login()
    return client


# -- Internal helpers --------------------------------------------------------


def _map_qbit_api_error(op: str, exc: qbittorrentapi.APIError, *, not_found_id: str | None = None) -> ApiError:
    """Map a ``qbittorrentapi`` exception to the provider-uniform :class:`ApiError`.

    Single source of the mutation/inspection methods' error translation (D8) —
    ``list_files`` / ``properties`` / ``resume`` / ``delete`` / ``add`` /
    ``inject`` previously each duplicated this except-chain. Dispatch is by
    concrete type, most-specific first, because the ``qbittorrentapi`` HTTP
    exceptions all subclass ``APIConnectionError`` (itself an ``APIError``):

    - ``NotFound404Error`` (only when ``not_found_id`` is given) → 404;
    - ``Forbidden403Error`` → 403;
    - ``LoginFailed`` / ``Unauthorized401Error`` → 401;
    - ``UnsupportedMediaType415Error`` → 415 (corrupt torrent payload);
    - ``TorrentFileError`` family → 0 (unreadable ``.torrent``);
    - any other ``APIConnectionError`` → 0 (connection error);
    - any remaining ``APIError`` → 502.

    The caller decides *which* exceptions to route here (some catch the broad
    ``APIError``; ``inject`` catches only a narrow set so a bare connection
    error keeps propagating, and ``add`` raises ``TorrentUnreachableError``
    for one). This function only maps — it never widens the caught set.

    Args:
        op: Operation name embedded in the message (e.g. ``"resume"``).
        exc: The caught ``qbittorrentapi`` exception.
        not_found_id: When set, a ``NotFound404Error`` maps to a 404 naming this
            hash; when ``None`` a 404 falls through to the connection-error arm
            (the historical behaviour of the mutation methods).

    Returns:
        The mapped :class:`ApiError` (the caller raises it ``from exc``).
    """
    provider = ProviderName.QBITTORRENT.value
    if not_found_id is not None and isinstance(exc, qbittorrentapi.NotFound404Error):
        return ApiError(provider=provider, http_status=404, message=f"Torrent {not_found_id} not found")
    if isinstance(exc, qbittorrentapi.Forbidden403Error):
        return ApiError(provider=provider, http_status=403, message=f"qBittorrent {op} forbidden: {exc}")
    if isinstance(exc, (qbittorrentapi.LoginFailed, qbittorrentapi.Unauthorized401Error)):
        return ApiError(provider=provider, http_status=401, message=f"qBittorrent {op} unauthorized: {exc}")
    if isinstance(exc, qbittorrentapi.UnsupportedMediaType415Error):
        return ApiError(
            provider=provider, http_status=415, message=f"qBittorrent rejected corrupt torrent payload: {exc}"
        )
    if isinstance(exc, qbittorrentapi.TorrentFileError):
        return ApiError(provider=provider, http_status=0, message=f"qBittorrent could not read torrent file: {exc}")
    if isinstance(exc, qbittorrentapi.APIConnectionError):
        return ApiError(provider=provider, http_status=0, message=f"qBittorrent {op} connection error: {exc}")
    return ApiError(provider=provider, http_status=502, message=f"qBittorrent {op} failed: {exc}")


def _raise_neutral_torrent_error(op: str, exc: BaseException) -> NoReturn:
    """Translate a qBittorrent transport/auth exception into the neutral hierarchy.

    Maps the ``qbittorrentapi`` (and bare ``requests``) exceptions raised by the
    listing/inspection calls onto the family-neutral
    :mod:`personalscraper.api.torrent._errors` hierarchy so the ingest step
    catches ``TorrentAuthError`` / ``TorrentUnreachableError`` without importing
    ``qbittorrentapi``. Dispatch is by concrete type: ``LoginFailed`` /
    ``Unauthorized401Error`` → 401, ``Forbidden403Error`` → 403 (IP-ban), every
    other connection/HTTP failure → :class:`TorrentUnreachableError`. The
    keyword-bearing messages preserve the operator guidance the ingest step
    previously built inline (the arm now lives at the client boundary).

    Args:
        op: The client operation name embedded in the resulting error message.
        exc: The caught provider-library exception.

    Raises:
        TorrentAuthError: Credential rejection (401) or IP-ban (403).
        TorrentUnreachableError: Any other connection/HTTP failure.
    """
    provider = ProviderName.QBITTORRENT.value
    if isinstance(exc, (qbittorrentapi.LoginFailed, qbittorrentapi.Unauthorized401Error)):
        raise TorrentAuthError(
            provider=provider,
            http_status=401,
            message=f"qBittorrent {op} login failed: {exc}. Fix: check QBIT_USERNAME/QBIT_PASSWORD in .env",
        ) from exc
    if isinstance(exc, qbittorrentapi.Forbidden403Error):
        raise TorrentAuthError(
            provider=provider,
            http_status=403,
            message=(
                f"qBittorrent {op} auth blocked (IP banned): {exc}. "
                "Fix: unban IP in qBit > Preferences > Web UI > IP Banning, or wait for the ban to expire."
            ),
        ) from exc
    raise TorrentUnreachableError(
        provider=provider,
        http_status=0,
        message=f"qBittorrent {op} unreachable: {exc}. Fix: verify qBit is running and Web UI is enabled.",
    ) from exc


#: qBittorrent error state strings (lower-cased) → the code the interface words. These states
#: mean the torrent is registered but broken; without this they fell through to
#: a neutral "in client" bucket and the operator never saw the breakage (§8).
_QBIT_ERROR_CODES: dict[str, TorrentErrorCode] = {
    "error": TorrentErrorCode.CLIENT_ERROR,
    "missingfiles": TorrentErrorCode.MISSING_FILES,
}


def _torrent_item(t: qbittorrentapi.TorrentDictionary) -> TorrentItem:
    """Map a qBittorrent torrent dictionary to a TorrentItem."""
    content_path = t.content_path or ""
    raw_tags = getattr(t, "tags", "") or ""
    tags = [tag.strip() for tag in raw_tags.split(",") if tag.strip()]
    # qBittorrent returns 0 or -1 for never-completed torrents; normalize to None.
    # qBittorrent API objects are duck-typed; narrow to int/float and str before
    # use so unexpected shapes degrade to None/"" instead of raising.
    completion_on_raw = getattr(t, "completion_on", 0)
    completion_on: int | None = (
        int(completion_on_raw) if isinstance(completion_on_raw, (int, float)) and completion_on_raw > 0 else None
    )
    save_path_raw = getattr(t, "save_path", "")
    save_path = save_path_raw if isinstance(save_path_raw, str) else ""
    # The incomplete folder: where an incomplete torrent writes (row 717). Anything but a path is not stated.
    download_path_raw = getattr(t, "download_path", "")
    download_path = download_path_raw if isinstance(download_path_raw, str) else ""
    # qBittorrent signals a broken torrent through its state string, not a
    # separate error field: "error" (generic) or "missingFiles" (the payload
    # vanished on disk). Surface a code so the download panel shows it as errored
    # (§8) instead of bucketing it to a neutral "in client" state.
    raw_state = str(t.state or "")
    error_code = _QBIT_ERROR_CODES.get(raw_state.strip().lower())
    # num_complete = seeds the tracker reports in the swarm. qBittorrent returns
    # -1 when it does not know (never announced / private tracker silent), which
    # we normalize to None ("unknown") so a genuine 0 ("dead swarm") stays
    # distinct — the auto-reswitch (reswitch #342) treats 0 as a switch signal
    # but never a mere "unknown".
    # Until a tracker has answered, ``tracker`` (the last working tracker) is ""
    # and qBittorrent falls back to the connected-seed count, 0 on a torrent added
    # seconds ago: that 0 is no swarm count, so it is unknown too. Read as a dead
    # swarm, it made the grab pass delete a torrent it had just added.
    num_complete_raw = getattr(t, "num_complete", None)
    no_working_tracker = getattr(t, "tracker", None) == ""
    swarm_seeds: int | None = (
        int(num_complete_raw)
        if isinstance(num_complete_raw, (int, float)) and num_complete_raw >= 0 and not no_working_tracker
        else None
    )
    # eta: seconds to completion; qBit serves 8640000 as « infinity/unknown »
    # and can serve negatives — both are honest None (maquette A2: « 12 min
    # restantes » only when the client actually knows).
    eta_raw = getattr(t, "eta", None)
    eta_seconds: int | None = int(eta_raw) if isinstance(eta_raw, (int, float)) and 0 <= eta_raw < 8640000 else None
    # seeding_time: seconds really seeded; a negative or non-numeric value is an
    # honest None, never a guess.
    seeding_time_raw = getattr(t, "seeding_time", None)
    seeding_time_s: int | None = (
        int(seeding_time_raw)
        if isinstance(seeding_time_raw, (int, float))
        and not isinstance(seeding_time_raw, bool)
        and seeding_time_raw >= 0
        else None
    )
    # dlspeed: current download speed in bytes/s. A genuine 0 (« not advancing »)
    # stays distinct from None (« the client did not say »); negatives are junk.
    dlspeed_raw = getattr(t, "dlspeed", None)
    download_speed: int | None = (
        int(dlspeed_raw) if isinstance(dlspeed_raw, (int, float)) and dlspeed_raw >= 0 else None
    )
    # T3 facts (K5): lifetime volumes, upload rate and leechers are counts: a negative or
    # non-numeric value is an honest None. A genuine 0 stays 0.
    uploaded_bytes = _non_negative_int(getattr(t, "uploaded", None))
    downloaded_bytes = _non_negative_int(getattr(t, "downloaded", None))
    upload_speed = _non_negative_int(getattr(t, "upspeed", None))
    swarm_leechers = _non_negative_int(getattr(t, "num_incomplete", None))
    # tracker: the announce URL in use, "" when none works: an empty string is None.
    tracker_raw = getattr(t, "tracker", None)
    tracker_url: str | None = tracker_raw if isinstance(tracker_raw, str) and tracker_raw else None
    return TorrentItem(
        hash=t.hash,
        name=t.name,
        size_bytes=t.total_size,
        progress=float(t.progress),
        state=t.state,
        ratio=float(t.ratio or 0.0),
        content_path=Path(content_path) if content_path else None,
        category=t.category if t.category else None,
        tags=tags,
        added_on=datetime.fromtimestamp(t.added_on) if t.added_on else None,
        save_path=save_path,
        download_path=download_path,
        completion_on=completion_on,
        error_code=error_code,
        swarm_seeds=swarm_seeds,
        eta_seconds=eta_seconds,
        download_speed=download_speed,
        seeding_time_s=seeding_time_s,
        uploaded_bytes=uploaded_bytes,
        downloaded_bytes=downloaded_bytes,
        upload_speed=upload_speed,
        swarm_leechers=swarm_leechers,
        tracker_url=tracker_url,
    )


def _non_negative_int(raw: object) -> int | None:
    """Read a client count: a non-negative number as an ``int``, anything else as ``None``.

    Args:
        raw: The value the client served (possibly absent, negative, boolean or non-numeric).

    Returns:
        The count, or ``None`` when the client did not give a usable one.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
        return None
    return int(raw)


class _SignInGuard:
    """Keeps every sign-in of a library client, its automatic ones included, within the lockout of a refused one."""

    def __init__(self, client: qbittorrentapi.Client) -> None:
        """Stand between the client's calls and qBittorrent.

        Args:
            client: The library's client, its session not open yet.
        """
        self._log_in = client.auth_log_in
        self._ask = client._auth_request
        self._open = False
        client.auth_log_in = self.log_in  # type: ignore[method-assign]
        client._auth_request = self.ask  # type: ignore[method-assign]

    def log_in(self, *args: Any, **kwargs: Any) -> None:
        """Sign in, unless a refused login locks it out; a refusal writes the lockout.

        Args:
            *args: The library's arguments.
            **kwargs: Its keyword arguments.

        Raises:
            LoginFailed: The login was refused, now or less than the lockout ago: qBittorrent was then asked nothing.
        """
        self._open = False
        with _one_sign_in_at_a_time():
            self._refuse_locked_out()
            # The sign-in is itself a request of the library: it goes through ``ask``, the lockout just read.
            try:
                self._log_in(*args, **kwargs)
            except qbittorrentapi.LoginFailed:
                _set_lockout("login_failed")
                raise
        self._open = True

    def ask(self, *args: Any, **kwargs: Any) -> Any:
        """Send one request, unless it would need a sign-in the lockout forbids: it is not sent to be refused.

        Args:
            *args: The library's arguments.
            **kwargs: Its keyword arguments.

        Returns:
            The library's answer.

        Raises:
            LoginFailed: The last login was refused less than the lockout ago.
        """
        if not self._open:
            self._refuse_locked_out()
        return self._ask(*args, **kwargs)

    def _refuse_locked_out(self) -> None:
        """Raise while the lockout of a refused login stands.

        Raises:
            LoginFailed: It stands.
        """
        remaining = _lockout_left()
        if remaining is not None:
            raise qbittorrentapi.LoginFailed(f"not tried again for {remaining} s, the last login was refused")


#: Whether the current thread is the one signing in.
_SIGNING_IN: Final = threading.local()


@contextmanager
def _one_sign_in_at_a_time() -> Iterator[None]:
    """Hold every other sign-in, of this process or another, until this one is answered and its refusal written.

    Without it, clients that ask at the same moment each read « no lockout » and each send the refused password.

    Yields:
        Nothing. The sign-in goes on unheld when the lock's file cannot be opened, and when this thread already holds
        the others: it would wait for itself, for ever.

    Raises:
        APIConnectionError: The sign-in under way was not answered in time: the client does not answer.
    """
    if getattr(_SIGNING_IN, "held", False):
        yield
        return
    path = lockout_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        held = os.open(f"{path}.lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        log.warning("qbit_sign_in_not_held", error=str(exc))
        yield
        return
    try:
        _hold(held)
        _SIGNING_IN.held = True
        yield
    finally:
        _SIGNING_IN.held = False
        os.close(held)


def _hold(lock: int) -> None:
    """Take the sign-ins' lock, waiting for the one under way no longer than for an answer.

    Args:
        lock: The lock's file.

    Raises:
        APIConnectionError: It was not given back in time.
    """
    until = time.monotonic() + _SIGN_IN_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= until:
                raise qbittorrentapi.APIConnectionError("another sign-in is still waiting for its answer") from None
            time.sleep(_SIGN_IN_LOOK_SECONDS)
        else:
            return


def _lockout_left() -> int | None:
    """How long the lockout of a refused login still lasts.

    Returns:
        The seconds left; ``None`` when none stands, or its file cannot be read.
    """
    try:
        age = time.time() - lockout_path().stat().st_mtime
    except OSError:
        return None
    return int(_LOCKOUT_DURATION_SECONDS - age) if age < _LOCKOUT_DURATION_SECONDS else None


def _check_lockout() -> None:
    """Raise QBitAuthLockoutError if a recent auth failure lockout is active."""
    lockout = lockout_path()
    if not lockout.exists():
        return
    try:
        age = time.time() - lockout.stat().st_mtime
        if age < _LOCKOUT_DURATION_SECONDS:
            remaining = int(_LOCKOUT_DURATION_SECONDS - age)
            log.warning(
                "qbit_auth_lockout_active",
                remaining_seconds=remaining,
                lockout_file=str(lockout),
            )
            raise QBitAuthLockoutError(
                f"Auth lockout active ({remaining}s remaining). Fix credentials and delete {lockout} to retry."
            )
        lockout.unlink(missing_ok=True)
    except OSError as e:
        log.warning("qbit_lockout_read_failed", error=str(e))


def _set_lockout(reason: str) -> None:
    """Write a lockout file to prevent further auth attempts."""
    lockout = lockout_path()
    try:
        lockout.parent.mkdir(parents=True, exist_ok=True)
        lockout.write_text(reason)
        log.error(
            "qbit_auth_lockout_set",
            reason=reason,
            duration_seconds=_LOCKOUT_DURATION_SECONDS,
            lockout_file=str(lockout),
            hint=f"Fix credentials in .env, then delete {lockout} to retry",
        )
    except OSError as e:
        # Lockout file write failure is a security-control regression: the next
        # caller will retry and may trip the IP-ban path again. Log loudly with
        # the actionable hint so operators see it in alerting.
        log.error(
            "qbit_lockout_write_failed",
            error=str(e),
            hint="Cannot enforce auth lockout — credentials may keep retrying. Check filesystem permissions on "
            f"{lockout.parent}.",
        )


def _limit_kwargs(limits: TorrentLimits | None) -> dict[str, object]:
    """Build qBittorrent limit kwargs from a TorrentLimits instance.

    Only non-None fields are included to avoid overwriting client defaults
    with zeros.

    Args:
        limits: TorrentLimits or None.

    Returns:
        Dict of torrents_add kwargs for limits; empty if limits is None.
    """
    if limits is None:
        return {}
    out: dict[str, object] = {}
    if limits.ratio is not None:
        out["ratio_limit"] = limits.ratio
    if limits.seed_time_minutes is not None:
        out["seeding_time_limit"] = limits.seed_time_minutes
        if limits.seed_time_minutes == -1:
            # « No time limit » holds for an idle torrent too, or the client's global one would stop it.
            out["inactive_seeding_time_limit"] = -1
    if limits.up_bytes_per_s is not None:
        out["upload_limit"] = limits.up_bytes_per_s
    if limits.down_bytes_per_s is not None:
        out["download_limit"] = limits.down_bytes_per_s
    return out
