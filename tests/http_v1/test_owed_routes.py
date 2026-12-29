"""What the filed media still miss, over the wire."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from tests.unit.app.library.world import FixtureIndex


def test_the_list_names_the_medium_what_it_misses_and_the_next_try(
    test_config: Config, v1_client: Callable[..., TestClient]
) -> None:
    """A show filed under another language's titles, never tried; the reading asks the right to see the system."""
    library_db = Path(test_config.indexer.db_path)
    library_db.parent.mkdir(parents=True, exist_ok=True)
    index = FixtureIndex(library_db)
    index.episodes(index.item("Orbit", kind="show", year=2020, tvdb="501"), 1, [1], folder="series/Orbit/Saison 01")
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))
    assert client.get("/maintenance/owed").json() == {"media": []}
    store = AppStore(test_config.app_db_path)
    store.owed.save(OwedRow(medium="tvshow:tvdb:501", kind="episode_titles", since=1.0, next_try=1_798_974_000.0))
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
            ]
        },
    )
    assert v1_client().get("/maintenance/owed").status_code == 403
