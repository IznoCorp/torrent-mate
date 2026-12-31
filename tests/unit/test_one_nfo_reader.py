"""One sheet, one answer: every step that reads an NFO reads the same ids in it.

Before, each step had its own parser. A sheet followed by its provider's address (which Kodi allows) was read by the
library's writers and refused by verify, the staging and the dispatch; a declared encoding the parser does not know
raised out of two of them; an id « 0 » was no id for one check and an id for the next, and made the dispatch take one
show for two. Real files under ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.app.staging.nfo import read_nfo_metadata
from personalscraper.dispatch._identity import _first_provider_conflict, _tvshow_nfo_ids
from personalscraper.indexer.scanner._modes.backfill_ids_canonical import _parse_canonical_from_nfo
from personalscraper.nfo_utils import extract_nfo_metadata, is_nfo_complete
from personalscraper.scraper.existing_validator_drift import _episode_nfo_has_canonical_uniqueid
from personalscraper.verify.checks.base import CheckContext
from personalscraper.verify.checks.nfo import nfo_root_of
from personalscraper.verify.checks.provider_ids import EpisodeCanonicalUniqueidPresent

_IDS = '<uniqueid type="tvdb" default="true">{tvdb}</uniqueid><uniqueid type="tmdb">5</uniqueid>'
_SHOW = "<tvshow><title>Été</title>" + _IDS + "</tvshow>"  # french-ok: an accented title


def _answers(sheet: Path) -> dict[str, object]:
    """What each step reads as the TVDB id of a show's sheet.

    Args:
        sheet: The sheet.

    Returns:
        The id, by step.
    """
    root = nfo_root_of(sheet)
    return {
        "scrape": extract_nfo_metadata(sheet)["tvdb_id"],
        "staging": read_nfo_metadata(sheet).provider_ids.get("tvdb"),
        "dispatch": (_tvshow_nfo_ids(sheet.parent) or {}).get("tvdb_id"),
        "index": _parse_canonical_from_nfo(sheet)[2].get("tvdb"),
        "verify reads it": root is not None,
        "complete": is_nfo_complete(sheet),
    }


@pytest.mark.parametrize(
    ("content", "tvdb", "read"),
    [
        (_SHOW.format(tvdb="77").encode(), "77", True),
        ((_SHOW.format(tvdb="77") + "\nhttps://www.thetvdb.com/?id=77\n").encode(), "77", True),
        (
            ('<?xml version="1.0" encoding="shift_jis"?>' + _SHOW.replace("Été", "x")).format(tvdb="77").encode(),
            "77",
            True,
        ),
        (_SHOW.format(tvdb="77").encode("latin-1"), "77", True),
        (_SHOW.format(tvdb=" 77 ").replace('"tvdb"', '"TVDB"').encode(), "77", True),
        # A provider miss is no id: the TMDB one still completes the sheet.
        (_SHOW.format(tvdb="0").encode(), None, True),
        # A sheet cut by a crash is no sheet, for anyone.
        (_SHOW.format(tvdb="77")[:-12].encode(), None, False),
        (
            b'<?xml version="1.0" encoding="no-such-encoding"?><tvshow><uniqueid type="tvdb">77</uniqueid></tvshow>',
            None,
            False,
        ),
    ],
    ids=["plain", "address-after", "shift-jis", "latin-1", "upper-case", "zero", "cut", "unknown-encoding"],
)
def test_every_step_reads_the_same_id(tmp_path: Path, content: bytes, tvdb: str | None, read: bool) -> None:
    """The same id, or none, for the scrape, the staging, the dispatch, the index and verify; nothing raises."""
    sheet = tmp_path / "tvshow.nfo"
    sheet.write_bytes(content)

    assert _answers(sheet) == {
        **dict.fromkeys(("scrape", "staging", "dispatch", "index"), tvdb),
        "verify reads it": read,
        "complete": read,
    }


def test_a_provider_miss_makes_no_other_show(tmp_path: Path) -> None:
    """A staged show whose sheet says TVDB « 0 » is the show in place of the same TMDB id. Before: a conflict."""
    for name, tvdb in (("staged", "0"), ("in place", "123")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "tvshow.nfo").write_text(_SHOW.format(tvdb=tvdb))
    staged, in_place = _tvshow_nfo_ids(tmp_path / "staged"), _tvshow_nfo_ids(tmp_path / "in place")

    assert staged is not None and in_place is not None
    assert _first_provider_conflict(staged, in_place) is None


@pytest.mark.parametrize(("second", "named"), [("902", True), ("0", False)])
def test_a_sheet_of_two_episodes_is_judged_whole(tmp_path: Path, second: str, named: bool) -> None:
    """The form the application writes for a double episode passes, once both episodes name themselves.

    Before: refused as unreadable, so a corrected double could not be filed.
    """
    (tmp_path / "tvshow.nfo").write_text(_SHOW.format(tvdb="77"))
    season = tmp_path / "Saison 01"
    season.mkdir()
    sheet = season / "S01E01-E02 - Pilot.nfo"
    sheet.with_suffix(".mkv").write_bytes(b"x")
    sheet.write_text(
        "".join(f'<episodedetails><uniqueid type="tvdb">{one}</uniqueid></episodedetails>' for one in ("901", second))
    )
    context = MagicMock(spec=CheckContext, media_dir=tmp_path, patterns=MagicMock(tvshow_nfo="tvshow.nfo"))

    (result,) = EpisodeCanonicalUniqueidPresent().run(context)

    assert result.passed is named
    assert _episode_nfo_has_canonical_uniqueid(sheet, "tvdb") is named
