"""A show filed while TVDB's list in the client's language was down: owed its titles, then named by its rescrape."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.app.owed.episode_titles import EPISODE_TITLES
from personalscraper.app.owed.model import Outcome, OwedContext, OwedMedium, medium_keys
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.maintenance.rescraper import _rescrape_item
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.owed import OwedKindId, is_owed, note_owed, note_unread_titles
from personalscraper.scraper.existing_validator import ExistingValidatorMixin
from personalscraper.scraper.nfo_generator import NFOGenerator
from personalscraper.scraper.tv_service import TvServiceMixin

from .conftest import Library

_SHOW = "tvshow:tvdb:501"


@pytest.mark.parametrize(("unread", "owed"), [(True, True), (False, False)])
def test_a_filing_notes_the_titles_it_could_not_read(library: Library, unread: bool, owed: bool) -> None:
    """The scrape filed the default list's titles and nothing ever corrected them."""
    library.store.owed.rows()  # the store is opened and migrated before anything is filed
    show = library.root / "Orbit"
    (show / "Saison 01").mkdir(parents=True)
    episode = {"title": "The Departure", "still_path": "", "title_fallback": True, "title_unread": unread}
    scraper = SimpleNamespace(
        config=library.config,
        dry_run=False,
        _ordered_episode_providers=lambda *_args: ["tvdb"],
        _fetch_season_with_fallback=lambda _season, _providers: {(1, 1): episode},
    )

    TvServiceMixin._build_episode_map(
        scraper,  # type: ignore[arg-type]
        show,
        SimpleNamespace(source="tvdb", api_id=501),
        None,
        "Episode",
    )

    assert is_owed(library.config.app_db_path, [_SHOW], OwedKindId.EPISODE_TITLES) is owed


def test_the_repair_of_a_scraped_folder_notes_them_too_and_a_dry_run_does_not(library: Library, tmp_path: Path) -> None:
    """A new episode dropped in a scraped show takes its title by another way."""
    library.store.owed.rows()
    episodes = {(1, 1): {"title": "The Departure", "title_unread": True}}
    for dry_run, owed in ((True, False), (False, True)):
        repair = SimpleNamespace(config=library.config, dry_run=dry_run)
        ExistingValidatorMixin._note_unread_titles(repair, 501, episodes, tmp_path)  # type: ignore[arg-type]
        assert is_owed(library.config.app_db_path, [_SHOW], OwedKindId.EPISODE_TITLES) is owed


def test_a_store_that_is_not_there_never_fails_a_filing(tmp_path: Path) -> None:
    """The note follows the act: it cannot undo it."""
    note_unread_titles(tmp_path / "absent.db", 501, {(1, 1): {"title_unread": True}}, tmp_path)
    (tmp_path / "broken.db").write_text("not a database")
    note_unread_titles(tmp_path / "broken.db", 501, {(1, 1): {"title_unread": True}}, tmp_path)

    assert is_owed(tmp_path / "broken.db", [_SHOW], OwedKindId.EPISODE_TITLES) is False


def test_a_retry_before_the_filing_waits_for_the_episodes_noted(library: Library, tmp_path: Path) -> None:
    """The show was held, its new episode still staged: the ones in place were right, and the note was dropped."""
    library.store.owed.rows()
    item = library.index.item("Orbit", kind="show", tvdb="501", created=int(library.now))
    library.index.episodes(item, 1, range(1, 2), folder="series/Orbit/Saison 01")
    season = library.root / "series" / "Orbit" / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01 - Le Départ.mkv").write_bytes(b"episode")
    staged = tmp_path / "Orbit"
    staged.mkdir()
    for name in ("Orbit.S01E02.mkv", "Orbit.S01E03.mkv"):
        (staged / name).write_bytes(b"episode")
    unread = {(1, number): {"title_unread": True} for number in (1, 2, 3)}
    note_unread_titles(library.config.app_db_path, 501, unread, staged)
    [row] = library.store.owed.rows()
    assert row.progress is not None and set(json.loads(row.progress)) == {"S01E02", "S01E03"}

    titles = ("Le Départ", "Le Retour", "La Fin")
    listed = [
        EpisodeInfo(season_number=1, episode_number=number, title=title) for number, title in enumerate(titles, start=1)
    ]
    details = SeasonDetails(provider="tvdb", tv_id="501", season_number=1, episodes=listed)
    asked: list[int] = []
    client = SimpleNamespace(get_series_episodes=lambda _series, number: asked.append(number) or details)
    context = OwedContext(
        library.config,
        SimpleNamespace(get=lambda _name: client),  # type: ignore[arg-type]
        EventBus(),
        library.rescrapes.append,
        MagicMock(),
    )
    with LibraryIndex(library.index.path).reader() as reader:
        held = next(one for one in reader.live_items() if one.item_id == item)
    medium = OwedMedium(medium_keys(held.kind, dict(held.ids)), held, season.parent, progress=row.progress)

    # NONE FILED: nothing is asked, and the note stays.
    before = EPISODE_TITLES.obtain(context, medium)
    assert (before.outcome, before.unfiled, asked) == (Outcome.BUSY, True, [])
    # ONE FILED: it is named again, and the note keeps both.
    (season / "S01E02 - The Return.mkv").write_bytes(b"episode")
    first = EPISODE_TITLES.obtain(context, medium)
    assert (first.outcome, first.progress, library.rescrapes) == (Outcome.ASKED, row.progress, [item])
    # THAT ONE RIGHT: the other is still waited for.
    (season / "S01E02 - The Return.mkv").rename(season / "S01E02 - Le Retour.mkv")
    second = EPISODE_TITLES.obtain(context, medium)
    assert second.unfiled
    assert (second.outcome, json.loads(second.progress or "{}")) == (Outcome.FAILED, {"S01E03": True})
    # BOTH THERE, and right.
    (season / "S01E03 - La Fin.mkv").write_bytes(b"episode")
    assert EPISODE_TITLES.obtain(context, medium).outcome is Outcome.OBTAINED


@pytest.mark.parametrize("owed", [True, False])
def test_the_rescrape_names_again_the_episodes_of_a_show_owed_its_titles(library: Library, owed: bool) -> None:
    """Every file bears an episode number: nothing looked wrong, and the rescrape renamed none."""
    library.store.owed.rows()
    app_db = library.config.app_db_path
    if owed:
        note_owed(app_db, _SHOW, OwedKindId.EPISODE_TITLES, "season 1")
    show = library.root / "Orbit (2020)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01 - The Departure.mkv").write_bytes(b"episode")
    (show / "tvshow.nfo").write_text('<tvshow><title>Orbit</title><uniqueid type="tvdb">501</uniqueid></tvshow>')

    with (
        patch("personalscraper.maintenance.rescraper._resolve_tmdb_id", return_value=("501", "nfo", 1.0, "tvdb")),
        patch(
            "personalscraper.scraper._tvdb_convert.fetch_show_data",
            return_value=({"name": "Orbit", "first_air_date": "2020-01-01", "networks": []}, None),
        ),
        patch(
            "personalscraper.maintenance.rescraper._fetch_episodes",
            return_value={(1, 1): {"title": "Le Départ", "still_path": ""}},
        ),
        patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
    ):
        _rescrape_item(
            media_dir=show,
            media_type="tvshow",
            disk="Disk1",
            category="tv_shows",
            title="Orbit",
            year=2020,
            registry=MagicMock(),
            nfo_gen=NFOGenerator(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=False,
            force=True,
            app_db=app_db,
        )

    assert (season / "S01E01 - Le Départ.mkv").exists() is owed
