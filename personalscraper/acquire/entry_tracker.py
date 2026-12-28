"""The tracker a client entry runs on (K5 DESIGN § 2.5, K6 DESIGN § 2.2).

A grab names its tracker by a TAG (``tags=[provider, *scope.grab_tags]``). A direct add, and a
cross-seed's entry (tagged ``seed-pure`` or its scope's cross-seed tags, never a tracker's), carry no
such tag: their tracker is read from the host of the announce URL the client reports instead.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from personalscraper.api.tracker.c411 import C411_DESCRIPTOR, C411_RESERVE_ANNOUNCE_HOST
from personalscraper.api.tracker.digitalcore import DIGITALCORE_ANNOUNCE_HOST, DIGITALCORE_BASE_URL, DigitalCoreClient
from personalscraper.api.tracker.draupnirr import DRAUPNIRR_DESCRIPTOR
from personalscraper.api.tracker.v3x import V3X_ANNOUNCE_HOSTS, V3X_BASE_URL, V3xClient

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.config import Config


#: The base URL of each tracker the engine has a client for, by its configured name. The tracker
#: factory's class table is private, so the public descriptors are listed here; a test fails when the
#: factory knows a tracker this table does not (a new client must be added to both).
TRACKER_BASE_URLS: Final[Mapping[str, str]] = {
    C411_DESCRIPTOR.provider_name: C411_DESCRIPTOR.base_url,
    DRAUPNIRR_DESCRIPTOR.provider_name: DRAUPNIRR_DESCRIPTOR.base_url,
    V3xClient.provider_name: V3X_BASE_URL,
    DigitalCoreClient.provider_name: DIGITALCORE_BASE_URL,
}


#: The announce hosts a tracker has besides its base URL's: a torrent added by hand carries no tag, and only its
#: announce host names its tracker.
_ANNOUNCE_HOSTS: Final[Mapping[str, tuple[str, ...]]] = {
    C411_DESCRIPTOR.provider_name: (C411_RESERVE_ANNOUNCE_HOST,),
    V3xClient.provider_name: V3X_ANNOUNCE_HOSTS,
    DigitalCoreClient.provider_name: (DIGITALCORE_ANNOUNCE_HOST,),
}


def _host_of(url: str) -> str | None:
    """Return the lower-cased host of *url*, port and credentials left out.

    Args:
        url: A URL (an announce URL carries the account's passkey: it is parsed, never logged).

    Returns:
        The host, or ``None`` when *url* does not parse to one.
    """
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


class EntryTracker:
    """Resolves the configured tracker a torrent-client entry runs on.

    Attributes:
        _names: The configured tracker names (``tracker.providers``), economy or not.
        _hosts: Each configured tracker's announce hosts (its base URL's, and a reserve one it
            has), mapped to the tracker's name (the first configured tracker wins a host two of
            them share).
        _unwritten: The configured trackers that declare no ``economy`` block: their seeding
            rules are not written (operator ruling O-3 B).
    """

    def __init__(self, config: Config) -> None:
        """Read the configured trackers and their announce hosts.

        Args:
            config: The loaded configuration; only ``tracker.providers`` is read.
        """
        self._names = frozenset(config.tracker.providers)
        self._unwritten = frozenset(
            name for name, provider in config.tracker.providers.items() if provider.economy is None
        )
        hosts: dict[str, str] = {}
        for name in config.tracker.providers:
            # A configured name with no client has no base URL: it only resolves by tag.
            base_url = TRACKER_BASE_URLS.get(name)
            host = _host_of(base_url) if base_url else None
            if host is not None:
                hosts.setdefault(host, name)
            for reserve in _ANNOUNCE_HOSTS.get(name, ()):
                hosts.setdefault(reserve, name)
        self._hosts = hosts

    def of(self, item: TorrentItem) -> str | None:
        """Return the tracker *item* runs on.

        The first tag naming a configured tracker wins (the rule the delete authority applies, over
        every configured tracker and not only those with an economy). Otherwise the configured
        tracker one of whose announce hosts equals the host of ``item.tracker_url``.

        Args:
            item: A torrent of the client.

        Returns:
            The tracker's configured name, or ``None`` when the entry runs on none of them.
        """
        for tag in item.tags:
            if tag in self._names:
                return tag
        if not item.tracker_url:
            return None
        host = _host_of(item.tracker_url)
        return self._hosts.get(host) if host is not None else None

    def rule_unknown(self, item: TorrentItem) -> bool:
        """Say whether *item*'s seeding rule is not written: the tracker arm of « unknown » (rows 832, 647).

        Read by the one predicate every decider shares (``acquire.delete_authority.obligation_state``):
        a torrent whose tracker (:meth:`of`, the widest resolver) is a configured tracker with no
        ``economy`` block is never free, whatever its obligation row says.

        Args:
            item: A torrent of the client.

        Returns:
            ``True`` when :meth:`of` names a configured tracker declaring no economy; ``False`` for a
            tracker with one, and for an entry on no configured tracker (the row alone decides then).
        """
        tracker = self.of(item)
        return tracker is not None and tracker in self._unwritten
