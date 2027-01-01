"""The subtitle files beside a video, read by their names."""

from __future__ import annotations

import pytest

from personalscraper.core.sidecar_subtitles import Subtitle, subtitles_of, unplaced

_FIRST = "Saison 01/Show - S01E01 - A.mkv"
_SECOND = "Saison 01/Show - S01E02 - B.mkv"


@pytest.mark.parametrize("folder", ["Subs", "subs", "Subtitles"])
def test_a_subtitle_of_the_subtitles_folder_bearing_an_episode_s_name_is_that_episode_s(folder: str) -> None:
    """``Saison 01/Subs/<episode name>.fr.srt`` counts for its episode, and for no other."""
    found = subtitles_of([_FIRST, _SECOND], [f"Saison 01/{folder}/Show - S01E01 - A.fr.srt"], "show")

    assert found == {_FIRST: [Subtitle("fr", False, certain=True)], _SECOND: []}
    # Said once: the media page listed it a second time, as no known episode's.
    assert unplaced([_FIRST, _SECOND], [f"Saison 01/{folder}/Show - S01E01 - A.fr.srt"]) == []


@pytest.mark.parametrize(
    "subtitle",
    [
        "Saison 01/Subs/French.srt",
        "Saison 02/Subs/Show - S01E01 - A.fr.srt",
        "Saison 01/Autres/Show - S01E01 - A.fr.srt",
    ],
)
def test_a_subtitle_that_does_not_bear_the_name_there_stays_no_episode_s(subtitle: str) -> None:
    """Another name, another season's folder or another folder: it may be any episode's, for certain of none."""
    found = subtitles_of([_FIRST], [subtitle], "show")

    assert [one.certain for one in found[_FIRST]] == [False]
    assert len(unplaced([_FIRST], [subtitle])) == 1
