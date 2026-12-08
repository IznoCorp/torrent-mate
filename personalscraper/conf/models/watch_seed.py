"""Watch + cross-seed configuration models (watch-seed feature).

See docs/features/watch-seed/DESIGN.md §Config.
"""

from pydantic import Field

from personalscraper.conf.models._base import _StrictModel


class WatchConfig(_StrictModel):
    """Watcher daemon configuration.

    Attributes:
        enabled: Global kill-switch for the watcher daemon. When False,
            ``personalscraper watch`` exits immediately.
        poll_interval_s: Seconds between poll cycles (default 60).
        debounce_s: GRACE delay, counted only while NOTHING is downloading — a new
            download resets it (product-intent §14.3 quiescence gate). Default 60 s:
            the counter measures silence since the last arrival, so it no longer needs
            to be long enough to cover a whole batch. Also the quiet window after a
            do not fire another run during this window (default 900 = 15 min).
        safety_net_hours: If no successful pipeline run for this many hours,
            fire a safety-net run regardless of debounce (default 24).
    """

    enabled: bool = False
    poll_interval_s: int = Field(default=60, ge=10, le=3600)
    debounce_s: int = Field(default=60, ge=10, le=86400)
    safety_net_hours: int = Field(default=24, ge=1, le=168)


class CrossSeedConfig(_StrictModel):
    """Cross-seeding engine configuration.

    Attributes:
        enabled: Global kill-switch. When False, all cross-seed activity
            (per-completion + sweep) is disabled.
        max_searches_per_day: Daily quota of search operations. Every search
            counts: a completion, a hand search, the back-catalog sweep and the
            CLI. One unit is one torrent's search, whatever the number of
            trackers; a skipped torrent costs nothing. The day is the local
            calendar day.
        min_delay_between_searches_s: Minimum seconds between two search
            operations (throttle), shared by every process.
        exclude_recent_search_days: Skip torrents whose info_hash was already
            searched within this many days.
        verify_timeout_s: Maximum seconds to wait for the torrent client to
            recheck a freshly injected cross-seed.  When this deadline passes
            without a definitive progress≥1.0 observation the injection is
            rejected with reason ``"verify_timeout"`` (deadline passed, no
            definitive verdict).  Reason ``"recheck_failed"`` is reserved for
            a future poll observation of a definitive check-failed state (e.g.
            torrent present, progress stuck, and qBit reports the recheck
            finished).  Default 900 s (15 min) — realistic for large media
            over macFUSE/NTFS.
    """

    enabled: bool = False
    max_searches_per_day: int = Field(default=250, ge=1)
    min_delay_between_searches_s: int = Field(default=30, ge=5)
    exclude_recent_search_days: int = Field(default=3, ge=1)
    verify_timeout_s: int = Field(default=900, ge=30, le=7200)
