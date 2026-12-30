"""F4 parity for the cost limits: ``grab --dry-run`` applies them as the grab does, and prints what they refuse.

The preview runs the grab's own filter chain under the configured ceiling and freeleech-only trackers, so
its Top is a release the run would take; and it prints, per cause, how many releases it refused, with the
ceiling and the trackers. Every title and group is invented.
"""

from __future__ import annotations

import io
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from rich.console import Console

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_acquire_context
from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.commands.grab import _run_dry
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from personalscraper.i18n import t

_REF = MediaRef(tmdb_id=990859)
_LARGE = "Quiet Harbour 2021 MULTi 2160p WEB-DL x265-LARGE"
_COUNTED = "Quiet Harbour 2021 MULTi 1080p WEB-DL x264-COUNTED"
_SMALL = "Quiet Harbour 2021 MULTi 1080p WEB-DL x264-SMALL"


def _release(title: str, *, provider: str, size_gb: float, seeders: int) -> TrackerResult:
    """A French release whose tracker states no freeleech.

    Args:
        title: The release name.
        provider: The tracker that offers it.
        size_gb: Its size, in decimal gigabytes.
        seeders: Its seeders.

    Returns:
        The release.
    """
    return TrackerResult(
        provider=provider,
        tracker_id=title[-5:],
        title=title,
        size=ByteSize(int(size_gb * 1_000_000_000)),
        seeders=seeders,
        leechers=0,
        resolution="2160p" if "2160p" in title else "1080p",
        language="MULTI",
        info_hash=title[-5:].lower().ljust(40, "0"),
        download_url=f"https://{provider}.test/t/{title[-5:]}",
    )


_OFFERED = [
    _release(_LARGE, provider="draupnirr", size_gb=8.0, seeders=900),
    _release(_COUNTED, provider="c411", size_gb=1.1, seeders=400),
    _release(_SMALL, provider="draupnirr", size_gb=1.2, seeders=3),
]


def _preview(tmp_path: Path, limits: CostLimits | None) -> str:
    """Preview the grab of an invented film whose trackers answer the three releases.

    Args:
        tmp_path: Pytest temp directory.
        limits: The cost limits handed to the preview; ``None`` hands none.

    Returns:
        What the preview printed.
    """
    config = MagicMock()
    config.acquire = AcquireConfig(db_path=tmp_path / "acquire.db")
    config.ranking = RankingConfig(min_seeders=1)
    config.tracker.providers = {}
    config.torrent.active_scope.return_value = None
    config.torrent.active_sandbox_categories.return_value = ()
    registry = MagicMock()
    registry.ranking = config.ranking
    registry.search_candidates.return_value = SearchOutcome(results=_OFFERED, trackers_queried=2, trackers_errored=0)
    with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=registry):
        ctx = build_acquire_context(
            config, MagicMock(), event_bus=EventBus(), cb_policy=MagicMock(), torrent_client=MagicMock()
        )
    try:
        assert ctx.store is not None
        fid = ctx.store.follow.add(
            FollowedSeries(
                media_ref=_REF,
                title="Quiet Harbour",
                added_at=1,
                kind="movie",
                year=2021,
                original_title="Quiet Harbour",
                original_language="en",
            )
        )
        ctx.store.wanted.add(
            WantedItem(media_ref=_REF, kind="movie", status="available", enqueued_at=int(time.time()), followed_id=fid)
        )
        out = io.StringIO()
        kwargs = {} if limits is None else {"cost_limits": limits}
        assert ctx.grab is not None
        _run_dry(ctx, ctx.grab.service, Console(file=out, width=300), limit=None, tracker_providers={}, **kwargs)  # type: ignore[arg-type]
        return out.getvalue()
    finally:
        ctx.close()


def test_the_preview_takes_what_the_limits_allow_and_prints_what_they_refuse(tmp_path: Path) -> None:
    """Under a 1.5 GB ceiling and c411 freeleech-only, the Top is the small release, and each refusal is counted."""
    printed = _preview(tmp_path, CostLimits(max_episode_gb=9, max_film_gb=1.5, freeleech_only=frozenset({"c411"})))

    top = next(line for line in printed.splitlines() if t("cli_acquisition.grab.top_label") in line)
    assert _SMALL in top
    assert "over_size: 1 (1.5 GB)" in printed
    assert "not_freeleech: 1 (c411)" in printed


def test_the_preview_with_no_limit_ranks_as_before_and_prints_no_cost_refusal(tmp_path: Path) -> None:
    """With neither setting the best-seeded release is the Top, and no cost cause is printed."""
    printed = _preview(tmp_path, None)

    top = next(line for line in printed.splitlines() if t("cli_acquisition.grab.top_label") in line)
    assert _LARGE in top
    assert "over_size" not in printed
    assert "not_freeleech" not in printed
