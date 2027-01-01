"""The download client's entries, as the trackers' read models list them (K5 DESIGN § 2.5).

One listing of the whole client, filtered as the watcher's poll filters it: a sandbox keeps its own
category; production, scoped or not, leaves out the sandboxes sharing the client. The hashes of every
entry are kept beside them, since « the torrent left the client » is true only of a hash NO category
holds.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.api.torrent import TORRENT_LISTING_ERRORS, in_sandbox, scoped, triage_skip_reason
from personalscraper.conf.models.api_config import ProductionScope
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.conf.models.api_config import ClientScope, TorrentConfig

__all__ = ["ClientEntries", "ClientSession", "is_cross_seed", "list_client", "own_entries", "read_client"]

log = get_logger("app.trackers.entries")

#: Borrows the download client for one read (``lambda: shared_torrent_client(config.torrent)``); it
#: yields ``None`` when no client is configured.
type ClientSession = Callable[[], AbstractContextManager[TorrentLister | None]]


@dataclass(frozen=True)
class ClientEntries:
    """What one listing of the client answered.

    Attributes:
        entries: This instance's torrents.
        held: The lower-case hash of every torrent the client holds, whoever's.
    """

    entries: tuple[TorrentItem, ...]
    held: frozenset[str]


def read_client(torrent: TorrentConfig, session: ClientSession) -> ClientEntries | None:
    """List the client once.

    Args:
        torrent: The ``torrent`` section: the instance's scope and its sandboxes.
        session: Borrows the client.

    Returns:
        The listing, or ``None`` when no client is configured or the client does not answer
        (a ``TorrentClientError``, a lockout, a connection fault).
    """
    items = list_client(session)
    if items is None:
        return None
    return ClientEntries(entries=own_entries(items, torrent), held=frozenset(item.hash.lower() for item in items))


def list_client(session: ClientSession) -> list[TorrentItem] | None:
    """List every torrent of the client, whoever's.

    Args:
        session: Borrows the client.

    Returns:
        The torrents, or ``None`` when no client is configured or the client does not answer.
    """
    try:
        with session() as client:
            return None if client is None else client.get_by_hashes(client.get_all_hashes())
    except TORRENT_LISTING_ERRORS as exc:
        # The type only: a connection error's text carries the client's URL.
        log.warning("app.trackers.entries.client_unavailable", error=type(exc).__name__)
        return None


def own_entries(items: Iterable[TorrentItem], torrent: TorrentConfig) -> tuple[TorrentItem, ...]:
    """Keep the entries this instance owns in a shared client.

    ``scoped`` says which by the scope; an unscoped instance also leaves out the sandboxes it lists. A
    sandbox also requires every instance tag, as its triage does: a torrent filed under its category by
    hand, untagged, is not one it added, and none of the web's reads or gestures may reach it.

    Args:
        items: Torrents as the client lists them.
        torrent: The ``torrent`` section: the instance's scope and its sandboxes.

    Returns:
        This instance's entries, in the client's order.
    """
    scope = torrent.active_scope()
    sandboxes = torrent.active_sandbox_categories()
    required = () if scope is None or isinstance(scope, ProductionScope) else scope.instance_tags
    return tuple(
        item
        for item in scoped(items, scope)
        if not in_sandbox(item.category, sandboxes) and all(tag in (item.tags or []) for tag in required)
    )


def is_cross_seed(item: TorrentItem, scope: ClientScope | None) -> bool:
    """Say whether an entry carries the cross-seed tag.

    Args:
        item: A torrent of the client.
        scope: The instance's scope: a scoped instance tags its cross-seeds ``seed-only``, an
            unscoped one ``seed-pure``. Production reads ``seed-only`` as its triage does.

    Returns:
        ``True`` when it carries that tag.
    """
    if isinstance(scope, ProductionScope):
        return triage_skip_reason(item, scope) == "seed_only"
    return (SEED_PURE if scope is None else SEED_ONLY) in item.tags
