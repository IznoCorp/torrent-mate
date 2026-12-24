"""The one language parser of a release, and the tracker's own language label (row 857).

The acquisition took releases with no French audio: two parsers read the language
off a release name, with two token lists, and the hard filter's never ran. There is
now ONE parser (:mod:`personalscraper.api.tracker._language`), read by the ranking
(``TrackerResult.language``) and by the hard filter alike, and it reads the marks
AFTER the medium's title, so a title word « French » is no mark.

A tracker's own language label is POSITIVE evidence only, for the values the
captured samples prove (``docs/reference/_samples/{v3x,digitalcore}/search-*.json``);
every other value states nothing, and an unseen one is logged once.

Every title, group and label value below is invented, save the three sampled label
values the table is built on.
"""

from __future__ import annotations

import pytest

from personalscraper.api.tracker import _language
from personalscraper.api.tracker._language import AudioTier, label_tier, parse_language, tier_of
from personalscraper.api.tracker._quality import parse_title_quality
from tests.conftest import LoggedEvents

#: Each French audio mark the operator and the auditor named, in a name of its own.
_FRENCH_MARKS = ("MULTI", "VFF", "VFQ", "TRUEFRENCH", "FRENCH", "VOF", "VF2", "VFI", "VF")


class TestFrenchMarks:
    """Every French audio mark reads as French audio; a bare FR does not."""

    @pytest.mark.parametrize("mark", _FRENCH_MARKS)
    def test_each_mark_is_french_audio(self, mark: str) -> None:
        """MULTI, VFF, VFQ, TRUEFRENCH, FRENCH, VOF, VF2, VFI and a bare VF are French audio."""
        name = f"Quiet.Harbour.2021.{mark}.1080p.WEB.x264-NOGRP"
        assert parse_language(name) == mark
        assert tier_of(parse_language(name)) is AudioTier.FRENCH

    def test_mixed_case_multi_is_french(self) -> None:
        """The scene's ``MULTi`` spelling is MULTI."""
        assert tier_of(parse_language("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP")) is AudioTier.FRENCH

    def test_bare_fr_is_no_mark(self) -> None:
        """A bare « FR » is not a French audio mark (auditor ruling 2)."""
        assert parse_language("Quiet.Harbour.2021.FR.1080p.WEB-NOGRP") is None

    @pytest.mark.parametrize("mark", ["VOSTFR", "SUBFRENCH"])
    def test_subtitle_marks_are_subtitles_only(self, mark: str) -> None:
        """VOSTFR and SUBFRENCH are French subtitles, not French audio."""
        assert tier_of(parse_language(f"Quiet.Harbour.2021.{mark}.1080p.WEB-NOGRP")) is AudioTier.SUBTITLES

    @pytest.mark.parametrize("mark", ["VO", "VOST"])
    def test_vo_and_bare_vost_are_original_version(self, mark: str) -> None:
        """VO, and a bare VOST (subtitles in no stated language), are the original version."""
        assert tier_of(parse_language(f"Quiet.Harbour.2021.{mark}.1080p.WEB-NOGRP")) is AudioTier.ORIGINAL

    def test_dual_is_no_mark(self) -> None:
        """DUAL names no French track."""
        assert parse_language("Quiet.Harbour.2021.DUAL.1080p.WEB-NOGRP") is None

    def test_a_french_mark_beats_subtitles(self) -> None:
        """A name carrying a French audio mark and VOSTFR has French audio."""
        assert tier_of(parse_language("Quiet.Harbour.2021.MULTi.VOSTFR.1080p.WEB-NOGRP")) is AudioTier.FRENCH

    def test_vf_inside_a_word_is_no_mark(self) -> None:
        """The marks are whole tokens: ``VFX`` or ``MULTILINGUAL`` mark nothing."""
        assert parse_language("Quiet.Harbour.2021.VFX.MULTILINGUAL.1080p.WEB-NOGRP") is None

    def test_no_mark_is_none(self) -> None:
        """An untagged name has no language mark."""
        assert parse_language("Quiet.Harbour.2021.1080p.BluRay.REMUX-NOGRP") is None
        assert tier_of(None) is None


class TestMarksAfterTheTitle:
    """The marks are read after the medium's title: a title word is no mark."""

    def test_title_word_french_is_no_mark(self) -> None:
        """« The French Orchard » with nothing after its title carries no mark."""
        assert parse_language("The.French.Orchard.2019.1080p.WEB.x264-NOGRP") is None

    def test_title_word_french_then_a_real_mark(self) -> None:
        """The real mark after the title is read, the title word is not."""
        assert parse_language("The.French.Orchard.2019.VOSTFR.1080p.WEB-NOGRP") == "VOSTFR"

    def test_title_word_multi_is_no_mark(self) -> None:
        """A title word « Multi » before the year is no mark either."""
        assert parse_language("Multi.Verse.Diner.2022.1080p.WEB-NOGRP") is None

    def test_mark_just_before_the_resolution_of_an_undated_name(self) -> None:
        """A name with no year nor season puts its mark just before the resolution, and it counts."""
        assert parse_language("Quiet.Harbour.FRENCH.720p.WEB.x264-NOGRP") == "FRENCH"

    @pytest.mark.parametrize(
        ("name", "token"),
        [
            ("Invented.Title.FRENCH.DVDRip.XviD-GRP", "FRENCH"),
            ("The.French.Orchard.FRENCH.DVDRip.XviD-GRP", "FRENCH"),
            ("The.French.Orchard.DVDRip.XviD-GRP", None),
            ("The.French.Orchard.2019.1080p.WEB.x264-GRP", None),
            ("Invented.Title.FRENCH.720p.WEB.x264-GRP", "FRENCH"),
        ],
    )
    def test_names_with_no_year_season_nor_resolution(self, name: str, token: str | None) -> None:
        """A source or codec token anchors the title's end when no year, season nor resolution does."""
        assert parse_language(name) == token

    def test_mark_of_an_episode(self) -> None:
        """An episode's mark after its ``SxxEyy`` is read."""
        assert parse_language("Lantern.Keepers.S02E04.VFF.1080p.WEB-NOGRP") == "VFF"

    @pytest.mark.parametrize(
        "name",
        [
            "Invented.Kiss.French.2019.1080p.BluRay.x264-NOGRP",
            "Invented.Harbour.VO.2020.1080p.WEB-NOGRP",
            "Invented.Harbour.Multi.2020.1080p.WEB-NOGRP",
            "Invented.Lantern.French.S01E02.1080p.WEB-NOGRP",
        ],
    )
    def test_a_title_ending_in_a_mark_word_before_its_year_or_season_is_no_mark(self, name: str) -> None:
        """Before a year or a season the run of mark words is the title's end, never a language mark."""
        assert parse_language(name) is None

    def test_a_title_ending_in_a_mark_word_keeps_the_real_mark_after_its_year(self) -> None:
        """The mark after the year is read; the title's last word « French » is not."""
        assert parse_language("Invented.Kiss.French.2019.VOSTFR.1080p.WEB-NOGRP") == "VOSTFR"


class TestMultiSubtitles:
    """MULTI followed by a subtitles word is several subtitle tracks, not the MULTI audio mark (auditor, 2026-12-24)."""

    @pytest.mark.parametrize(
        "name",
        [
            "Quiet.Harbour.2021.Multi-Subs.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.MULTI.SUBS.1080p.WEB-NOGRP",
            "Quiet Harbour 2021 Multi Sub 1080p WEB-NOGRP",
            "Quiet.Harbour.2021.MultiSubs.1080p.WEB-NOGRP",
        ],
    )
    def test_multi_then_a_subtitles_word_is_no_mark(self, name: str) -> None:
        """« Multi-Subs », « MULTI.SUBS », « Multi Sub » and « MultiSubs » name no French audio."""
        assert parse_language(name) is None

    @pytest.mark.parametrize(
        "name",
        ["Quiet.Harbour.2021.Multi-Subs.1080p.WEB-NOGRP", "Quiet.Harbour.2021.MULTI.SUBS.1080p.WEB-NOGRP"],
    )
    def test_the_ranking_reads_no_multi_either(self, name: str) -> None:
        """The ranking's token comes from the same parse: no MULTI points for several subtitles."""
        assert parse_title_quality(name)["language"] is None

    def test_multi_then_a_french_variant_is_still_multi(self) -> None:
        """« MULTI.VFF » is several audio tracks, French among them."""
        assert parse_language("Quiet.Harbour.2021.MULTI.VFF.1080p.WEB-NOGRP") == "MULTI"

    def test_a_bare_multi_is_still_multi(self) -> None:
        """A bare « MULTi » keeps its reading."""
        assert parse_language("Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP") == "MULTI"

    def test_vosta_is_the_original_version(self) -> None:
        """VOSTA (the original version, English subtitles) says the audio is not French."""
        assert tier_of(parse_language("Quiet.Harbour.2021.VOSTA.1080p.WEB-NOGRP")) is AudioTier.ORIGINAL


class TestRankingAndFilterReadTheSameParse:
    """The ranking's ``TrackerResult.language`` and the filter's tier come from one parse."""

    @pytest.mark.parametrize(
        "name",
        [
            *(f"Quiet.Harbour.2021.{mark}.1080p.WEB-NOGRP" for mark in _FRENCH_MARKS),
            "Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.SUBFRENCH.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.VOST.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.DUAL.1080p.WEB-NOGRP",
            "The.French.Orchard.DVDRip.XviD-NOGRP",
            "Quiet.Harbour.2021.VO.1080p.WEB-NOGRP",
            "Quiet.Harbour.2021.FR.1080p.WEB-NOGRP",
            "The.French.Orchard.2019.1080p.WEB-NOGRP",
            "Quiet.Harbour.FRENCH.720p.WEB-NOGRP",
        ],
    )
    def test_ranking_token_is_the_parser_token(self, name: str) -> None:
        """``parse_title_quality``'s ``language`` is :func:`parse_language`'s answer, token for token."""
        assert parse_title_quality(name)["language"] == parse_language(name)

    def test_one_token_list(self) -> None:
        """Every token the parser can answer has a tier: no token the filter would not know."""
        for token in _language.LANGUAGE_PRIORITY:
            assert tier_of(token) is not None, token


class TestTrackerLabel:
    """A tracker's own language label: positive evidence for the sampled values, nothing else."""

    def test_v3x_multi_french_included_label_is_french(self) -> None:
        """v3x ``Multi (FR inclus)`` (``_samples/v3x/search-movie.json``) states French audio."""
        assert label_tier("v3x", "Multi (FR inclus)") is AudioTier.FRENCH

    def test_digitalcore_french_is_french(self) -> None:
        """The digitalcore label ``french`` (``_samples/digitalcore/search-tv.json``) states French audio."""
        assert label_tier("digitalcore", "french") is AudioTier.FRENCH

    def test_v3x_vostfr_is_subtitles(self) -> None:
        """v3x ``VOSTFR`` (``_samples/v3x/search-movie.json``) states French subtitles."""
        assert label_tier("v3x", "VOSTFR") is AudioTier.SUBTITLES

    @pytest.mark.parametrize(
        ("provider", "label"),
        [("digitalcore", "english"), ("digitalcore", "polish"), ("digitalcore", None), ("v3x", None)],
    )
    def test_other_sampled_values_state_nothing(self, provider: str, label: str | None) -> None:
        """``english``, ``polish`` and an absent label state nothing: the name decides."""
        assert label_tier(provider, label) is None

    def test_a_value_proven_on_one_tracker_is_nothing_on_another(self) -> None:
        """The table is keyed by tracker: ``french`` proves nothing for v3x."""
        assert label_tier("v3x", "french") is None

    def test_no_substring_match(self) -> None:
        """No fuzzy match: a label holding « fr » somewhere is not French."""
        assert label_tier("digitalcore", "french canadian dub") is None
        assert label_tier("v3x", "Multi (FR inclus) ") is None

    def test_unseen_label_is_logged_once(self, logged_events: LoggedEvents) -> None:
        """An unseen value states nothing and is logged once per value."""
        _language._UNSEEN_LABELS_LOGGED.clear()
        with logged_events() as events:
            assert label_tier("digitalcore", "invented dialect") is None
            assert label_tier("digitalcore", "invented dialect") is None
            assert label_tier("digitalcore", "another invented dialect") is None
        unseen = [e for e in events if e["event"] == "tracker.language_label_unseen"]
        assert [(e["provider"], e["label"]) for e in unseen] == [
            ("digitalcore", "invented dialect"),
            ("digitalcore", "another invented dialect"),
        ]


class TestClientsCarryTheLabel:
    """Each client keeps its row's label on ``TrackerResult.tracker_language``."""

    def test_v3x_row_label_is_kept(self) -> None:
        """The v3x row's ``language`` reaches the result unchanged."""
        from personalscraper.api.tracker.v3x import _parse_result

        result = _parse_result(
            {
                "title": "Quiet.Harbour.2021.1080p.WEB-NOGRP",
                "details": "https://v3x.invalid/torrents/0000-invented",
                "size": 1_000_000,
                "seeders": 3,
                "leechers": 0,
                "language": "Multi (FR inclus)",
            }
        )
        assert result.tracker_language == "Multi (FR inclus)"

    def test_digitalcore_row_label_is_kept(self) -> None:
        """The digitalcore row's ``language`` reaches the result unchanged."""
        from personalscraper.api.tracker.digitalcore import _parse_result

        result = _parse_result(
            {
                "id": 7,
                "name": "Quiet.Harbour.2021.1080p.WEB-NOGRP",
                "size": 1_000_000,
                "seeders": 3,
                "leechers": 0,
                "language": "french",
            }
        )
        assert result.tracker_language == "french"
