"""Public API of the torrent family.

Names are resolved lazily so importing the package pulls no client.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentErrorCode as TorrentErrorCode
    from personalscraper.api.torrent._base import TorrentLimits as TorrentLimits
    from personalscraper.api.torrent._base import TorrentSource as TorrentSource
    from personalscraper.api.torrent._base import client_name as client_name
    from personalscraper.api.torrent._base import in_sandbox as in_sandbox
    from personalscraper.api.torrent._base import is_ratio as is_ratio
    from personalscraper.api.torrent._base import list_whole as list_whole
    from personalscraper.api.torrent._base import parse_torrent_layout as parse_torrent_layout
    from personalscraper.api.torrent._base import scoped as scoped
    from personalscraper.api.torrent._base import scoped_hashes as scoped_hashes
    from personalscraper.api.torrent._base import triage_skip_reason as triage_skip_reason
    from personalscraper.api.torrent._contracts import TorrentAdder as TorrentAdder
    from personalscraper.api.torrent._contracts import TorrentInjector as TorrentInjector
    from personalscraper.api.torrent._errors import TORRENT_LISTING_ERRORS as TORRENT_LISTING_ERRORS
    from personalscraper.api.torrent._errors import TorrentAuthError as TorrentAuthError
    from personalscraper.api.torrent._errors import TorrentClientError as TorrentClientError
    from personalscraper.api.torrent._errors import TorrentUnreachableError as TorrentUnreachableError
    from personalscraper.api.torrent._errors import add_refused as add_refused
    from personalscraper.api.torrent._factory import build_active_torrent_client as build_active_torrent_client

#: Public name -> the module that defines it, imported on first access: an eager import here would
#: pull that module's tree into every ``import`` of the package (``--help`` included).
_LAZY: dict[str, str] = {
    "add_refused": "personalscraper.api.torrent._errors",
    "parse_torrent_layout": "personalscraper.api.torrent._base",
    "TorrentSource": "personalscraper.api.torrent._base",
    "TorrentLimits": "personalscraper.api.torrent._base",
    "TORRENT_LISTING_ERRORS": "personalscraper.api.torrent._errors",
    "TorrentAdder": "personalscraper.api.torrent._contracts",
    "TorrentAuthError": "personalscraper.api.torrent._errors",
    "TorrentClientError": "personalscraper.api.torrent._errors",
    "TorrentErrorCode": "personalscraper.api.torrent._base",
    "TorrentInjector": "personalscraper.api.torrent._contracts",
    "TorrentUnreachableError": "personalscraper.api.torrent._errors",
    "build_active_torrent_client": "personalscraper.api.torrent._factory",
    "client_name": "personalscraper.api.torrent._base",
    "in_sandbox": "personalscraper.api.torrent._base",
    "list_whole": "personalscraper.api.torrent._base",
    "scoped": "personalscraper.api.torrent._base",
    "scoped_hashes": "personalscraper.api.torrent._base",
    "is_ratio": "personalscraper.api.torrent._base",
    "triage_skip_reason": "personalscraper.api.torrent._base",
}

__all__ = [
    "add_refused",
    "parse_torrent_layout",
    "TorrentSource",
    "TorrentLimits",
    "TORRENT_LISTING_ERRORS",
    "TorrentAdder",
    "TorrentAuthError",
    "TorrentClientError",
    "TorrentErrorCode",
    "TorrentInjector",
    "TorrentUnreachableError",
    "build_active_torrent_client",
    "client_name",
    "in_sandbox",
    "list_whole",
    "scoped",
    "scoped_hashes",
    "is_ratio",
    "triage_skip_reason",
]


def __getattr__(name: str) -> Any:
    """Resolve a public name on first access (PEP 562).

    Args:
        name: The attribute looked up on the package.

    Returns:
        The object the name stands for.

    Raises:
        AttributeError: ``name`` is not one of this package's public names.
    """
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module), name)
