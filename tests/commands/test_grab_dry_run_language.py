"""F4 parity for the language rule: ``grab --dry-run`` reads the follow's original language as the grab does (row 857).

An untagged release is taken only when the medium's original language is French. The preview reads the
follow's stored language (``commands/grab.py``) and hands it to the same hard filter: a French original
shows its untagged release, a foreign one does not. Every title and group is invented.
"""

from __future__ import annotations

import io
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_acquire_context
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.commands.grab import _run_dry
from personalscraper.conf.models.acquire import BandwidthConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_REF = MediaRef(tmdb_id=990858)
_UNTAGGED = TrackerResult(
    provider="c411",
    tracker_id="u1",
    title="Quiet Harbour 2021 1080p WEB-DL x264-NOGRP",
    size=ByteSize(4_000_000_000),
    seeders=40,
    leechers=0,
    resolution="1080p",
    info_hash="ab" * 20,
    download_url="https://c411.test/t/u1",
)


def _preview(tmp_path: Path, original_language: str) -> str:
    """Preview the grab of an invented film of the given original language, its trackers answering one untagged release.

    Args:
        tmp_path: Pytest temp directory.
        original_language: The follow's stored original language.

    Returns:
        What the preview printed.
    """
    config = MagicMock()
    config.acquire.db_path = tmp_path / "acquire.db"
    config.acquire.bandwidth = BandwidthConfig()
    config.acquire.cadence = CadenceConfig()
    config.acquire.accepted_audio = ["VF"]
    config.acquire.max_episode_size_gb = config.acquire.max_film_size_gb = config.acquire.max_season_size_gb = 1000.0
    config.acquire.freeleech_only_trackers = []
    config.ranking = RankingConfig(min_seeders=1)
    config.tracker.providers = {}
    config.torrent.active_scope.return_value = None
    config.torrent.active_sandbox_categories.return_value = ()
    registry = MagicMock()
    registry.ranking = config.ranking
    registry.search_candidates.return_value = SearchOutcome(results=[_UNTAGGED], trackers_queried=1, trackers_errored=0)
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
                original_language=original_language,
            )
        )
        ctx.store.wanted.add(
            WantedItem(media_ref=_REF, kind="movie", status="available", enqueued_at=int(time.time()), followed_id=fid)
        )
        out = io.StringIO()
        assert ctx.grab is not None
        _run_dry(ctx, ctx.grab.service, Console(file=out, width=300), limit=None, tracker_providers={})
        return out.getvalue()
    finally:
        ctx.close()


@pytest.mark.parametrize(("original_language", "shown"), [("fr", True), ("en", False)])
def test_the_preview_reads_the_follow_s_original_language(tmp_path: Path, original_language: str, shown: bool) -> None:
    """A French original previews its untagged release; a foreign one refuses it, as the grab does."""
    assert (_UNTAGGED.title in _preview(tmp_path, original_language)) is shown
