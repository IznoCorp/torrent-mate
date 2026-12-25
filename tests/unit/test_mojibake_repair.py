"""The repair of a provider's double-encoded texts (UTF-8 read as cp1252 / Latin-1, encoded again).

``repair_mojibake`` re-reads a string only when the WHOLE of it round-trips; ``repair_mojibake_segments``
repairs a mixed text segment by segment; ``repair_mojibake_tree`` walks a decoded JSON payload, touching
only the texts that hold the marks, and counts what it did. Each test names the logic line it holds and
the mutant that makes it fall (``# mutant:``).

The faulty strings are made from their clean form by the fault itself (``_twice``), and the accented
characters are written as escapes, so that the expectations read as the data they are.
"""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.text_utils import (
    MojibakeTally,
    has_mojibake_marks,
    holds_double_encoding,
    repair_mojibake,
    repair_mojibake_segments,
    repair_mojibake_tree,
)

# The nine clean forms of the dry run's corrupted names, and the clean French that must stay as it is.
_CLEAN_NAMES = [
    "Le coeur au bord des l\u00e8vres",
    "Tir \u00e0 vue",
    "T\u00e9moins \u00e0 abattre",
    "N\u00e9gociation",
    "Tra\u00eetres",
    "La f\u00eate des m\u00e8res",
    "Remplacement au pied lev\u00e9",
    "La d\u00e9position",
    "Tir crois\u00e9",
]
_CLEAN_FRENCH = ["\u00c0 vue", "\u00c7a", "Une journ\u00e9e particuli\u00e8re", "Souriez vous \u00eates film\u00e9"]
# CLEAN French that holds the pre-filter's marks (an accented lower-case letter directly followed by a no-break
# space, an ellipsis, a guillemet, a dash or a typographic quote), clean upper-case words, and clean titles in
# capitals whose whole-string round trip would land in another script.
_CLEAN_LOOKALIKES = [
    "Qui l\u2019a tu\u00e9\u00a0?",
    "Condamn\u00e9\u2026",
    "\u00ab\u00a0Libert\u00e9\u00a0\u00bb",
    "Moiti\u00e9\u2013moiti\u00e9",
    "Le pass\u00e9\u00a0: premi\u00e8re partie",
    "D\u00e9j\u00e0\u2026 et apr\u00e8s",
    "N\u00c3O",
    "MA\u00c7\u00c3",
    "\u00c9t\u00e9 indien",
    "CAF\u00c9\u2026",
    "LE MARI\u00c9\u00a0!",
]


def _twice(text: str, codec: str = "cp1252") -> str:
    """The fault itself: the UTF-8 bytes of *text* read as *codec* (so, encoded to UTF-8 a second time)."""
    return text.encode("utf-8").decode(codec)


class TestCleanFrenchIsNeverJudgedNorChanged:
    """The pre-filter is not a judge: ``holds_double_encoding`` answers exactly, every path leaves clean text alone."""

    @pytest.mark.parametrize("text", _CLEAN_LOOKALIKES)
    def test_the_predicate_says_no(self, text: str) -> None:
        """# mutant: the judge replaced by the pre-filter ``has_mojibake_marks`` (``Condamn..`` is judged corrupted)."""
        assert not holds_double_encoding(text)

    @pytest.mark.parametrize("text", _CLEAN_LOOKALIKES)
    def test_no_repair_touches_it(self, text: str) -> None:
        """The whole trip and the segment rule return it as served. # mutant: the produced characters not checked."""
        assert repair_mojibake(text) == text
        assert repair_mojibake_segments(text) == text

    @pytest.mark.parametrize("key", ["name", "overview"])
    @pytest.mark.parametrize("text", _CLEAN_LOOKALIKES)
    def test_the_tree_changes_and_counts_nothing(self, text: str, key: str) -> None:
        """Under a name key and under an overview key: unchanged, tally 0/0/0.

        # mutant: ``left`` counted from the pre-filter (a clean text counted as left marked).
        """
        repaired, tally = repair_mojibake_tree({key: text})
        assert repaired == {key: text}
        assert tally == MojibakeTally()

    @pytest.mark.parametrize("clean", ["CAF\u00c9\u2026", "LE MARI\u00c9\u00a0!"])
    def test_a_title_in_capitals_is_not_damaged_by_the_whole_trip(self, clean: str) -> None:
        """The trip decodes strict UTF-8: capitals before a continuation land in another script and stay.

        # mutant: the trip's result accepted without checking its characters (a letter of another script comes out).
        """
        assert repair_mojibake(clean) == clean

    def test_the_predicate_says_yes_for_the_real_fault(self) -> None:
        """A double-encoded character is judged, alone and inside a clean text. # mutant: the predicate always False."""
        assert holds_double_encoding("l\u00c3\u00a8vres")
        assert holds_double_encoding("Caf\u00e9 l\u00c3\u00a8vres")
        assert holds_double_encoding(_twice("l\u2019") + "\u00e9quipe")

    def test_a_mixed_name_is_left_as_served_and_judged_corrupted(self) -> None:
        """A clean accent beside a double-encoded one, as a NAME: no repair (the whole trip fails), counted left.

        # mutant: the left count skipped for a name that cannot be repaired.
        """
        text = "Caf\u00e9 " + _twice("l\u00e8vres")
        repaired, tally = repair_mojibake_tree({"name": text})
        assert repaired == {"name": text}
        assert tally == MojibakeTally(left=1)
        assert holds_double_encoding(text)

    def test_a_repaired_overview_that_ends_clean_is_counted_by_segment_not_left(self) -> None:
        """Clean French holding the pre-filter's marks beside a double-encoded accent: repaired, not left.

        # mutant: the left count after the segment pass judged by the pre-filter.
        """
        clean = "Condamn\u00e9\u2026 " + _twice("\u00e9")
        repaired, tally = repair_mojibake_tree({"overview": clean})
        assert repaired == {"overview": "Condamn\u00e9\u2026 \u00e9"}
        assert tally == MojibakeTally(segment=1)

    def test_the_same_text_as_an_overview_is_repaired_by_segment(self) -> None:
        """# mutant: the segment path not taken for an overview."""
        repaired, tally = repair_mojibake_tree({"overview": "Caf\u00e9 " + _twice("l\u00e8vres")})
        assert repaired == {"overview": "Caf\u00e9 l\u00e8vres"}
        assert tally == MojibakeTally(segment=1)


class TestWholeStringRepair:
    """``repair_mojibake``: the whole string round-trips, or it is returned untouched."""

    @pytest.mark.parametrize("clean", _CLEAN_NAMES)
    def test_the_ten_corrupted_names_come_out_clean(self, clean: str) -> None:
        """Each name of the dry run is repaired.

        # mutant: ``has_mojibake_marks`` always False, or the decode dropped.
        """
        assert repair_mojibake(_twice(clean)) == clean

    def test_a_name_read_as_latin_1_is_repaired_as_well(self) -> None:
        """The latin-1 reading (the NBSP of ``a grave`` is U+00A0 in both) gives the same text."""
        assert repair_mojibake(_twice("Tir \u00e0 vue", "latin-1")) == "Tir \u00e0 vue"

    @pytest.mark.parametrize("byte", [0x81, 0x8D, 0x8F, 0x90, 0x9D])
    def test_the_five_bytes_cp1252_leaves_undefined_are_read_through_latin_1(self, byte: int) -> None:
        """A C1 control (what a lenient reader keeps for 0x81, 0x8D, 0x8F, 0x90, 0x9D) is no cp1252 character.

        # mutant: the latin-1 fallback of ``_MISREADINGS`` removed (cp1252 cannot encode these five).
        """
        clean = bytes([0xC3, byte]).decode("utf-8")
        assert repair_mojibake(_twice(clean, "latin-1")) == clean

    @pytest.mark.parametrize("clean", _CLEAN_FRENCH + ["Plain ascii", ""])
    def test_clean_text_is_unchanged(self, clean: str) -> None:
        """Clean French, ASCII and the empty string come back as they are."""
        assert repair_mojibake(clean) == clean

    @pytest.mark.parametrize("word", ["N\u00c3O", "MA\u00c7\u00c3", "S\u00c3O PAULO", "\u00c2", "caf\u00e2"])
    def test_a_legitimate_upper_case_a_tilde_is_unchanged(self, word: str) -> None:
        """A lone lead character (a Portuguese word, a stray capital) is no mark and no round trip."""
        assert repair_mojibake(word) == word
        assert not has_mojibake_marks(word)

    def test_a_sentence_repaired_in_one_place_and_clean_in_another_is_left_untouched(self) -> None:
        """One faulty sentence and one clean accented one: the whole string does not round-trip, nothing changes.

        # mutant: ``errors="ignore"`` or ``"replace"`` on the decode (a partial repair, or a lost character).
        """
        mixed = _twice("Tir \u00e0 vue") + ". Une journ\u00e9e particuli\u00e8re"
        assert has_mojibake_marks(mixed)
        assert repair_mojibake(mixed) == mixed

    def test_a_legitimate_a_tilde_that_does_not_round_trip_is_unchanged(self) -> None:
        """Marks present (a lead then a continuation) but a character no codec holds: untouched."""
        text = "\u00c3\u00a8 and \u0152\u2603"
        assert repair_mojibake(text) == text

    def test_a_double_encoded_apostrophe_is_repaired(self) -> None:
        """The three-byte kind (the typographic apostrophe, a quotation mark) is repaired.

        # mutant: the cp1252 characters dropped from ``_CONTINUATION`` (no mark found, so no repair).
        """
        clean = "L\u2019\u00e9quipe \u201cen vol \u2013 fin"
        assert repair_mojibake(_twice(clean)) == clean

    def test_it_is_idempotent(self) -> None:
        """Twice is once. # mutant: a repair that loops, or keeps the marked text."""
        for clean in _CLEAN_NAMES:
            once = repair_mojibake(_twice(clean))
            assert repair_mojibake(once) == once

    def test_the_marks_are_a_lead_followed_by_a_continuation(self) -> None:
        """What counts as a mark. # mutant: any single U+00C3 counted, or the continuation set shrunk."""
        assert has_mojibake_marks("l\u00c3\u00a8vres")
        assert has_mojibake_marks("a\u00e2\u20ac\u2122b")
        assert not has_mojibake_marks("N\u00c3O")
        assert not has_mojibake_marks("\u00c3 ")


class TestSegmentRepair:
    """``repair_mojibake_segments``: a mixed text, each segment on its own."""

    def test_a_mixed_text_comes_out_all_clean(self) -> None:
        """Clean accents and double-encoded ones in one sentence. # mutant: the segment path removed."""
        mixed = "D\u00e9sesp\u00e9rant d'" + _twice("\u00eatre") + " " + _twice("d\u00e9livr\u00e9") + " du bureau"
        assert repair_mojibake_segments(mixed) == "D\u00e9sesp\u00e9rant d'\u00eatre d\u00e9livr\u00e9 du bureau"

    def test_what_is_not_a_segment_is_kept_character_for_character(self) -> None:
        """Clean French, upper-case words and stray leads before a letter or a space are untouched."""
        for text in [
            *_CLEAN_FRENCH,
            "N\u00c3O",
            "MA\u00c7\u00c3",
            "\u00c2 ",
            "\u00c2a",
            "\u00e2 ",
            "\u00e2a",
            "x \u00c3",
        ]:
            assert repair_mojibake_segments(text) == text

    def test_a_stray_lead_is_kept_beside_a_real_segment(self) -> None:
        """A lead whose next character is no continuation stays, in a text that DOES hold marks.

        The texts of the test above hold no mark, so the function returns them before it looks; here the
        segment path really runs over the stray lead.

        # mutant: a missing continuation read as byte 0x80 (``N\u00c3O`` becomes a capital A grave).
        """
        text = "N\u00c3O " + _twice("\u00e9") + " \u00e2 " + _twice("\u00e8")
        assert repair_mojibake_segments(text) == "N\u00c3O \u00e9 \u00e2 \u00e8"

    def test_the_double_encoded_apostrophe_and_quotation_marks_are_repaired(self) -> None:
        """Three-byte segments (E2 80 xx, the euro sign, the trade mark). # mutant: the lead range or length wrong."""
        clean = "l\u2019\u00e9quipe \u201cen \u2013 \u20ac \u2122 \u2026"
        text = _twice("l\u2019") + "\u00e9quipe " + _twice("\u201cen \u2013 \u20ac \u2122 \u2026")
        assert repair_mojibake_segments(text) == clean

    @pytest.mark.parametrize("byte", [0x81, 0x8D, 0x8F, 0x90, 0x9D])
    def test_a_continuation_that_is_one_of_the_five_undefined_cp1252_bytes_is_read_as_that_byte(
        self, byte: int
    ) -> None:
        """The C1 control U+0081 etc. stands for its byte (Latin-1 reading).

        # mutant: the ``0x80 <= code <= 0xBF`` branch of ``_continuation_byte`` removed.
        """
        clean = bytes([0xC3, byte]).decode("utf-8")
        assert repair_mojibake_segments("a " + _twice(clean, "latin-1") + " \u00e9") == "a " + clean + " \u00e9"

    def test_a_run_that_is_valid_utf_8_for_another_script_stays_as_served(self) -> None:
        """A sharp s before a closing guillemet is valid UTF-8 for an N'Ko letter: no French text holds it.

        # mutant: ``_SEGMENT_TARGETS`` removed (any valid run replaced).
        """
        for text in ["Fu\u00df\u00bb", "\u00ce\u00bb x"]:
            assert has_mojibake_marks(text)
            assert repair_mojibake_segments(text) == text

    def test_a_control_character_is_no_target(self) -> None:
        """A lead followed by a C1 control that decodes to a control stays. # mutant: lower bound U+0080."""
        text = "\u00c2\u0085 x"
        assert repair_mojibake_segments(text) == text

    def test_an_overlong_or_truncated_run_is_kept(self) -> None:
        """Overlong (E0 80 80), a text ending after its lead, a missing continuation: untouched."""
        for text in ["\u00e0\u0080\u0080", "x \u00e2\u20ac", "\u00c3", "\u00e2\u20ac a"]:
            assert repair_mojibake_segments(text) == text

    def test_a_run_consumes_exactly_its_continuations(self) -> None:
        """Only the lead and the continuations it announces are replaced; the characters after stay.

        # mutant: the index advances by one instead of the segment's length (the continuation is kept twice).
        """
        assert repair_mojibake_segments(_twice("\u00e9") + "\u00a8x") == "\u00e9\u00a8x"

    def test_it_is_idempotent(self) -> None:
        """Twice is once. # mutant: a repair that decodes its own output again."""
        text = "D\u00e9sesp\u00e9rant " + _twice("\u00eatre") + " \u00e9"
        once = repair_mojibake_segments(text)
        assert repair_mojibake_segments(once) == once


_MIXED = "D\u00e9sesp\u00e9rant d'" + _twice("\u00eatre") + " " + _twice("d\u00e9livr\u00e9")
_MIXED_CLEAN = "D\u00e9sesp\u00e9rant d'\u00eatre d\u00e9livr\u00e9"


class TestPayloadRepair:
    """``repair_mojibake_tree``: values only, by the rule of their key, counted."""

    def test_only_text_values_with_the_marks_are_touched(self) -> None:
        """An URL, an id, a slug, an image path, an empty string, ``None``, numbers and booleans come back identical.

        # mutant: a conversion of the other types (``str(value)``), or a repair of the keys.
        """
        payload: dict[str, Any] = {
            "url": "https://example.test/series/123?x=\u00c3",
            "id": 123,
            "tvdb_id": "123",
            "slug": "some-show",
            "image": "/banners/posters/123-1.jpg",
            "empty": "",
            "nothing": None,
            "ratio": 0.5,
            "flag": True,
            "other": False,
            "nested": {"list": [1, "a", None, [True]]},
        }
        repaired, tally = repair_mojibake_tree(payload)
        assert repaired == payload
        assert tally == MojibakeTally()
        assert repaired["flag"] is True and repaired["other"] is False

    def test_a_nested_list_of_translations_is_repaired(self) -> None:
        """Texts in lists of dicts of lists are reached. # mutant: no recursion into lists."""
        payload = {
            "translations": {"nameTranslations": [{"language": "fra", "name": _twice("N\u00e9gociation")}]},
            "aliases": [{"name": _twice("Tra\u00eetres")}],
        }
        repaired, tally = repair_mojibake_tree(payload)
        assert repaired["translations"]["nameTranslations"][0]["name"] == "N\u00e9gociation"
        assert repaired["aliases"][0]["name"] == "Tra\u00eetres"
        assert tally == MojibakeTally(whole=2)

    def test_keys_are_never_repaired(self) -> None:
        """A key holding the marks is kept, its value is repaired. # mutant: the key repaired too."""
        key = _twice("cl\u00e9")
        repaired, _ = repair_mojibake_tree({key: _twice("\u00e9t\u00e9")})
        assert list(repaired) == [key]
        assert repaired[key] == "\u00e9t\u00e9"

    def test_a_name_gets_the_whole_string_rule_only(self) -> None:
        """A mixed name (it could name a file) is kept as served and counted left.

        # mutant: the segment path reached for every key, not only the overview ones.
        """
        repaired, tally = repair_mojibake_tree({"name": _MIXED, "aliases": [_MIXED]})
        assert repaired == {"name": _MIXED, "aliases": [_MIXED]}
        assert tally == MojibakeTally(left=2)

    def test_an_overview_is_repaired_by_segment_when_the_whole_string_fails(self) -> None:
        """A mixed overview comes out all clean, counted by segment. # mutant: the overview flag never set."""
        repaired, tally = repair_mojibake_tree({"overview": _MIXED})
        assert repaired == {"overview": _MIXED_CLEAN}
        assert tally == MojibakeTally(segment=1)

    def test_the_overview_flag_reaches_what_nests_under_an_overview_key(self) -> None:
        """The ``overviews`` dict of a search item, its lists, the translation records. # mutant: no propagation."""
        payload = {
            "overviews": {"fra": _MIXED},
            "more": {"overviews": [_MIXED]},
            "translations": {"overviewTranslations": [{"language": "fra", "overview": _MIXED}]},
        }
        repaired, tally = repair_mojibake_tree(payload)
        assert repaired["overviews"] == {"fra": _MIXED_CLEAN}
        assert repaired["more"] == {"overviews": [_MIXED_CLEAN]}
        assert repaired["translations"]["overviewTranslations"][0]["overview"] == _MIXED_CLEAN
        assert tally == MojibakeTally(segment=3)

    def test_a_wholly_double_encoded_overview_is_counted_whole_not_by_segment(self) -> None:
        """The whole-string rule goes first. # mutant: the segment path tried before the whole string."""
        _, tally = repair_mojibake_tree({"overview": _twice("L'\u00e9quipe \u00e0 l'\u00e9chelle")})
        assert tally == MojibakeTally(whole=1)

    def test_an_overview_the_segment_path_only_partly_repairs_is_counted_left(self) -> None:
        """A segment repaired and a double-encoded one that stays (a text encoded twice): counted left.

        The improved text goes on.

        # mutant: counted as repaired by segment whatever marks remain.
        """
        text = "Caf\u00e9 " + _twice(_twice("\u00e9"))
        repaired, tally = repair_mojibake_tree({"overview": text})
        assert repaired == {"overview": "Caf\u00e9 " + _twice("\u00e9")}
        assert tally == MojibakeTally(left=1)

    def test_a_clean_text_with_a_legitimate_a_tilde_is_not_counted(self) -> None:
        """No mark, no count. # mutant: a text counted left as soon as it holds an upper-case a tilde."""
        _, tally = repair_mojibake_tree({"name": "N\u00c3O", "overview": "MA\u00c7\u00c3 \u00e9"})
        assert tally == MojibakeTally()

    def test_a_text_that_does_not_repair_is_counted_left_and_kept(self) -> None:
        """Marked, not repairable by its key's rule: as served, counted. # mutant: the left counter never raised."""
        text = _twice("\u00e9") + " \u00e9"
        repaired, tally = repair_mojibake_tree({"name": text})
        assert repaired == {"name": text}
        assert tally == MojibakeTally(left=1)

    def test_it_is_idempotent(self) -> None:
        """A repaired payload repairs to itself, and counts nothing the second time."""
        payload = {"name": _twice("N\u00e9gociation"), "overview": _MIXED, "n": [1]}
        once, _ = repair_mojibake_tree(payload)
        twice, tally = repair_mojibake_tree(once)
        assert twice == once
        assert tally == MojibakeTally()

    def test_the_tree_does_not_mutate_its_input(self) -> None:
        """The payload handed in keeps its texts. # mutant: an in-place repair."""
        payload = {"name": _twice("N\u00e9gociation")}
        repair_mojibake_tree(payload)
        assert payload == {"name": _twice("N\u00e9gociation")}
