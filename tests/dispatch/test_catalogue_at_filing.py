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


def _file_show(tmp_path: Path, test_config, *, never_seen: int) -> tuple[str, CatalogueStore]:
    """Run the dispatch step over a library of ``never_seen`` shows, the LAST of which it has just filed.

    Args:
        tmp_path: The test's scratch folder.
        test_config: The test configuration, pointed at the scratch stores.
        never_seen: How many library shows the catalogue has never seen; the newest is the filed one.

    Returns:
        The filed show's TVDB id and a read-only store over the catalogue after the step.
    """
    index = tmp_path / "library.db"
    conn = sqlite3.connect(str(index))
    conn.execute(
        "CREATE TABLE media_item (id INTEGER PRIMARY KEY, kind TEXT, canonical_provider TEXT, external_ids_json TEXT)"
    )
    conn.execute("CREATE TABLE item_attribute (item_id INTEGER, key TEXT, value TEXT)")
    for n in range(never_seen):
        series_id = str(333801 + n)
        conn.execute(
            "INSERT INTO media_item (kind, canonical_provider, external_ids_json) VALUES ('show', 'tvdb', ?)",
            (json.dumps({"tvdb": {"series_id": series_id, "episode_id": None}}),),
        )
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
            (n + 1, f"/d1/Show {series_id}"),
        )
    conn.commit()
    conn.close()
    filed_id = str(333801 + never_seen - 1)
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
        source=Path(f"/staging/Show {filed_id}"),
        destination=Path(f"/d1/Show {filed_id}"),
        disk="disk_1",
        action="moved",
    )

    with (
        patch("personalscraper.dispatch.run.run_dispatch", return_value=(StepReport(name="dispatch"), [filed])),
        patch("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance"),
    ):
        DispatchStep()(ctx)

    return filed_id, CatalogueStore.read_only(tmp_path / "acquire.db")


def test_a_show_filed_with_no_catalogue_row_has_one_after_the_dispatch_step(tmp_path: Path, test_config) -> None:
    """Filing a library show that the daily refresh never saw fills its catalogue_show / catalogue_episode rows.

    Without the fill the sheet reads its aired total as unknown until the next ``library-catalogue-refresh``
    (up to 24 h): the show is in ``library.db`` after the post-dispatch scan and nothing asks the providers for it.
    """
    filed_id, catalogue = _file_show(tmp_path, test_config, never_seen=1)
    try:
        episodes = catalogue.episodes("tvdb", filed_id)
    finally:
        catalogue.close()
    assert episodes is not None, "the filed show has no catalogue row: its aired total reads unknown until tomorrow"
    assert [(e.season, e.episode) for e in episodes] == [(1, 1), (1, 2)]


def test_the_show_just_filed_is_filled_first_among_more_never_seen_shows_than_the_cap(
    tmp_path: Path, test_config
) -> None:
    """Six never-seen library shows, the filed one the newest: the cap of five never leaves it behind."""
    filed_id, catalogue = _file_show(tmp_path, test_config, never_seen=6)
    try:
        episodes = catalogue.episodes("tvdb", filed_id)
    finally:
        catalogue.close()
    assert episodes is not None, "the show just filed was left behind five other never-seen shows"
