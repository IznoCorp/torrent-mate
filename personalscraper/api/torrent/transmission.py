"""Transmission client composing the atomic torrent capability protocols.

Wraps transmission-rpc with an HttpTransport pre-check: we issue a cheap
GET via the unified transport before instantiating transmission-rpc so
network/auth failures surface as a uniform ApiError instead of leaking the
library's exception types up the call stack. Composes
:class:`TorrentLister`, :class:`TorrentInspector`,
:class:`TorrentStateInspector`, :class:`TorrentController`,
:class:`TorrentAdder` and :class:`TorrentTagger` from
:mod:`personalscraper.api.torrent._contracts`. Deliberately omits
:class:`AuthenticatedClient` — the transmission-rpc library performs HTTP
Basic Auth per request without an explicit login step (DESIGN §4 — phase 13).
Also deliberately omits :class:`TorrentLimiter` — Transmission has no ratio/
bandwidth/seedtime limits API (D2/D8).

Transmission itself uses JSON-RPC 2.0 over a single POST endpoint with
HTTP Basic Auth and the CSRF session-id dance handled by the library.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import ClassVar, NoReturn

import transmission_rpc

from personalscraper.api._contracts import ApiError, ProviderName
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem, TorrentLimits, TorrentSource
from personalscraper.api.torrent._contracts import (
    TorrentAdder,
    TorrentController,
    TorrentInspector,
    TorrentLister,
    TorrentStateInspector,
    TorrentTagger,
)
from personalscraper.api.torrent._errors import (
    TorrentAuthError,
    TorrentUnreachableError,
    UnsupportedCapabilityError,
)
from personalscraper.api.transport._auth import LoginAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import TransportPolicy
from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

log = get_logger("api.torrent.transmission")

# Status values that mean "download complete"
#: Transmission's ``error`` number (2 tracker error, 3 local error) → the code the interface words; any other
#: number from 2 up is ``other``. ``1`` is a transient tracker warning, never an error.
_TRANSMISSION_ERROR_CODES = {2: TorrentErrorCode.TRACKER_ERROR, 3: TorrentErrorCode.LOCAL_ERROR}

_COMPLETED_STATES = frozenset({transmission_rpc.Status.SEEDING, transmission_rpc.Status.SEED_PENDING})


class TransmissionClient(
    TorrentLister,
    TorrentInspector,
    TorrentStateInspector,
    TorrentController,
    TorrentAdder,
    TorrentTagger,
):
    """Transmission client wrapping transmission-rpc.

    Composes :class:`TorrentLister`, :class:`TorrentInspector`,
    :class:`TorrentStateInspector`, :class:`TorrentController`,
    :class:`TorrentAdder` and :class:`TorrentTagger`.
    Deliberately omits :class:`AuthenticatedClient` because
    transmission-rpc has no explicit login step (HTTP Basic Auth runs
    per-request). Also omits :class:`TorrentLimiter` — Transmission
    does not support ratio/bandwidth/seedtime limits (D2/D8).
    A pre-check via HttpTransport verifies reachability
    and credentials before the library client is instantiated.
    """

    REQUIRED_CREDS: ClassVar[list[str]] = ["TRANSMISSION_USERNAME", "TRANSMISSION_PASSWORD"]
    provider_name = "transmission"

    def __init__(self, host: str, port: int, username: str, password: str, *, connect: bool = True) -> None:
        """Initialize the Transmission RPC client.

        Args:
            host: Transmission RPC hostname.
            port: Transmission RPC port.
            username: HTTP Basic Auth username.
            password: HTTP Basic Auth password.
            connect: Reach Transmission now, as the library does when it is built; ``False`` leaves it to the
                first call, which raises what the listings raise while Transmission does not answer.
        """
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        if connect:
            _ = self._client

    @cached_property
    def _client(self) -> transmission_rpc.Client:
        """The library's client, which reaches Transmission as it is built; kept once it did."""
        return transmission_rpc.Client(
            host=self._host, port=self._port, username=self._username, password=self._password
        )

    # -- Protocol: queries ---------------------------------------------------

    def get_completed(self) -> list[TorrentItem]:
        """List all completed torrents (status seeding or seed_pending).

        Returns:
            TorrentItem list for completed torrents.

        Raises:
            TorrentAuthError: Transmission rejected the credentials.
            TorrentUnreachableError: Transmission could not be reached (refused, timed out).
        """
        try:
            torrents = self._client.get_torrents(
                arguments=[
                    "id",
                    "hashString",
                    "name",
                    "totalSize",
                    "percentDone",
                    "status",
                    "downloadDir",
                    "addedDate",
                    "rateUpload",
                    "uploadRatio",
                    "labels",
                    "error",
                    "errorString",
                    "eta",
                    "secondsSeeding",
                    "doneDate",
                ]
            )
        except (transmission_rpc.TransmissionAuthError, transmission_rpc.TransmissionConnectError) as exc:
            _raise_neutral_torrent_error("get_completed", exc)
        return [_torrent_item(t) for t in torrents if t.status in _COMPLETED_STATES]

    def get_all_hashes(self) -> set[str]:
        """Return the set of all torrent hash strings in Transmission.

        Returns:
            Set of torrent hash strings (any status).

        Raises:
            TorrentAuthError: Transmission rejected the credentials.
            TorrentUnreachableError: Transmission could not be reached (refused, timed out).
        """
        try:
            torrents = self._client.get_torrents(arguments=["hashString"])
        except (transmission_rpc.TransmissionAuthError, transmission_rpc.TransmissionConnectError) as exc:
            _raise_neutral_torrent_error("get_all_hashes", exc)
        return {t.hash_string for t in torrents}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the :class:`TorrentItem` records for a specific hash set.

        Includes in-progress torrents (any status), unlike :meth:`get_completed`.

        Args:
            hashes: Info hashes to fetch. Empty set → ``[]`` (a bare
                ``get_torrents`` would return *all* torrents).

        Returns:
            The matching torrents as :class:`TorrentItem` records.

        Raises:
            TorrentAuthError: Transmission rejected the credentials.
            TorrentUnreachableError: Transmission could not be reached (refused, timed out).
        """
        if not hashes:
            return []
        try:
            torrents = self._client.get_torrents(
                ids=list(hashes),
                arguments=[
                    "id",
                    "hashString",
                    "name",
                    "totalSize",
                    "percentDone",
                    "status",
                    "downloadDir",
                    "addedDate",
                    "rateUpload",
                    "uploadRatio",
                    "labels",
                    "error",
                    "errorString",
                    "eta",
                    "secondsSeeding",
                    "doneDate",
                ],
            )
        except (transmission_rpc.TransmissionAuthError, transmission_rpc.TransmissionConnectError) as exc:
            _raise_neutral_torrent_error("get_by_hashes", exc)
        return [_torrent_item(t) for t in torrents]

    def is_seeding(self, torrent: TorrentItem) -> bool:
        """Check if a torrent is seeding.

        Args:
            torrent: The torrent to check.

        Returns:
            True if the torrent is actively seeding.
        """
        try:
            t = self._client.get_torrent(torrent.hash, arguments=["status"])
            return t.status == transmission_rpc.Status.SEEDING
        except transmission_rpc.TransmissionError as exc:
            log.warning(
                "transmission_is_seeding_failed",
                hash=torrent.hash,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return False

    def get_content_path(self, torrent: TorrentItem) -> Path:
        """Resolve the filesystem path of a torrent's content.

        Single-file torrents return download_dir/filename.
        Multi-file torrents return download_dir/torrent_name.

        Args:
            torrent: The torrent to resolve.

        Returns:
            Path to the torrent's content on disk.

        Raises:
            ApiError: Torrent hash not found.
        """
        try:
            t = self._client.get_torrent(torrent.hash, arguments=["downloadDir", "name", "files"])
        except transmission_rpc.TransmissionError as exc:
            raise ApiError(
                provider=ProviderName.TRANSMISSION,
                http_status=404,
                message=f"Torrent {torrent.hash} not found: {exc}",
            ) from exc
        files = t.get_files()
        if len(files) == 1:
            return Path(t.download_dir) / files[0].name
        return Path(t.download_dir) / t.name

    # -- Protocol: mutations -------------------------------------------------

    def add(
        self,
        source: TorrentSource,
        *,
        category: str | None = None,
        tags: Sequence[str] = (),
        paused: bool = False,
        limits: TorrentLimits | None = None,
    ) -> str:
        """Add a torrent to Transmission (D1/D5/D7/D8/F-A).

        Labels encode category + tags per D5/F-A via :func:`_labels`:
        ``[category, *tags]`` when a category is set; the no-category sentinel
        ``["", *tags]`` when ``category is None`` and ``tags`` is non-empty;
        ``[]`` when both are empty. The read side (:func:`_split_labels`, used
        by :func:`_torrent_item`) inverts this exactly: ``labels[0] == ""`` →
        ``category=None`` with ``labels[1:]`` as tags.

        FINAL — open item #8 (the ``""`` sentinel is the settled representation,
        NOT an alternative left unchosen): category-less torrents WITH tags are
        added via the sentinel that :meth:`add_tags` already writes and
        :func:`_split_labels` already decodes. The sentinel does NOT lie about a
        category — ``_split_labels`` maps a leading ``""`` back to
        ``category=None``, and EVERY consumer of a torrent's category/tags reads
        that DECODED value (the ingest, sort-guard and cross-seed triage
        skips, which apply ``triage_skip_reason`` — ``SEED_PURE`` unscoped, the
        instance tag and ``SEED_ONLY`` under a scope — and the web staging
        category filter) — none reads raw ``labels[0]``. So ``add`` emits the
        sentinel directly instead of raising; the former
        ``UnsupportedCapabilityError`` for tags-without-category is REJECTED and
        removed, because it was the ONLY writer refusing a shape the rest of the
        client already round-trips (an inconsistency, not a real Transmission
        limitation). Rebuilding the sentinel here would desync from
        :func:`_labels`, so this path delegates to it.

        Duplicate adds are idempotent (torrent-duplicate → return info_hash, no
        exception). Passing limits raises UnsupportedCapabilityError (D8 — no
        silent ignore).

        Args:
            source: TorrentSource — magnet or file bytes.
            category: Category (becomes ``labels[0]``). ``None`` → no category;
                combined with non-empty ``tags`` the ``""`` sentinel leads the
                labels (F-A).
            tags: Tags. Appended after the category, or behind the ``""``
                sentinel when ``category is None``.
            paused: Add in paused state if True.
            limits: Must be None; raises if set (D8).

        Returns:
            info_hash of the added (or already-present) torrent.

        Raises:
            UnsupportedCapabilityError: ``limits`` is not None — Transmission has
                no per-torrent transfer-limit RPC (D8). This is the ONLY
                capability gap of the adder; tags-without-category is fully
                supported via the ``""`` sentinel (F-A) and never raises.
            TorrentAuthError: Transmission rejected the credentials.
            TorrentUnreachableError: The connection broke or timed out: whether
                Transmission took the torrent is not known.
            ApiError: Transmission refused the torrent, or its answer cannot be
                read (502).
        """
        if limits is not None:
            raise UnsupportedCapabilityError(
                "TransmissionClient does not support transfer limits. "
                "Gate via isinstance(client, TorrentLimiter) before passing limits."
            )
        torrent_arg: str | bytes
        if source.magnet is not None:
            torrent_arg = source.magnet
        else:
            assert source.file_bytes is not None  # guaranteed by TorrentSource.__post_init__
            torrent_arg = source.file_bytes
        try:
            result = self._client.add_torrent(
                torrent=torrent_arg,
                labels=_labels(category, list(tags)),
                paused=paused,
            )
            log.debug(
                "transmission_add_ok",
                echoed_hash=result.hash_string,
                source_hash=source.info_hash,
            )
            if result.hash_string.lower() != source.info_hash.lower():
                log.warning(
                    "transmission_add_hash_mismatch",
                    echoed_hash=result.hash_string,
                    source_hash=source.info_hash,
                    hint=(
                        "Transmission echoed a hash_string that differs"
                        " from the source-derived info_hash."
                        " Returning source.info_hash as canonical (D6)."
                    ),
                )
            return source.info_hash
        except transmission_rpc.TransmissionError as exc:
            # D7 idempotence — match both the lib's result-key form
            # ("torrent-duplicate") and the human-readable daemon-error form
            # ("duplicate torrent"). A message like "duplicate label rejected"
            # matches neither token and correctly re-raises.
            msg = str(exc).lower()
            if "torrent-duplicate" in msg or "duplicate torrent" in msg:
                log.debug("transmission_add_duplicate", info_hash=source.info_hash)
                return source.info_hash
            if isinstance(exc, (transmission_rpc.TransmissionAuthError, transmission_rpc.TransmissionConnectError)):
                _raise_neutral_torrent_error("add", exc)
            answer = exc.response if isinstance(exc.response, dict) else {}
            if answer.get("result", "success") != "success":
                # The daemon answered no: it holds nothing. No cause is chained, as for qBittorrent's « Fails. »:
                # that is what tells a refusal from a call that broke on the way.
                raise ApiError(
                    provider=ProviderName.TRANSMISSION, http_status=0, message=f"Transmission add refused: {exc}"
                ) from None
            # An answer that cannot be read (a gateway's page, an unknown body) says nothing of the torrent.
            raise ApiError(
                provider=ProviderName.TRANSMISSION, http_status=502, message=f"Transmission add failed: {exc}"
            ) from exc

    def pause(self, hash: str) -> None:
        """Stop a torrent by hash.

        Args:
            hash: Torrent info hash.
        """
        self._client.stop_torrent(ids=hash)

    def resume(self, hash: str) -> None:
        """Start a torrent by hash.

        Args:
            hash: Torrent info hash.
        """
        self._client.start_torrent(ids=hash)

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Remove a torrent by hash.

        Args:
            hash: Torrent info hash.
            delete_files: If True, also delete the downloaded data.
        """
        self._client.remove_torrent(ids=hash, delete_data=delete_files)

    def connection_status(self) -> str:
        """Say nothing of the client's network connection: Transmission's RPC carries no such word.

        Returns:
            ``""``, which the reswitch pass reads as an unknown connection and judges nothing on.
        """
        return ""

    def transfer_rate(self) -> int | None:
        """Say nothing of the whole client's rate: the reswitch never reaches it here (its connection is unknown).

        Returns:
            ``None``, which the reswitch pass reads as a rate not read and judges nothing on.
        """
        return None

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Add tags to an existing Transmission torrent (idempotent, read-first).

        Transmission stores category + tags in one flat ``labels`` list:
        ``labels = [category, *tags]``. We read the current labels via
        :func:`_split_labels` (which treats an empty-string ``labels[0]`` as the
        no-category sentinel), compute the new tag set (union, preserving order),
        then write back via :func:`_labels`. On a category-less torrent the tag
        lands behind the sentinel (``["", *tags]``) so it stays readable as a
        tag (F-A). Adding an already-present tag is a no-op.

        Args:
            info_hash: Lowercase-hex info hash of the target torrent.
            tags: Tag strings to add.
        """
        if not tags:
            return
        try:
            t = self._client.get_torrent(info_hash, arguments=["labels"])
            current_labels: list[str] = list(getattr(t, "labels", None) or [])
            category, existing_tags = _split_labels(current_labels)
            new_tags = existing_tags[:]
            for tag in tags:
                if tag not in new_tags:
                    new_tags.append(tag)
            self._client.change_torrent(ids=info_hash, labels=_labels(category, new_tags))
        except transmission_rpc.TransmissionError as exc:
            raise ApiError(
                provider=ProviderName.TRANSMISSION,
                http_status=502,
                message=f"Transmission add_tags failed: {exc}",
            ) from exc

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Remove tags from an existing Transmission torrent (idempotent, read-first).

        Reads current labels via :func:`_split_labels` (empty-string ``labels[0]``
        is the no-category sentinel), removes the requested tags from the tag
        portion, then writes back via :func:`_labels`. Removing the last tag from
        a category-less torrent collapses the labels back to ``[]``. Removing an
        absent tag is a no-op.

        Args:
            info_hash: Lowercase-hex info hash of the target torrent.
            tags: Tag strings to remove.
        """
        if not tags:
            return
        try:
            t = self._client.get_torrent(info_hash, arguments=["labels"])
            current_labels: list[str] = list(getattr(t, "labels", None) or [])
            category, existing_tags = _split_labels(current_labels)
            tags_to_remove = set(tags)
            new_tags = [tag for tag in existing_tags if tag not in tags_to_remove]
            self._client.change_torrent(ids=info_hash, labels=_labels(category, new_tags))
        except transmission_rpc.TransmissionError as exc:
            raise ApiError(
                provider=ProviderName.TRANSMISSION,
                http_status=502,
                message=f"Transmission remove_tags failed: {exc}",
            ) from exc


# -- Factory entry point -----------------------------------------------------


def build_client(
    name: str, entry: TorrentClientEntry, env: Mapping[str, str], *, connect: bool = True
) -> TransmissionClient:
    """Construct a TransmissionClient with pre-check.

    Args:
        name: Provider name (must be ``"transmission"``).
        entry: Client configuration from torrent.json5.
        env: Credential source.
        connect: Run the pre-check and reach Transmission now; ``False`` contacts nothing.

    Returns:
        A TransmissionClient instance.

    Raises:
        ApiError: Missing required credentials or bad auth.
        ConnectionError: Transmission unreachable.
    """
    username = env.get("TRANSMISSION_USERNAME", "")
    password = env.get("TRANSMISSION_PASSWORD", "")
    if not username or not password:
        raise ApiError(
            provider=ProviderName.TRANSMISSION,
            http_status=0,
            message="Missing TRANSMISSION_USERNAME or TRANSMISSION_PASSWORD",
        )

    if not connect:
        return TransmissionClient(entry.host, entry.port, username, password, connect=False)

    base_url = f"http://{entry.host}:{entry.port}"
    transport = HttpTransport(
        TransportPolicy(
            provider_name=f"{ProviderName.TRANSMISSION.value}-precheck",
            base_url=base_url,
            auth=LoginAuth(username, password),
            timeout_seconds=5,
        ),
        event_bus=EventBus(),
    )

    # Pre-check: POST a lightweight session_get to exercise auth + RPC stack.
    # 200 = reachable, 401 = bad creds, 409 = CSRF dance needed (normal).
    try:
        transport.post(
            "/transmission/rpc",
            data={
                "method": "session_get",
                "params": {"fields": ["version"]},
                "id": 1,
            },
        )
    except ApiError as e:
        if e.http_status == 401:
            raise
        if e.http_status != 409:
            raise

    log.debug("transmission_pre_check_ok", host=entry.host, port=entry.port)
    return TransmissionClient(entry.host, entry.port, username, password)


# -- Internal helpers --------------------------------------------------------


def _raise_neutral_torrent_error(op: str, exc: BaseException) -> NoReturn:
    """Translate a Transmission transport/auth exception into the family-neutral hierarchy.

    The listing calls raise what qBittorrent's raise (``qbittorrent._raise_neutral_torrent_error``),
    so a consumer (the ingest, the tunnels' client block and its probe) classifies both clients
    alike without importing ``transmission_rpc``.

    Args:
        op: The client operation name embedded in the resulting error message.
        exc: The caught ``transmission_rpc`` exception.

    Raises:
        TorrentAuthError: Transmission rejected the credentials (401).
        TorrentUnreachableError: Transmission could not be reached (a refused connection, a timeout).
    """
    provider = ProviderName.TRANSMISSION.value
    if isinstance(exc, transmission_rpc.TransmissionAuthError):
        raise TorrentAuthError(
            provider=provider,
            http_status=401,
            message=(
                f"Transmission {op} login failed: {exc}. Fix: check TRANSMISSION_USERNAME/TRANSMISSION_PASSWORD in .env"
            ),
        ) from exc
    raise TorrentUnreachableError(
        provider=provider, http_status=0, message=f"Transmission {op} unreachable: {exc}"
    ) from exc


def _split_labels(labels: list[str]) -> tuple[str | None, list[str]]:
    """Split a flat Transmission labels list into (category, tags) (D5/F-A).

    Transmission stores ``labels = [category, *tags]`` flat. An empty-string at
    ``labels[0]`` is the no-category sentinel (written by :func:`_labels` when a
    category-less torrent carries tags): in that case ``labels[1:]`` are the
    tags and the category is ``None``. This keeps tags readable as tags on
    category-less torrents — the property the triage skip
    (``triage_skip_reason``, which reads the tags) depends on.

    Args:
        labels: The torrent's flat labels list.

    Returns:
        A ``(category, tags)`` pair: ``category`` is ``None`` when ``labels`` is
        empty or its first element is the empty-string sentinel; ``tags`` is the
        remaining labels.
    """
    if labels and labels[0] == "":
        return None, list(labels[1:])
    if labels:
        return labels[0], list(labels[1:])
    return None, []


def _labels(category: str | None, tags: list[str]) -> list[str]:
    """Build Transmission labels list from category and tags (D5/F-A).

    Round-trip: write ``labels=[category, *tags]``; read back with
    :func:`_split_labels`. Category is deduped if it also appears in tags.

    No-category sentinel (F-A): when ``category is None`` and ``tags`` is
    non-empty, the leading slot is an empty string (``["", *deduped_tags]``) so
    the read side recovers the tags as tags rather than promoting the first tag
    to the category slot. ``category is None`` with no tags stays ``[]``; a set
    ``category`` is unchanged (``[category, *deduped_tags]``).

    Args:
        category: Category string or None.
        tags: Tag strings.

    Returns:
        Ordered list ``[category, *deduped_tags]``, or ``["", *deduped_tags]``
        when ``category`` is ``None`` and ``tags`` is non-empty, or ``[]`` when
        both are empty.
    """
    deduped_tags: list[str] = []
    for tag in tags:
        if tag not in deduped_tags:
            deduped_tags.append(tag)
    if category is not None:
        # Category leads; dedupe a tag that equals the category.
        return [category, *(tag for tag in deduped_tags if tag != category)]
    if deduped_tags:
        # No-category sentinel: keep tags readable as tags (F-A).
        return ["", *deduped_tags]
    return []


def _torrent_item(t: transmission_rpc.Torrent) -> TorrentItem:
    """Map a transmission-rpc Torrent object to a TorrentItem."""
    content_path = ""
    if t.download_dir:
        files = t.get_files()
        if len(files) == 1:
            content_path = str(Path(t.download_dir) / files[0].name)
        elif t.name:
            content_path = str(Path(t.download_dir) / t.name)

    category, tags = _split_labels(list(getattr(t, "labels", None) or []))

    added_on = None
    if t.added_date:
        if isinstance(t.added_date, datetime):
            added_on = t.added_date
        else:
            added_on = datetime.fromtimestamp(t.added_date)

    # done_date is optional — not present on in-progress torrents.
    done_date = getattr(t, "done_date", None)
    completion_on: int | None = None
    if done_date:
        if isinstance(done_date, datetime):
            completion_on = int(done_date.timestamp())
        else:
            # transmission-rpc typically returns datetime; handle int defensively.
            completion_on = int(done_date)

    # Transmission signals a broken torrent through a separate ``error`` code
    # (0 = ok; 1 = tracker warning; 2 = tracker error; 3 = local error, e.g.
    # data missing on disk) plus a human ``errorString``. get_by_hashes already
    # requests both fields; surface them so a broken torrent is VISIBLE (§8)
    # rather than shown as a healthy status. Tracker warnings (1) are transient
    # and not surfaced as an error.
    # eta: Transmission serves -1 (not available) / -2 (unknown) — honest None.
    eta_raw = getattr(t, "eta", None)
    if isinstance(eta_raw, timedelta):
        eta_raw = int(eta_raw.total_seconds())
    eta_seconds: int | None = int(eta_raw) if isinstance(eta_raw, (int, float)) and eta_raw >= 0 else None

    # secondsSeeding: seconds really seeded; absent or negative is an honest None.
    # transmission_rpc reads ``fields["secondsSeeding"]``: a reply that did not
    # request the field raises KeyError (not AttributeError), so getattr's
    # default would not catch it.
    try:
        seeding_raw = t.seconds_seeding
    except (AttributeError, KeyError):
        seeding_raw = None
    if isinstance(seeding_raw, timedelta):
        seeding_raw = int(seeding_raw.total_seconds())
    seeding_time_s: int | None = (
        int(seeding_raw)
        if isinstance(seeding_raw, (int, float)) and not isinstance(seeding_raw, bool) and seeding_raw >= 0
        else None
    )

    # rateUpload: bytes/s uploaded now (every listing requests it). Like secondsSeeding, a
    # reply that did not request it raises KeyError; negative or non-numeric is an honest
    # None. Transmission's other T3 facts are not requested, so they stay None.
    try:
        rate_upload_raw = t.rate_upload
    except (AttributeError, KeyError):
        rate_upload_raw = None
    upload_speed: int | None = (
        int(rate_upload_raw)
        if isinstance(rate_upload_raw, (int, float)) and not isinstance(rate_upload_raw, bool) and rate_upload_raw >= 0
        else None
    )

    daemon_error = getattr(t, "error", 0) or 0
    error_code: TorrentErrorCode | None = None
    if isinstance(daemon_error, int) and daemon_error >= 2:
        error_code = _TRANSMISSION_ERROR_CODES.get(daemon_error, TorrentErrorCode.OTHER)
        # The daemon's own text can carry a tracker URL (and its passkey): the log keeps it, the item does not.
        log.debug(
            "torrent_refused",
            info_hash=t.hash_string,
            error_code=error_code.value,
            daemon_error=daemon_error,
            daemon_text=str(getattr(t, "error_string", "") or "").strip(),
        )

    return TorrentItem(
        hash=t.hash_string,
        name=t.name,
        size_bytes=t.total_size,
        progress=float(t.percent_done),
        state=str(t.status),
        ratio=float(getattr(t, "ratio", 0.0) or 0.0),
        content_path=Path(content_path) if content_path else None,
        category=category,
        tags=tags,
        added_on=added_on,
        save_path=str(t.download_dir) if t.download_dir else "",
        completion_on=completion_on,
        error_code=error_code,
        eta_seconds=eta_seconds,
        seeding_time_s=seeding_time_s,
        upload_speed=upload_speed,
    )
