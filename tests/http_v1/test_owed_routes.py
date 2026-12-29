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
    """A film without its trailer, never tried; the reading asks the right to see the system."""
    library_db = Path(test_config.indexer.db_path)
    library_db.parent.mkdir(parents=True, exist_ok=True)
    FixtureIndex(library_db).item("Solaris", year=1972, tmdb="593")
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))
    assert client.get("/maintenance/owed").json() == {"media": []}
    store = AppStore(test_config.app_db_path)
    store.owed.save(OwedRow(medium="movie:tmdb:593", kind="trailer", since=1.0, next_try=1_798_974_000.0))
    store.close()

    response = client.get("/maintenance/owed")

    assert (response.status_code, response.json()) == (
        200,
        {
            "media": [
                {
                    "ref": {"provider": "tmdb", "providerId": "593"},
                    "kind": "movie",
                    "title": "Solaris",
                    "year": 1972,
                    "things": [{"kind": "trailer", "cause": None, "nextTryAt": 1_798_974_000.0}],
                }
            ]
        },
    )
    assert v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/maintenance/owed").status_code == 403
