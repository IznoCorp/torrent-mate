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

# Nine invented names that carry the faulty sequences of the dry run's names (no real title), and the clean French
# that must stay as it is.
_CLEAN_NAMES = [
    "Le phare au bout des gr\u00e8ves",
    "Cap \u00e0 l'ouest",
    "R\u00e9cifs \u00e0 franchir",
    "M\u00e9ditation",
    "Hu\u00eetres",
    "La for\u00eat des fr\u00e8res",
    "Rendez-vous au quai d\u00e9sir\u00e9",
    "La r\u00e9colte",
    "Pas chass\u00e9",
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
        assert holds_double_encoding("gr\u00c3\u00a8ves")
        assert holds_double_encoding("Caf\u00e9 gr\u00c3\u00a8ves")
        assert holds_double_encoding(_twice("l\u2019") + "\u00e9quipe")

    def test_a_mixed_name_is_left_as_served_and_judged_corrupted(self) -> None:
        """A clean accent beside a double-encoded one, as a NAME: no repair (the whole trip fails), counted left.

        # mutant: the left count skipped for a name that cannot be repaired.
        """
        text = "Caf\u00e9 " + _twice("gr\u00e8ves")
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
        repaired, tally = repair_mojibake_tree({"overview": "Caf\u00e9 " + _twice("gr\u00e8ves")})
        assert repaired == {"overview": "Caf\u00e9 gr\u00e8ves"}
        assert tally == MojibakeTally(segment=1)


class TestWholeStringRepair:
    """``repair_mojibake``: the whole string round-trips, or it is returned untouched."""

    @pytest.mark.parametrize("clean", _CLEAN_NAMES)
    def test_the_ten_corrupted_names_come_out_clean(self, clean: str) -> None:
        """Each name carrying the dry run's faulty sequences is repaired.

        # mutant: ``has_mojibake_marks`` always False, or the decode dropped.
        """
        assert repair_mojibake(_twice(clean)) == clean

    def test_a_name_read_as_latin_1_is_repaired_as_well(self) -> None:
        """The latin-1 reading (the NBSP of ``a grave`` is U+00A0 in both) gives the same text."""
        assert repair_mojibake(_twice("Cap \u00e0 l'ouest", "latin-1")) == "Cap \u00e0 l'ouest"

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
        mixed = _twice("Cap \u00e0 l'ouest") + ". Une journ\u00e9e particuli\u00e8re"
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
        assert has_mojibake_marks("gr\u00c3\u00a8ves")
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
            "translations": {"nameTranslations": [{"language": "fra", "name": _twice("M\u00e9ditation")}]},
            "aliases": [{"name": _twice("Hu\u00eetres")}],
        }
        repaired, tally = repair_mojibake_tree(payload)
        assert repaired["translations"]["nameTranslations"][0]["name"] == "M\u00e9ditation"
        assert repaired["aliases"][0]["name"] == "Hu\u00eetres"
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
        payload = {"name": _twice("M\u00e9ditation"), "overview": _MIXED, "n": [1]}
        once, _ = repair_mojibake_tree(payload)
        twice, tally = repair_mojibake_tree(once)
        assert twice == once
        assert tally == MojibakeTally()

    def test_the_tree_does_not_mutate_its_input(self) -> None:
        """The payload handed in keeps its texts. # mutant: an in-place repair."""
        payload = {"name": _twice("M\u00e9ditation")}
        repair_mojibake_tree(payload)
        assert payload == {"name": _twice("M\u00e9ditation")}


# Finding 1 of round a1: a clean word ending in a capital lead (A circumflex, A tilde, A diaeresis, A ring) directly
# followed by a punctuation a clean word ends with decodes into the targets too. Every one of them, and its lower
# form, before each punctuation, alone and inside a title, is judged clean and returned unchanged.
_CAPITAL_LEADS = ["\u00c2", "\u00c3", "\u00c4", "\u00c5"]
_LOWER_LEADS = ["\u00e2", "\u00e3", "\u00e4", "\u00e5"]
_WORD_ENDINGS = {
    "ellipsis": "\u2026",
    "no-break space": "\u00a0",
    "apostrophe": "\u2019",
    "closing quote": "\u201d",
    "en dash": "\u2013",
}
_LEAD_BEFORE_ENDING = [
    pytest.param(text, id=f"{form}-U+{ord(lead):04X}-{name}")
    for name, ending in _WORD_ENDINGS.items()
    for lead in _CAPITAL_LEADS + _LOWER_LEADS
    for form, text in (
        ("alone", lead + ending),
        (
            "in a title",
            f"IRM{lead}{ending} ET MOI" if lead in _CAPITAL_LEADS else f"Le irm{lead}{ending} et moi",
        ),
    )
]
# The review's own inputs (and the correctness reader's), each judged clean and left as served.
_REVIEW_INPUTS = [
    "IRM\u00c3\u2026",
    "IRM\u00c3\u00a0!",
    "NG\u00c3\u00a0!",
    "IRM\u00c3\u20132",
    "P\u00c5\u2026",
    "P\u00c5\u00a0!",
    "KES\u00c4\u2026",
    "MA\u00c7\u00c3\u2026",
    "\u201cP\u00c5\u201d",
    "\u00ab\u00a0IRM\u00c3\u00a0\u00bb",
    "S\u00c3\u2026",
    "V\u00c3\u201d",
    "CR\u00c2\u00a0",
    "\u00abMA\u00c7\u00c3\u00bb",
    "LE \u00c2\u00a0!",
    "\u00c2\u00a0!",
    "IRM\u00c3\u2014",
]


class TestACleanWordInCapitalsBeforeAPunctuation:
    """A WEAK segment (capital lead, punctuation a clean word ends with) is a double encoding only in context."""

    @pytest.mark.parametrize("text", _LEAD_BEFORE_ENDING + _REVIEW_INPUTS)
    def test_it_is_judged_clean(self, text: str) -> None:
        """# mutant: the weak-segment check removed from ``_segment_character`` (``P\u00c5\u2026`` judged corrupted)."""
        assert not holds_double_encoding(text)

    @pytest.mark.parametrize("text", _LEAD_BEFORE_ENDING + _REVIEW_INPUTS)
    def test_no_repair_changes_it(self, text: str) -> None:
        """The whole trip and the segment rule return it as served.

        # mutant: the whole trip gated by the pre-filter instead of the judge (``IRM\u00c3\u2026`` comes out
        with a ring A); the weak-segment check removed (``P\u00c5\u2026`` comes out as a Latvian N).
        """
        assert repair_mojibake(text) == text
        assert repair_mojibake_segments(text) == text

    @pytest.mark.parametrize("key", ["name", "overview"])
    @pytest.mark.parametrize("text", _LEAD_BEFORE_ENDING + _REVIEW_INPUTS)
    def test_the_tree_changes_and_counts_nothing(self, text: str, key: str) -> None:
        """As a name and as an overview: unchanged, tally 0/0/0. # mutant: as above."""
        repaired, tally = repair_mojibake_tree({key: text})
        assert repaired == {key: text}
        assert tally == MojibakeTally()


class TestTheWeakSegmentsOfARealFaultAreStillRepaired:
    """Each context rule of ``_weak_segment_holds`` reads a real double encoding; each test names its branch."""

    @pytest.mark.parametrize(
        "clean",
        [
            pytest.param("Cap \u00e0 l'ouest", id="a-grave-between-spaces"),
            pytest.param("voil\u00e0!", id="a-grave-after-a-lower-case-letter"),
            pytest.param("H\u00d4TEL", id="capital-o-circumflex-before-a-letter"),
            pytest.param("C\u0152UR", id="capital-oe-before-a-letter"),
            pytest.param("d\u00fb", id="u-circumflex-after-a-lower-case-letter"),
            pytest.param("Bonjour\u00a0!", id="no-break-space-after-a-word"),
            pytest.param("texte\u00bb", id="closing-quote-after-a-lower-case-letter"),
        ],
    )
    def test_a_name_holding_only_a_weak_segment_is_repaired_whole(self, clean: str) -> None:
        """Judged corrupted and repaired by the whole trip.

        # mutant, one per case: the branch of ``_weak_segment_holds`` that reads it removed (``following.isspace()``,
        ``previous.islower()`` for the a grave, ``following.isalpha()`` twice, ``previous.islower()`` for the
        letters, the no-break space rule, ``previous.islower()`` for the closing quote).
        """
        assert holds_double_encoding(_twice(clean))
        assert repair_mojibake(_twice(clean)) == clean

    def test_a_closing_quote_after_a_no_break_space_is_repaired_in_a_mixed_overview(self) -> None:
        """The segment path reads the character it has already repaired before a weak segment.

        # mutant: ``previous.isspace()`` removed from the closing-quote rule (the closing quote stays double-encoded).
        """
        text = "Caf\u00e9 " + _twice("\u00ab\u00a0texte\u00a0\u00bb")
        repaired, tally = repair_mojibake_tree({"overview": text})
        assert repaired == {"overview": "Caf\u00e9 \u00ab\u00a0texte\u00a0\u00bb"}
        assert tally == MojibakeTally(segment=1)

    def test_the_segment_path_reads_what_it_repaired_before_the_segment(self) -> None:
        """A no-break space after a repaired a grave: its previous character is the a grave, not the served byte.

        # mutant: the segment repair reads the served character before the segment (the space stays double-encoded).
        """
        text = "Caf\u00e9 " + _twice("l\u00e0\u00a0?")
        assert repair_mojibake_segments(text) == "Caf\u00e9 l\u00e0\u00a0?"

    def test_the_judge_reads_no_character_before_the_start(self) -> None:
        """A weak segment at index 0 has nothing before it, never the text's last character.

        # mutant: ``text[index - 1]`` read at index 0 (the last character, ``!``, admits the no-break space).
        """
        assert not holds_double_encoding("\u00c2\u00a0!")

    def test_a_weak_segment_of_a_fully_double_encoded_name_follows_its_strong_one(self) -> None:
        """A name the whole trip proves double-encoded (a strong segment) is repaired whole, its weak segments too."""
        clean = "\u00c9T\u00c9\u00a0!"
        assert repair_mojibake(_twice(clean)) == clean
