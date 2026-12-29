"""Tests for ``scrape_item`` — the scrape step on one medium (K4b P5b).

``scrape_item`` scrapes one staged folder and keeps, inside, what the batch does
after it: the item's ``ItemProgressed`` events and its decision write. The batch
``run_scrape`` reaches the same per-folder kernel once per medium.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.scraper.run import ScrapeContext, filed_records, open_scrape_context, run_scrape, scrape_item
from personalscraper.scraper.scraper import Scraper, ScrapeResult
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS


def _config(tmp_path: Path) -> MagicMock:
    """Config mock whose staging is ``tmp_path``, with no acquire store and no index.

    Args:
        tmp_path: Staging root.

    Returns:
        The config mock.
    """
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    return config


def _two_movies(tmp_path: Path) -> tuple[Path, Path]:
    """Create two staged movie folders.

    Args:
        tmp_path: Staging root.

    Returns:
        The two folders, in name order.
    """
    first = tmp_path / "001-MOVIES" / "Alpha (2024)"
    second = tmp_path / "001-MOVIES" / "Beta (2023)"
    for folder in (first, second):
        folder.mkdir(parents=True)
        (folder / "movie.mkv").write_bytes(b"\x00")
    return first, second


@pytest.fixture
def scraper(mock_registry: ProviderRegistry) -> Scraper:
    """A scraper over the mock registry whose ``scrape_movie`` reports the folder scraped.

    Args:
        mock_registry: The registry fixture from the scraper conftest.

    Returns:
        The scraper.
    """
    real = Scraper(
        MagicMock(), NamingPatterns(), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
    )
    real.scrape_movie = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda folder: ScrapeResult(media_path=folder, media_type="movie", action="scraped")
    )
    return real


def test_scrape_on_one_medium_leaves_the_other_untouched(tmp_path: Path, scraper: Scraper) -> None:
    """``scrape_item(A)`` scrapes A alone, and only A's events go out."""
    first, _second = _two_movies(tmp_path)
    bus = EventBus()
    events: list[ItemProgressed] = []
    bus.subscribe(ItemProgressed, events.append)

    result = scrape_item(first, ScrapeContext(scraper=scraper, config=_config(tmp_path), event_bus=bus))

    assert result.media_path == first
    assert result.action == "scraped"
    scraper.scrape_movie.assert_called_once_with(first)  # type: ignore[attr-defined]
    assert [(event.item, event.status) for event in events] == [(first.name, "started"), (first.name, "matched")]


def test_scrape_item_writes_its_decision(tmp_path: Path, scraper: Scraper) -> None:
    """An item the scrape leaves to a decision is written to the decision queue, inside the kernel."""
    first, _second = _two_movies(tmp_path)
    scraper.scrape_movie = MagicMock(  # type: ignore[method-assign]
        return_value=ScrapeResult(
            media_path=first, media_type="movie", action="queued_for_decision", decision_trigger="ambiguous"
        )
    )
    config = _config(tmp_path)
    config.app_db_path = tmp_path / "app.db"

    writer = MagicMock()
    scrape_item(first, ScrapeContext(scraper=scraper, config=config, event_bus=EventBus(), decisions=writer))

    writer.upsert.assert_called_once()
    assert writer.upsert.call_args.kwargs["staging_path"] == first
    assert writer.upsert.call_args.kwargs["trigger"] == "ambiguous"
    writer.mark_superseded_orphans.assert_called_once_with()


def test_the_question_is_written_before_its_event_goes_out(tmp_path: Path, scraper: Scraper) -> None:
    """The event has a page read the questions again: sent first, that reading misses the one it announces."""
    first, _second = _two_movies(tmp_path)
    scraper.scrape_movie = MagicMock(  # type: ignore[method-assign]
        return_value=ScrapeResult(
            media_path=first, media_type="movie", action="queued_for_decision", decision_trigger="ambiguous"
        )
    )
    config = _config(tmp_path)
    config.app_db_path = tmp_path / "app.db"
    bus, writer = EventBus(), MagicMock()
    order: list[str] = []
    writer.upsert.side_effect = lambda **_: order.append("written")
    bus.subscribe(ItemProgressed, lambda event: order.append(event.status))

    scrape_item(first, ScrapeContext(scraper=scraper, config=config, event_bus=bus, decisions=writer))

    assert order[0] == "written"
    assert len(order) > 1, "its events went out"


def test_a_folder_outside_the_media_categories_is_refused(tmp_path: Path, scraper: Scraper) -> None:
    """A folder under neither the movie nor the TV category has no scrape: refused."""
    stray = tmp_path / "elsewhere" / "Stray"
    stray.mkdir(parents=True)

    with pytest.raises(ValueError, match="Stray"):
        scrape_item(stray, ScrapeContext(scraper=scraper, config=_config(tmp_path), event_bus=EventBus()))

    scraper.scrape_movie.assert_not_called()  # type: ignore[attr-defined]


def test_the_batch_calls_the_kernel_once_per_medium(tmp_path: Path, scraper: Scraper) -> None:
    """``run_scrape`` over two media reaches the per-folder kernel once for each."""
    first, second = _two_movies(tmp_path)

    with (
        patch("personalscraper.scraper.run._has_unscraped_items", return_value=True),
        patch("personalscraper.scraper.run.Scraper", return_value=scraper),
        patch.object(scraper, "scrape_movie_folder", wraps=scraper.scrape_movie_folder) as spy,
    ):
        report = run_scrape(
            MagicMock(), _config(tmp_path), event_bus=EventBus(), registry=MagicMock(), journal=RecordingJournal()
        )

    assert [call.args[0] for call in spy.call_args_list] == [first, second]
    assert report.success_count == 2


def test_scrape_on_one_show_takes_the_tv_kernel(tmp_path: Path, scraper: Scraper) -> None:
    """``scrape_item`` on a staged show scrapes it through the TV kernel; the movie beside it is untouched."""
    movie, _other = _two_movies(tmp_path)
    show = tmp_path / "002-TVSHOWS" / "Show (2024)"
    (show / "Season 01").mkdir(parents=True)
    (show / "Season 01" / "Show.S01E01.mkv").write_bytes(b"\x00")
    scraper.scrape_tvshow = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda folder: ScrapeResult(media_path=folder, media_type="tvshow", action="scraped")
    )
    bus = EventBus()
    events: list[ItemProgressed] = []
    bus.subscribe(ItemProgressed, events.append)

    with patch.object(scraper, "scrape_tvshow_folder", wraps=scraper.scrape_tvshow_folder) as spy:
        result = scrape_item(show, ScrapeContext(scraper=scraper, config=_config(tmp_path), event_bus=bus))

    spy.assert_called_once_with(show)
    assert result.media_path == show
    assert result.media_type == "tvshow"
    scraper.scrape_tvshow.assert_called_once_with(show)  # type: ignore[attr-defined]
    scraper.scrape_movie.assert_not_called()  # type: ignore[attr-defined]
    assert {event.item for event in events} == {show.name}
    assert movie.exists()


def test_the_scrape_context_settles_a_tie_toward_the_followed_media(
    tmp_path: Path, mock_registry: ProviderRegistry
) -> None:
    """The context's scraper carries the followed ids, as the batch's does (prod's L'Odyssée tie-break).

    Without them a tie the CLI run settles toward the followed media is queued as a decision in a tunnel.
    """
    followed = {"movie": frozenset({("tmdb", 1)}), "tvshow": frozenset()}
    with (
        patch("personalscraper.scraper.run._open_provenance_store", return_value=None),
        patch("personalscraper.scraper.run._build_follow_tvdb_resolver", return_value=None),
        patch("personalscraper.scraper.run._build_provenance_movie_resolver", return_value=None),
        patch("personalscraper.scraper.run._build_followed_ids", return_value=followed),
        patch("personalscraper.scraper.run.Scraper", return_value=MagicMock()) as scraper_class,
        open_scrape_context(
            MagicMock(), _config(tmp_path), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
        ),
    ):
        pass

    assert scraper_class.call_args.kwargs["followed_ids"] == followed


@pytest.mark.parametrize("configured", [False, True])
def test_the_scrape_context_never_takes_unread_seeding_records_for_none(
    tmp_path: Path, mock_registry: ProviderRegistry, configured: bool
) -> None:
    """No store configured: nothing is recorded to move. One configured that did not open: unknown, said ``None``.

    Killed by: answering « no records » for a store that failed to open (the folder then loses what it owes).
    """
    config = _config(tmp_path)
    config.acquire.db_path = tmp_path / "acquire.db" if configured else None

    records = filed_records(config, None)

    assert records is None if configured else isinstance(records, NoFiledRecords)


def test_the_scrape_context_holds_the_provenance_store_open_for_its_block(
    tmp_path: Path, mock_registry: ProviderRegistry
) -> None:
    """The context's scraper is built as the batch's, never interactive; its store is closed after."""
    store = MagicMock()
    built = MagicMock()
    with (
        patch("personalscraper.scraper.run._open_provenance_store", return_value=store),
        patch("personalscraper.scraper.run._build_follow_tvdb_resolver", return_value=None),
        patch("personalscraper.scraper.run._build_provenance_movie_resolver", return_value=None),
        patch("personalscraper.scraper.run.Scraper", return_value=built) as scraper_class,
    ):
        bus = EventBus()
        with open_scrape_context(
            MagicMock(), _config(tmp_path), event_bus=bus, registry=mock_registry, journal=RecordingJournal()
        ) as ctx:
            assert ctx.scraper is built
            assert ctx.event_bus is bus
            assert ctx.dry_run is False
            store.close.assert_not_called()

    store.close.assert_called_once_with()
    kwargs = scraper_class.call_args.kwargs
    assert kwargs["interactive"] is False
    assert kwargs["registry"] is mock_registry
    assert kwargs["provenance"] is store.provenance
