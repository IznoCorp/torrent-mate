"""The original language the follows hold, for the tracks that say « VO » alone."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from personalscraper.acquire.follow_posters import original_language_for, read_original_languages


def test_a_medium_s_original_language_is_read_by_any_of_its_ids(tmp_path: Path) -> None:
    """By kind and id, a removed follow included; a store that is not there says nothing."""
    store = tmp_path / "acquire.db"
    with sqlite3.connect(store) as conn:
        conn.execute(
            "CREATE TABLE followed_series (id INTEGER, media_ref_json TEXT, kind TEXT, original_language TEXT)"
        )
        conn.executemany(
            "INSERT INTO followed_series VALUES (?, ?, ?, ?)",
            [
                (1, json.dumps({"tvdb_id": 12, "tmdb_id": 34}), "show", "ja"),
                (2, json.dumps({"tmdb_id": 34}), "movie", None),
            ],
        )

    languages = read_original_languages(store)

    assert original_language_for(languages, "show", {"tmdb": 34}) == "ja"
    assert original_language_for(languages, "movie", {"tmdb": 34}) is None
    assert read_original_languages(tmp_path / "absent.db") == {}
