"""A medium's original language, read from TMDB and TVDB and folded to two letters (row 857).

An untagged release is taken only when the medium's original language is French, so the
follow stores the language its provider answers. TMDB answers ISO 639-1 (``fr``), TVDB
ISO 639-2 (``fra``); both fold to ``fr``. A field absent, or naming no language (``und``),
reads ``None``: unknown, which is never French. The live-captured golden samples carry
the field; the provider answers built here hold an invented title.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from personalscraper.api.metadata import _tmdb_parsers, _tvdb_parsers
from personalscraper.api.metadata._base import original_language_of

SAMPLES = Path(__file__).parents[4] / "docs" / "reference" / "_samples"


class TestTheFold:
    """Both providers' codes fold onto one two-letter code."""

    @pytest.mark.parametrize(("value", "code"), [("fr", "fr"), ("fra", "fr"), ("fre", "fr"), ("eng", "en")])
    def test_a_language_folds_to_two_letters(self, value: str, code: str) -> None:
        """TMDB's ``fr``, TVDB's ``fra`` (and the bibliographic ``fre``) are all French."""
        assert original_language_of(value) == code

    @pytest.mark.parametrize("value", [None, "und", "", 7])
    def test_no_language_is_none(self, value: object) -> None:
        """Absent, undetermined, empty or not a string: unknown."""
        assert original_language_of(value) is None


class TestTmdb:
    """TMDB's ``original_language`` reaches ``MediaDetails``."""

    def test_the_golden_film_carries_its_language(self) -> None:
        """The captured minimal film answers ``en``."""
        raw = json.loads((SAMPLES / "tmdb" / "movie_details_minimal.json").read_text(encoding="utf-8"))
        assert _tmdb_parsers.parse_media_details(raw, "tmdb").original_language == "en"

    def test_a_french_film_reads_fr(self) -> None:
        """A French original reads ``fr``."""
        raw = {"id": 990857, "title": "Le Verger Bleu", "original_language": "fr"}
        assert _tmdb_parsers.parse_media_details(raw, "tmdb").original_language == "fr"

    def test_a_film_nobody_speaks_in_keeps_the_language_it_is_filed_under(self) -> None:
        """« Flow » is filed as Latvian: TMDB is asked for its trailers in ``lv``, never in its « No Language » code."""
        raw = {"id": 823219, "title": "Flow", "original_language": "lv", "spoken_languages": [{"iso_639_1": "xx"}]}
        assert _tmdb_parsers.parse_media_details(raw, "tmdb").original_language == "lv"

    def test_an_answer_with_no_language_reads_none(self) -> None:
        """No field: unknown."""
        raw = {"id": 990857, "title": "Le Verger Bleu"}
        assert _tmdb_parsers.parse_media_details(raw, "tmdb").original_language is None


class TestTvdb:
    """TVDB's ``originalLanguage`` reaches ``MediaDetails``, folded."""

    def test_the_golden_series_carries_its_language(self) -> None:
        """The captured series answers ``eng``, folded to ``en``."""
        raw = json.loads((SAMPLES / "tvdb" / "series_extended.json").read_text(encoding="utf-8"))
        data = _tvdb_parsers.unwrap(raw)
        assert isinstance(data, dict)
        assert _tvdb_parsers.parse_media_details(data, "tvdb").original_language == "en"

    def test_a_french_series_reads_fr(self) -> None:
        """TVDB's ``fra`` reads ``fr``."""
        raw = {"id": 990857, "name": "Le Verger Bleu", "originalLanguage": "fra"}
        assert _tvdb_parsers.parse_media_details(raw, "tvdb").original_language == "fr"

    def test_an_answer_with_no_language_reads_none(self) -> None:
        """No field: unknown."""
        raw = {"id": 990857, "name": "Le Verger Bleu"}
        assert _tvdb_parsers.parse_media_details(raw, "tvdb").original_language is None
