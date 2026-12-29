"""What the filed media still miss, over the wire."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.api.metadata._base import MediaDetails
from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.facts import ProviderSheet
from personalscraper.app.library.sheets import MediaSheets
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.app.store.plex_gone_repository import PlexGoneRow
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from tests.unit.app.library.world import FixtureIndex


def test_the_list_names_the_medium_what_it_misses_and_the_next_try(
    test_config: Config, v1_client: Callable[..., TestClient]
) -> None:
    """A show filed under another language's titles, never tried; the reading asks the right to see the system.

    With it, the deleted medium Plex answered it still lists; not the one it was not asked about yet.
    """
    library_db = Path(test_config.indexer.db_path)
    library_db.parent.mkdir(parents=True, exist_ok=True)
    index = FixtureIndex(library_db)
    index.episodes(index.item("Orbit", kind="show", year=2020, tvdb="501"), 1, [1], folder="series/Orbit/Saison 01")
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))
    assert client.get("/maintenance/owed").json() == {"media": [], "stillInPlex": []}
    store = AppStore(test_config.app_db_path)
    store.owed.save(OwedRow(medium="tvshow:tvdb:501", kind="episode_titles", since=1.0, next_try=1_798_974_000.0))
    gone = Path("/d1") / test_config.category("tv_shows").folder_name / "Gravity Falls (2012)"
    store.plex_gone.save(PlexGoneRow(gone, 5.0, "location_missing", 1, 1_798_974_000.0))
    AppDestructionJournal(test_config.app_db_path).record_strict(
        op="delete", path=str(gone), actor="web:owner", detail="web:owner: media tvdb/259972"
    )
    store.plex_gone.save(PlexGoneRow(Path("/d1/films/Just gone"), 6.0, None, 0, 7.0))
    store.close()

    response = client.get("/maintenance/owed")

    assert (response.status_code, response.json()) == (
        200,
        {
            "media": [
                {
                    "ref": {"provider": "tvdb", "providerId": "501"},
                    "kind": "show",
                    "title": "Orbit",
                    "year": 2020,
                    "things": [{"kind": "episode_titles", "cause": None, "nextTryAt": 1_798_974_000.0}],
                }
            ],
            "stillInPlex": [
                {
                    "name": "Gravity Falls (2012)",
                    "goneAt": 5.0,
                    "cause": "location_missing",
                    "nextTryAt": 1_798_974_000.0,
                    "medium": {"ref": {"provider": "tvdb", "providerId": "259972"}, "kind": "show"},
                }
            ],
        },
    )
    assert v1_client().get("/maintenance/owed").status_code == 403


def test_a_film_just_filed_says_its_trailer_is_to_come_and_not_that_none_exists(
    test_config: Config, v1_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until the first pass nobody was asked again: « none » was said for up to an hour."""
    test_config.trailers.enabled = True
    library_db = Path(test_config.indexer.db_path)
    library_db.parent.mkdir(parents=True, exist_ok=True)
    index, disk, filed = FixtureIndex(library_db), tmp_path / "disk1", int(time.time())
    index.mount(1, disk)
    index.movie_file(index.item("Solaris", tmdb="593", created=filed), "films/Solaris")
    (disk / "films" / "Solaris").mkdir(parents=True)
    answer = ProviderSheet(MediaDetails(provider="tmdb", provider_id="593", title="Solaris", year=1972), "movie", None)
    monkeypatch.setattr(MediaSheets, "provider_sheet", lambda *_args: answer)

    body = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/media/tmdb/593?kind=movie").json()

    said = {one["kind"]: (one["cause"], one["nextTryAt"]) for one in body.get("owed", [])}
    assert said.get("trailer") == (None, filed + 3600.0)
