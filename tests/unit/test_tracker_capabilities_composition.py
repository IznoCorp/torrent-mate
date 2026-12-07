"""Tracker client capability composition tests (phase 11).

The historical monolithic ``TrackerClient`` Protocol was retired in
sub-phase 11.1 ; each concrete client now satisfies only the atomic
capabilities it actually implements (DESIGN §4). These tests pin the
``isinstance`` contract for ``C411Client`` and
``Tr4kerClient``. Since the login-style tracker was removed, NO client
implements ``FreeleechAware`` or ``TorrentDetailsProvider`` — the negative
assertions below are what keeps that honest. Likewise for
``AccountStatsReadable`` (the ratio AS THE TRACKER RECOGNISES IT,
NE-DOIT-PAS-1): a client claims it only on a documented endpoint — captured
(draupnirr, v3x) or published with its example answer (C411). A stub would be a
locally invented figure.
"""

from __future__ import annotations

import dataclasses
from unittest.mock import MagicMock

import pytest

from personalscraper.api.tracker._base import TrackerAccountStats
from personalscraper.api.tracker._contracts import (
    AccountStatsReadable,
    CategoryListable,
    FreeleechAware,
    TorrentDetailsProvider,
    TorrentSearchable,
)
from personalscraper.api.tracker.c411 import C411Client
from personalscraper.api.tracker.digitalcore import DigitalCoreClient
from personalscraper.api.tracker.draupnirr import DraupnirrClient
from personalscraper.api.tracker.tr4ker import Tr4kerClient
from personalscraper.api.tracker.v3x import V3xClient
from personalscraper.core.units import ByteSize


def _c411() -> C411Client:
    transport = MagicMock()
    return C411Client(transport=transport)


def _tr4ker() -> Tr4kerClient:
    transport = MagicMock()
    return Tr4kerClient(transport=transport)


def _draupnirr() -> DraupnirrClient:
    transport = MagicMock()
    return DraupnirrClient(transport=transport)


def _v3x() -> V3xClient:
    transport = MagicMock()
    return V3xClient(transport=transport)


def _digitalcore() -> DigitalCoreClient:
    transport = MagicMock()
    return DigitalCoreClient(transport=transport)


def test_tr4ker_client_is_torrent_searchable_isinstance() -> None:
    """``Tr4kerClient`` satisfies the ``TorrentSearchable`` capability."""
    assert isinstance(_tr4ker(), TorrentSearchable)


def test_tr4ker_client_is_category_listable_isinstance() -> None:
    """``Tr4kerClient`` satisfies the ``CategoryListable`` capability."""
    assert isinstance(_tr4ker(), CategoryListable)


def test_tr4ker_client_not_freeleech_aware_isinstance() -> None:
    """``Tr4kerClient`` deliberately does not implement ``FreeleechAware``.

    Same accurate composition as C411: Torznab exposes no per-torrent
    freeleech re-check, so the capability is not advertised — the state is
    captured at search time on ``TrackerResult.is_freeleech``.
    """
    assert not isinstance(_tr4ker(), FreeleechAware)


def test_tr4ker_client_not_details_provider_isinstance() -> None:
    """``Tr4kerClient`` deliberately does not implement ``TorrentDetailsProvider``."""
    assert not isinstance(_tr4ker(), TorrentDetailsProvider)


def test_c411_client_is_torrent_searchable_isinstance() -> None:
    """``C411Client`` satisfies the ``TorrentSearchable`` capability."""
    assert isinstance(_c411(), TorrentSearchable)


def test_c411_client_is_category_listable_isinstance() -> None:
    """``C411Client`` satisfies the ``CategoryListable`` capability."""
    assert isinstance(_c411(), CategoryListable)


def test_c411_client_not_freeleech_aware_isinstance() -> None:
    """``C411Client`` deliberately does not implement ``FreeleechAware``.

    The Torznab schema C411 exposes carries no freeleech flag, so the
    client refuses to advertise the capability — DESIGN §4 expects an
    accurate composition rather than a stub returning a constant.
    """
    assert not isinstance(_c411(), FreeleechAware)


def test_monolithic_tracker_client_protocol_dropped() -> None:
    """The legacy ``TrackerClient`` Protocol no longer exists.

    Importing it from ``personalscraper.api.tracker._base`` must fail
    so old call sites trip the loader rather than silently mis-typing
    the registry.
    """
    import personalscraper.api.tracker._base as base_mod

    assert not hasattr(base_mod, "TrackerClient"), (
        "TrackerClient(Protocol) was supposed to be dropped in sub-phase 11.1"
    )


@pytest.mark.parametrize("make", [_tr4ker, _digitalcore], ids=["tr4ker", "digitalcore"])
def test_a_client_without_a_captured_endpoint_does_not_claim_account_stats(make) -> None:
    """No captured account endpoint, no claim (NE-DOIT-PAS-1).

    tr4ker waits for the operator's ruling (K5 O-1); digitalcore has no such endpoint
    for a normal key at all (T-1 = A): its client never claims it.
    """
    assert not isinstance(make(), AccountStatsReadable)


@pytest.mark.parametrize("make", [_c411, _draupnirr, _v3x], ids=["c411", "draupnirr", "v3x"])
def test_a_client_with_a_documented_endpoint_claims_account_stats(make) -> None:
    """Draupnirr and v3x read ``GET /api/me`` (captured); C411 reads ``GET /api/user/profile``."""
    assert isinstance(make(), AccountStatsReadable)


@pytest.mark.parametrize("make", [_draupnirr, _v3x, _digitalcore], ids=["draupnirr", "v3x", "digitalcore"])
def test_a_new_tracker_client_composes_search_and_categories_only(make) -> None:
    """A tracker of the trackers-t1 brick composes the two search capabilities and nothing else."""
    client = make()

    assert isinstance(client, TorrentSearchable)
    assert isinstance(client, CategoryListable)
    assert not isinstance(client, FreeleechAware)
    assert not isinstance(client, TorrentDetailsProvider)


def test_a_client_with_account_stats_satisfies_the_capability() -> None:
    """The protocol is structural: a client exposing ``account_stats()`` claims it."""

    class _Reading:
        def account_stats(self) -> TrackerAccountStats:
            return TrackerAccountStats(
                provider="x", uploaded=ByteSize(2), downloaded=ByteSize(1), ratio=2.0, bonus=None, observed_at=0.0
            )

    assert isinstance(_Reading(), AccountStatsReadable)


def test_account_stats_carry_the_trackers_figure_unchanged() -> None:
    """The ratio is the tracker's own figure — absent stays absent, nothing derives it from the volumes."""
    stats = TrackerAccountStats(
        provider="x", uploaded=ByteSize(300), downloaded=ByteSize(100), ratio=None, bonus=None, observed_at=1.0
    )
    assert stats.ratio is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        stats.ratio = 3.0  # type: ignore[misc]
