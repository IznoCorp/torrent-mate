"""K5 P5 — ``EntryTracker.of(item)``: the tracker a client entry runs on."""

from __future__ import annotations

import pytest

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.tracker._factory import _TRACKER_CLASSES
from personalscraper.app.trackers.entry_tracker import TRACKER_BASE_URLS, EntryTracker
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.tags import SEED_PURE


def _config() -> Config:
    """Build a Config naming ``c411`` (with an economy) and ``draupnirr`` (without one).

    Returns:
        A Config holding only the tracker section, the one ``EntryTracker`` reads.
    """
    return Config.model_construct(
        tracker=TrackerConfig(
            providers={
                "c411": TrackerProviderConfig(
                    enabled=True, economy=TrackerEconomyConfig(target_ratio=1.0, min_seed_time=259_200)
                ),
                "draupnirr": TrackerProviderConfig(enabled=True),
            }
        )
    )


def _item(*, tags: list[str] | None = None, tracker_url: str | None = None) -> TorrentItem:
    """Build a torrent with the given tags and announce URL.

    Args:
        tags: The client tags.
        tracker_url: The announce URL the client reports.

    Returns:
        The torrent.
    """
    return TorrentItem(
        hash="a" * 40,
        name="Some.Release.2026.1080p",
        size_bytes=1,
        progress=1.0,
        state="uploading",
        tags=tags or [],
        tracker_url=tracker_url,
    )


def test_a_tagged_grab_resolves_to_its_tag() -> None:
    """The grab's first tag naming a configured tracker wins, whatever the announce host says."""
    item = _item(tags=["c411", "movies"], tracker_url="https://draupnirr.xyz/announce/PASSKEY")

    assert EntryTracker(_config()).of(item) == "c411"


def test_a_tag_of_a_tracker_without_economy_still_resolves() -> None:
    """The configured trackers count, not only those with an economy."""
    item = _item(tags=["draupnirr"])

    assert EntryTracker(_config()).of(item) == "draupnirr"


def test_an_untagged_direct_add_is_matched_by_host() -> None:
    """No tag names a tracker: the configured tracker whose base host equals the announce host."""
    item = _item(tags=["movies"], tracker_url="https://c411.org/announce/PASSKEY")

    assert EntryTracker(_config()).of(item) == "c411"


def test_the_host_match_ignores_case_and_port() -> None:
    """The comparison is on the host: letter case and a port do not matter."""
    item = _item(tracker_url="https://DRAUPNIRR.XYZ:443/announce/PASSKEY")

    assert EntryTracker(_config()).of(item) == "draupnirr"


def test_an_unknown_host_is_none() -> None:
    """An announce host no configured tracker serves resolves to ``None``."""
    item = _item(tracker_url="https://other.example/announce/PASSKEY")

    assert EntryTracker(_config()).of(item) is None


def test_a_lookalike_host_is_none() -> None:
    """A host that merely ends with, or embeds, a tracker's host is not that tracker."""
    config = _config()

    assert EntryTracker(config).of(_item(tracker_url="https://evilc411.org/announce")) is None
    assert EntryTracker(config).of(_item(tracker_url="https://c411.org.evil.example/announce")) is None


def test_no_tag_and_no_url_is_none() -> None:
    """Nothing to read: ``None``."""
    assert EntryTracker(_config()).of(_item()) is None


def test_a_malformed_url_is_none() -> None:
    """An announce URL that does not parse to a host is ``None``, never an exception."""
    config = _config()

    assert EntryTracker(config).of(_item(tracker_url="not a url")) is None
    assert EntryTracker(config).of(_item(tracker_url="https://[bad/announce")) is None


def test_a_cross_seeds_entry_is_matched_by_its_announce_host() -> None:
    """A cross-seed's entry is tagged ``seed-pure`` and carries no tracker tag: its announce host names the tracker."""
    item = _item(tags=[SEED_PURE], tracker_url="https://draupnirr.xyz/announce/PASSKEY")

    assert EntryTracker(_config()).of(item) == "draupnirr"


def test_a_configured_tracker_without_a_client_class_is_skipped() -> None:
    """A configured name with no client class has no base URL to match: it never matches by host."""
    config = Config.model_construct(
        tracker=TrackerConfig(providers={"no-such-tracker": TrackerProviderConfig(enabled=True)})
    )

    assert EntryTracker(config).of(_item(tracker_url="https://c411.org/announce")) is None
    assert EntryTracker(config).of(_item(tags=["no-such-tracker"])) == "no-such-tracker"


def test_every_tracker_the_factory_builds_has_a_base_url() -> None:
    """A client added to the factory must be listed in ``TRACKER_BASE_URLS``, or its entries never match by host."""
    assert set(_TRACKER_CLASSES) == set(TRACKER_BASE_URLS)


def test_a_digitalcore_entry_resolves_by_the_host_of_its_base_url() -> None:
    """Digitalcore is listed in ``TRACKER_BASE_URLS``: an untagged entry announcing from its host is named after it."""
    config = Config.model_construct(
        tracker=TrackerConfig(providers={"digitalcore": TrackerProviderConfig(enabled=True)})
    )

    assert TRACKER_BASE_URLS["digitalcore"] == "https://digitalcore.club"
    assert EntryTracker(config).of(_item(tracker_url="https://digitalcore.club/announce/PASSKEY")) == "digitalcore"


def test_a_c411_entry_on_the_reserve_announce_host_is_matched() -> None:
    """C411 announces on a second domain too: an untagged entry reporting it is still C411's."""
    item = _item(tracker_url="https://tk.c411.tw/announce/PASSKEY")

    assert EntryTracker(_config()).of(item) == "c411"


def test_the_reserve_host_names_no_tracker_when_c411_is_not_configured() -> None:
    """The reserve host belongs to C411 alone, and only a configured tracker resolves."""
    config = Config.model_construct(tracker=TrackerConfig(providers={"digitalcore": TrackerProviderConfig()}))

    assert EntryTracker(config).of(_item(tracker_url="https://tk.c411.tw/announce/PASSKEY")) is None
    assert EntryTracker(_config()).of(_item(tracker_url="https://evil.c411.tw/announce/PASSKEY")) is None


@pytest.mark.parametrize(
    ("tracker", "host"),
    [("digitalcore", "tracker.digitalcore.club"), ("v3x", "announce.v3x.club"), ("v3x", "tk.v3x.tw")],
)
def test_a_torrent_added_by_hand_is_matched_by_the_host_it_really_announces_to(tracker: str, host: str) -> None:
    """These trackers announce on a host of their own: unmatched, the torrent got no seeding record.

    Its film could then never be deleted (« L'état de son partage n'est pas enregistré », replay of 2026-12-28).
    """
    config = Config.model_construct(tracker=TrackerConfig(providers={tracker: TrackerProviderConfig(enabled=True)}))

    assert EntryTracker(config).of(_item(tracker_url=f"https://{host}/announce/PASSKEY")) == tracker
