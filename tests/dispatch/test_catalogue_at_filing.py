"""A show filed by the dispatch step has its aired catalogue at once, not at the next daily refresh."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SeasonInfo
from personalscraper.api.metadata.registry import UnknownProviderError
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._types import DispatchResult
from personalscraper.models import StepReport
from personalscraper.pipeline_steps import DispatchStep, StepContext


class _Tvdb:
    """A TVDB client that knows one show of one season of two episodes."""

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Answer the show's details."""
        return MediaDetails(
            provider="tvdb",
            provider_id=str(provider_id),
            title="Filed Show",
            series_status="Continuing",
            seasons=[SeasonInfo(season_number=1, episode_count=2)],
        )

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Answer the season's two aired episodes."""
        return [
            EpisodeInfo(episode_number=n, title=f"E{n}", air_date="2020-01-0%d" % n, season_number=season)
            for n in (1, 2)
        ]


def _only_tvdb(name: str) -> _Tvdb:
    """Look a provider up as the registry does: TVDB is configured, TMDB is not."""
    if name != "tvdb":
        raise UnknownProviderError(name)
    return _Tvdb()


def test_a_show_filed_with_no_catalogue_row_has_one_after_the_dispatch_step(tmp_path: Path, test_config) -> None:
    """Filing a library show that the daily refresh never saw fills its catalogue_show / catalogue_episode rows.

    Without the fill the sheet reads its aired total as unknown until the next ``library-catalogue-refresh``
    (up to 24 h): the show is in ``library.db`` after the post-dispatch scan and nothing asks the providers for it.
    """
    index = tmp_path / "library.db"
    conn = sqlite3.connect(str(index))
    conn.execute(
        "CREATE TABLE media_item (id INTEGER PRIMARY KEY, kind TEXT, canonical_provider TEXT, external_ids_json TEXT)"
    )
    conn.execute(
        "INSERT INTO media_item (kind, canonical_provider, external_ids_json) VALUES ('show', 'tvdb', ?)",
        (json.dumps({"tvdb": {"series_id": "333801", "episode_id": None}}),),
    )
    conn.commit()
    conn.close()
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = index
    registry = MagicMock()
    registry.get.side_effect = _only_tvdb
    app = SimpleNamespace(
        settings=MagicMock(name="settings"),
        config=test_config,
        event_bus=EventBus(),
        acquire=None,
        destruction=None,
        provider_registry=registry,
    )
    ctx = StepContext(
        app=app,  # type: ignore[arg-type]
        run_id=uuid4(),
        dry_run=False,
        interactive=False,
        verbose=False,
        upstream={},
        extras={},
    )
    filed = DispatchResult(
        source=Path("/staging/Filed Show"), destination=Path("/d1/Filed Show"), disk="disk_1", action="moved"
    )

    with (
        patch("personalscraper.dispatch.run.run_dispatch", return_value=(StepReport(name="dispatch"), [filed])),
        patch("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance"),
    ):
        DispatchStep()(ctx)

    catalogue = CatalogueStore.read_only(tmp_path / "acquire.db")
    try:
        episodes = catalogue.episodes("tvdb", "333801")
    finally:
        catalogue.close()
    assert episodes is not None, "the filed show has no catalogue row: its aired total reads unknown until tomorrow"
    assert [(e.season, e.episode) for e in episodes] == [(1, 1), (1, 2)]
