"""Relevance ranking for the interactive media search.

This module answers a different question from the scrape matcher
(:mod:`personalscraper.scraper._match_score` and friends), and the distinction is
the whole reason it exists.

The scrape matcher decides **identity**: "is this release folder the same media as
this API result?". A folder name is a complete title, so a candidate whose title is
far longer than the query is evidence of a WRONG match — hence the length-ratio
guard and the superstring penalty, which are correct there, and the rule that only
the same title is certain.

This module decides **relevance**: "which media does this keyword mean?". An operator
types a short prefix precisely because they want the longer title back. Applying the
scrape guards here produced the defect diagnosed on 2026-08-05: 'monarch' scored
*Monarch: Legacy of Monsters* at exactly 0.000 (the guard skipped the title outright)
and 'spiderman' did the same to *Spider-Man: Brand New Day*, while 63 of 81
candidates tied at zero and the truncation to five discarded the right answer.

So the guards are absent here by design, replaced by positive prefix/subset bonuses,
and the ranking additionally consults popularity and recency — the signals that
separate four identically-titled unknown films from the one the operator meant.

Nothing in this module is imported by the scrape path.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from personalscraper.api.metadata._base import SearchResult
from personalscraper.core.letters import ROMAN_SEQUELS
from personalscraper.logger import get_logger
from personalscraper.scraper._match_tv import _exact_title_hits, _restore_french_elisions
from personalscraper.text_utils import media_processor

if TYPE_CHECKING:
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient

log = get_logger("search_ranking")

# ── Scoring weights ───────────────────────────────────────────────────────────
# Calibrated against the golden set in tests/scraper/test_search_ranking.py — every
# change here must keep that set green. They sum to 1.0 so a score stays in [0, 1].
WEIGHT_TITLE = 0.50
WEIGHT_POPULARITY = 0.40
WEIGHT_RECENCY = 0.05
WEIGHT_EXACT = 0.05

# HOW CLOSE A TITLE IS TO WHAT WAS TYPED. A keyword search names a title by its words: what counts is whether they are
# all there, WHOLE. « flow » is no word of « The Nokdu Flower », and that show passed before the film of that name.
CLOSE_EXACT = 1.0
#: The words typed are the whole of one part of the title: « Flow, le chat qui… », « Astérix : Le Domaine des dieux ».
CLOSE_PART = 0.97
CLOSE_START = 0.95
CLOSE_INSIDE = 0.90
CLOSE_SCATTERED = 0.87
#: The last word typed begins the title's word: a title half typed, or a plural forgotten (« stranger thing »).
CLOSE_BEGUN = 0.85
#: The shortest text that begins a word: one or two letters begin a word of every title.
BEGUN_FROM = 3
#: Not all the words are there: the letters alone are compared, for a title typed with a mistake.
LETTERS_ONLY = 0.8
#: A name only an alias carries, which the screen does not show.
ALIAS_ONLY = 0.98
#: TMDB answers a film or a show under a title its answer does not carry (« spirited away » for « Le Voyage de
#: Chihiro », « shrek 3 » for « Shrek le troisième »): the row itself says that the words typed name it. Read so only
#: while no known medium is called what was typed: « toc toc » is answered, and « House of the Dragon » is noise.
CLOSE_UNSEEN = 0.75
#: The title carries another number than the one typed: « Shrek 2 » is not what « shrek 3 » asks.
OTHER_NUMBER = 0.7

# HOW KNOWN A MEDIUM IS: the week's popularity, and the votes, which stay. The popularity alone put « Le Tombeau
# des lucioles » (1988, 7,000 votes) after two namesakes of 124 and 18 votes. Each has a fixed scale: measured against
# the lot's own highest, the best of an obscure lot passed for famous.
POPULARITY_TOP = 2_000.0
VOTES_TOP = 20_000
#: The part of the week in the fame, the votes having the rest: a film out this week passes a classic of its saga.
WEEK_SHARE = 0.55
#: Below this closeness by the letters, what a shortened text found is another title than the one typed.
NEAR_LETTERS = 0.8
#: How alike the texts of two entries of one name and one year are, for the two to be one show.
SAME_TEXT = 95.0
#: The shortest text that says so: two short ones are alike by chance.
SAME_TEXT_FROM = 40
#: The votes under which an entry without text is a double of the show of its name and year.
DOUBLE_VOTES = 10
#: The shortest text searched in place of another: below, everything answers it.
SHORTEST_TEXT = 3
#: How far down a show only TMDB knows is asked of TVDB again: what the person sees first.
NAMED_AGAIN_WITHIN = 3
#: The votes under which a title called by the ONE word typed says nothing: the word may be misspelt (« Interstelar »,
#: that nobody voted for) or two typed together (« starwars », amateur films).
ANSWERED_ALONE = 30
#: TVDB publishes neither: a show TMDB does not hold is little known, but not less than one nobody voted for.
FAME_UNMEASURED = 0.12

# AN EXACT TITLE COMES FIRST. « La Jetée » listed the Spanish show « El embarcadero », an alias of which is the title
# asked, before the film of that name; « dune » listed the third part before the film called « Dune ». The top quarter
# of the scale is theirs alone, the best known first; every other candidate is scored below it.
EXACT_LEAD = 0.25
#: An exact title leads when it is known: by its share of the lot's highest popularity, which measures the week, or by
#: the votes it gathered, which stay. The share alone left « Heat » (1995) under « Heated Rivalry », the series of the
#: month. Below both, the short title is an obscure namesake and the operator means the known one (« monarch »): the
#: captured namesakes hold 88 votes at most, the media meant above a thousand.
EXACT_KNOWN_SHARE = 0.3
EXACT_KNOWN_VOTES = 300
#: What an exact title loses when it is so only once its article (« The Batman ») or what tells namesakes apart
#: (« Camera Café (IT) ») is set aside, in fame.
EXACT_BUT_FOR = 0.10
#: What a provider adds after a title to tell namesakes apart: « The Office (US) », « Shogun (2024) ».
_DISAMBIGUATOR = re.compile(r"\s*\((?:\d{4}|[A-Z]{2,3})\)\s*$")
#: An article a title opens with, which is often left out when it is typed.
_ARTICLE = re.compile(r"^(?:the|le|la|les|l|un|une)\s+(?=\S)")  # french-ok: the articles of the titles typed
#: The numbers of a title, in figures or in words: « le problème à trois corps » is « Le Problème à 3 corps ». « un »
#: and « one » are left out, an article and a pronoun first. The French word is first: the one searched for a figure.
_NUMBER_WORDS = {  # french-ok: the numbers of the titles typed
    "2": ("deux", "two"),
    "3": ("trois", "three"),
    "4": ("quatre", "four"),
    "5": ("cinq", "five"),
    "6": ("six",),
    "7": ("sept", "seven"),
    "8": ("huit", "eight"),
    "9": ("neuf", "nine"),
    "10": ("dix", "ten"),
    "11": ("onze", "eleven"),
    "12": ("douze", "twelve"),
    "13": ("treize", "thirteen"),
}
_FIGURES = {word: figure for figure, words in _NUMBER_WORDS.items() for word in words}
_HUNDREDS = frozenset({"cent", "cents", "hundred"})
#: What makes one larger number of several words, which is not read.
_LARGER_NUMBER = frozenset(  # french-ok: the numbers of the titles typed
    {"vingt", "vingts", "trente", "quarante", "cinquante", "soixante", "cent", "cents", "mille", "hundred", "thousand"}
)
#: How alike a word typed and a word of the titles answered are, for the first to be the second misspelt.
MISSPELT_LETTERS = 85.0
#: The shortest word read as misspelt: two short words are alike by chance.
MISSPELT_FROM = 5
#: How many times the votes of a medium called as typed the first part of a better known saga has, to come with it:
#: « le seigneur des anneaux » is the trilogy, not the cartoon of 1978.
SAGA_TIMES = 10
#: Where a title is cut into parts.
_PARTS = re.compile(r"\s*[:,–—]\s*|\s+-\s+")

#: Age past which the recency component contributes nothing. Wide on purpose: a
#: 40-year-old classic should still be findable, just not boosted.
RECENCY_HORIZON_YEARS = 40


@dataclass(frozen=True)
class RankedResult:
    """A search result with its relevance score.

    Attributes:
        result: The provider search result, unmodified.
        score: Relevance score in [0.0, 1.0], higher is better.
        twins: The same medium under the provider's other numbers, when it lists it several times.
    """

    result: SearchResult
    score: float
    twins: tuple[SearchResult, ...] = ()


def _own_titles(result: SearchResult) -> list[str]:
    """The names a candidate goes by on the screen or in its own language.

    Args:
        result: The provider search result.

    Returns:
        Its title, original title and displayed title, each once and none empty.
    """
    return list(dict.fromkeys(title for title in (result.title, result.original_title, result.display_title) if title))


def _words(title: str) -> list[str]:
    """The words of a title as they are compared: no accent nor punctuation, « & » read « et », a number in figures.

    Args:
        title: The title.

    Returns:
        Its words, in order.
    """
    words = media_processor(title.replace("&", " et ")).split()
    words = [ROMAN_SEQUELS.get(word, word) if place else word for place, word in enumerate(words)]
    # « quatre cents » is « 400 », as « Les Quatre Cents Coups » is typed.
    for place in range(len(words) - 2, -1, -1):
        if words[place] in _FIGURES and words[place + 1] in _HUNDREDS:
            words[place : place + 2] = [f"{_FIGURES[words[place]]}00"]
    return [_FIGURES.get(word, word) if _is_alone(words, place) else word for place, word in enumerate(words)]


def _is_alone(words: list[str], place: int) -> bool:
    """Whether a number written in words is whole, and not a part of a larger one.

    Args:
        words: The words of a title.
        place: The number's place among them.

    Returns:
        ``False`` for the « quatre » of « quatre cents ».
    """
    beside = {*words[max(0, place - 1) : place], *words[place + 1 : place + 2]}
    return beside.isdisjoint(_LARGER_NUMBER | _FIGURES.keys())


def _closeness(asked: list[str], title: str) -> float:
    """How close one title is to the words typed.

    Args:
        asked: The words typed, as :func:`_words` gives them.
        title: The title.

    Returns:
        A closeness in [0.0, 1.0], on the ladder of the ``CLOSE_*`` constants.
    """
    words = _words(title)
    if not words:
        return 0.0
    typed, whole = "".join(asked), "".join(words)
    if typed == whole:
        return CLOSE_EXACT
    if any("".join(_words(part)) == typed for part in _PARTS.split(_DISAMBIGUATOR.sub("", title))):
        return CLOSE_PART
    # « spiderman » is « spider man »: the words are compared joined, from the start of one to the end of another.
    starts, place = [], 0
    for word in words:
        starts.append(place)
        place += len(word)
    ends = {*starts[1:], place}
    at = [start for start in starts if whole.startswith(typed, start)]
    full = [start for start in at if start + len(typed) in ends]
    if full:
        return CLOSE_START if full[0] == 0 else CLOSE_INSIDE
    if set(asked) <= set(words):
        return CLOSE_SCATTERED
    if at and len(typed) >= BEGUN_FROM:
        return CLOSE_BEGUN
    likeness = LETTERS_ONLY * _letters(asked, words)
    numbers, others = ({word for word in side if word.isdigit()} for side in (asked, words))
    return likeness * OTHER_NUMBER if numbers and others and not numbers & others else likeness


def _letters(asked: list[str], words: list[str]) -> float:
    """How alike the letters of two titles are, a title being read whole, by its first words and by its last ones.

    As many words as were typed: « interstelar » is one letter from « Interstellar », and « le seigneur des aneaux »
    from the start of « Le Seigneur des anneaux : Le Retour du roi ».

    Args:
        asked: The words typed.
        words: The words of the title.

    Returns:
        A likeness in [0.0, 1.0].
    """
    # Imported here rather than at module scope so this module stays independent of
    # rapidfuzz's import cost for callers that only need the dataclass.
    from rapidfuzz import fuzz

    typed, many = " ".join(asked), len(asked)
    return max(fuzz.ratio(typed, " ".join(one)) for one in (words, words[:many], words[-many:])) / 100.0


def _title_similarity(query: str, result: SearchResult, *, unseen: bool = True) -> float:
    """Best closeness across the candidate's titles.

    Deliberately has NO length-ratio guard and NO superstring penalty: both are
    correct for scrape identity and wrong for keyword retrieval (see module
    docstring).

    Args:
        query: The raw operator query.
        result: The candidate.
        unseen: Whether a row TMDB answers under a title it does not carry is read as named by what was typed.

    Returns:
        Similarity in [0.0, 1.0].
    """
    asked = _words(query)
    if not asked:
        return 0.0
    own = _own_titles(result)
    best = max((_closeness(asked, title) for title in own), default=0.0)
    aliased = max((_closeness(asked, alias) for alias in result.aliases if alias), default=0.0)
    best = max(best, ALIAS_ONLY * aliased)
    if unseen and result.provider == "tmdb" and best < CLOSE_UNSEEN and not _names_another(asked, own):
        return CLOSE_UNSEEN
    return best


def _names_another(asked: list[str], titles: list[str]) -> bool:
    """Whether a number was typed and the candidate's titles carry another one.

    Args:
        asked: The words typed.
        titles: The candidate's own titles.

    Returns:
        ``True`` when « Shrek 2 » is compared with « shrek 3 ».
    """
    numbers = {word for word in asked if word.isdigit()}
    carried = {word for title in titles for word in _words(title) if word.isdigit()}
    return bool(numbers and carried and not numbers & carried)


def _measured(result: SearchResult) -> bool:
    """Whether a provider says how known a candidate is.

    Args:
        result: The candidate.

    Returns:
        ``False`` for a show TVDB alone holds.
    """
    return result.popularity is not None or result.vote_count is not None


def _fame(result: SearchResult) -> float:
    """How known a candidate is, on [0.0, 1.0]: the week's popularity and the votes.

    Logarithmic on purpose: TMDB popularities and votes span several orders of magnitude, so a linear scale would
    flatten everything but the blockbuster to approximately zero.

    Args:
        result: The candidate.

    Returns:
        Its fame; :data:`FAME_UNMEASURED` when no provider measures it (TVDB search carries neither).
    """
    if not _measured(result):
        return FAME_UNMEASURED
    week = min(1.0, math.log1p(max(result.popularity or 0.0, 0.0)) / math.log1p(POPULARITY_TOP))
    if result.vote_count is None:
        return week
    votes = min(1.0, math.log1p(max(result.vote_count, 0)) / math.log1p(VOTES_TOP))
    return WEEK_SHARE * week + (1.0 - WEEK_SHARE) * votes


def _recency_component(result: SearchResult, now_year: int) -> float:
    """Score how recent a candidate is, on [0.0, 1.0].

    Args:
        result: The candidate.
        now_year: The reference year (injected — never read from the clock, so the
            golden set cannot rot as the wall clock moves).

    Returns:
        1.0 for the current year, decaying to 0.0 at RECENCY_HORIZON_YEARS.
    """
    if result.year is None:
        return 0.0
    age = now_year - result.year
    if age < 0:
        # An announced-but-unreleased title is as current as it gets.
        return 1.0
    return max(0.0, 1.0 - age / RECENCY_HORIZON_YEARS)


def _bare(title: str) -> str:
    """A title without accents, punctuation, spaces nor case: « Mission: Impossible » is « mission impossible ».

    « spiderman », « spider man » and « Spider-Man » are one: the answer does not depend on how the title was typed.

    Args:
        title: The title.

    Returns:
        Its letters and digits.
    """
    return "".join(_words(title))


def _named_exactly(query: str, result: SearchResult) -> float | None:
    """Tell whether a candidate is called exactly what was typed.

    Its own titles only: an alias is how it is called elsewhere, and the screen does not show it.

    Args:
        query: The raw operator query.
        result: The candidate.

    Returns:
        What it loses for being so only without its article or its disambiguator, 0.0 when it is as typed; ``None``
        when it is called something else.
    """
    asked = _bare(query)
    if not asked:
        return None
    titles = _own_titles(result)
    if any(_bare(title) == asked for title in titles):
        return 0.0
    plain = [" ".join(_words(_DISAMBIGUATOR.sub("", title))) for title in titles]
    typed = " ".join(_words(query))
    # The article of ONE side: « là-haut » and « le haut » are not one title.
    names = {name.replace(" ", "") for title in plain for name in (title, _ARTICLE.sub("", title))}
    if asked in names or _ARTICLE.sub("", typed).replace(" ", "") in {title.replace(" ", "") for title in plain}:
        return EXACT_BUT_FOR
    return None


def _known(result: SearchResult, popularity_max: float) -> bool:
    """Tell whether a candidate is known enough to be the one meant by a title it shares.

    Args:
        result: The candidate.
        popularity_max: The highest popularity in the lot, 0.0 when the lot lacks the signal.

    Returns:
        ``True`` when its popularity or its votes say so.
    """
    popular = popularity_max > 0.0 and (result.popularity or 0.0) >= EXACT_KNOWN_SHARE * popularity_max
    return popular or (result.vote_count or 0) >= EXACT_KNOWN_VOTES


def _clamp(value: float) -> float:
    """Bound a composite score to [0.0, 1.0].

    Needed because the year-agreement term is signed: without clamping, a
    disagreeing year could push a weak candidate below zero and re-create the
    zero-score tie block this module exists to eliminate.

    Args:
        value: The raw composite score.

    Returns:
        The value bounded to [0.0, 1.0].
    """
    return max(0.0, min(1.0, value))


def _year_agreement(result: SearchResult, query_year: int | None) -> float:
    """Adjustment in [-0.15, +0.15] for how well the candidate's year matches.

    Only the resolution deck supplies a year (it reads one off the release folder);
    the acquisition search passes None and this term vanishes. Unlike the scrape
    matcher's year handling, a mismatch DEMOTES rather than rejects — a keyword
    search must still be able to surface a remake the operator did not expect.

    Args:
        result: The candidate.
        query_year: The year the caller is looking for, or None.

    Returns:
        A signed adjustment; 0.0 when either year is unknown.
    """
    if query_year is None or result.year is None:
        return 0.0
    delta = abs(result.year - query_year)
    if delta == 0:
        return 0.15
    if delta <= 1:
        # Late-year releases routinely straddle a year boundary between regions.
        return 0.0
    return -0.15


def rank_search_results(
    query: str,
    results: list[SearchResult],
    *,
    kind: str,
    now_year: int,
    query_year: int | None = None,
    mistyped: bool = False,
) -> list[RankedResult]:
    """Rank provider search results by relevance to an operator query.

    Reorders; never drops. Truncation to a page is the caller's decision, so the
    caller can report an honest total (a search that silently discards candidates
    tells the operator they have seen everything when they have not).

    Args:
        query: The raw operator query.
        results: Provider search results, in provider order.
        kind: ``"movie"`` or ``"tv"`` — carried for the caller's tagging; the score
            itself is kind-agnostic.
        now_year: Reference year for the recency component.
        query_year: Year the caller is looking for, when known (the resolution deck
            reads one off the release folder). Agreement boosts, disagreement
            demotes — it never rejects.
        mistyped: Whether a shorter text brought candidates (:func:`shorter_texts`): TMDB did not answer them to
            the words typed, and none is read as named by them.

    Returns:
        Every input result, wrapped with its score, best first. Ties keep provider
        order (the sort is stable), which is the least surprising fallback.
    """
    del kind  # Scoring is kind-agnostic; the parameter documents the caller's intent.
    if not results:
        return []

    popularity_max = max((r.popularity or 0.0 for r in results), default=0.0)
    named = [_named_exactly(query, result) for result in results]
    leading = [lost is not None and _known(result, popularity_max) for result, lost in zip(results, named, strict=True)]
    unseen = not mistyped and not any(leading)
    if any(leading):
        # The first part of a saga that far more people voted for is what the words typed mean too.
        most = SAGA_TIMES * max(one.vote_count or 0 for one, leads in zip(results, leading, strict=True) if leads)
        asked = _words(query)
        for place, one in enumerate(results):
            if named[place] is None and (one.vote_count or 0) >= max(most, EXACT_KNOWN_VOTES):
                if max(_closeness(asked, title) for title in _own_titles(one) or [""]) == CLOSE_PART:
                    named[place], leading[place] = EXACT_BUT_FOR, True
    if any(leading):
        # The words typed ARE a title: a show no provider measures and that is called so comes after its known
        # namesakes, before what only holds the words (« Tom et Jerry », 1940, which TMDB does not hold).
        leading = [
            leads or (lost == 0.0 and not _measured(result))
            for result, lost, leads in zip(results, named, leading, strict=True)
        ]
    scored = [
        RankedResult(
            result=result,
            score=_clamp(
                WEIGHT_TITLE * _title_similarity(query, result, unseen=unseen)
                + WEIGHT_POPULARITY * _fame(result)
                + WEIGHT_RECENCY * _recency_component(result, now_year)
                + (WEIGHT_EXACT if lost is not None else 0.0)
                + _year_agreement(result, query_year)
            ),
        )
        for result, lost in zip(results, named, strict=True)
    ]
    # A year asked already tells the namesakes apart, and its caller shows the plain score.
    if query_year is not None:
        leading = [False] * len(results)
    if any(leading):
        scored = [
            replace(
                item,
                score=1.0
                - EXACT_LEAD * (1.0 - max(0.0, _fame(item.result) - (lost or 0.0) if _measured(item.result) else 0.0))
                if leads
                else (1.0 - EXACT_LEAD) * item.score,
            )
            for item, leads, lost in zip(scored, leading, named, strict=True)
        ]
    order = sorted(zip(scored, leading, strict=True), key=lambda one: (one[0].score, one[1]), reverse=True)
    return [item for item, _leads_it in order]


def is_answered(query: str, results: list[SearchResult]) -> bool:
    """Tell whether a lot holds what was typed, or whether a mistake in it may have hidden the answer.

    Args:
        query: The raw operator query.
        results: The candidates.

    Returns:
        ``True`` when a known medium was answered (TMDB answers none that the words typed do not name), or one
        whose title holds every word typed, and that is voted for when there is but one.
    """
    several = " " in query.strip()
    return any(
        (one.vote_count or 0) >= EXACT_KNOWN_VOTES
        or (
            (several or one.vote_count is None or one.vote_count >= ANSWERED_ALONE)
            and _title_similarity(query, one) >= ALIAS_ONLY * CLOSE_BEGUN
        )
        for one in results
    )


def shorter_texts(query: str) -> list[str]:
    """What to search instead of a title typed with a mistake: a provider wants every word right, half of them may be.

    « un petit truc en plus » finds nothing, « truc en plus » finds « Un p'tit truc en plus ». The end first: a
    title's start is what is most often misremembered (« le fabuleux voyage de Chihiro »).

    Args:
        query: The raw operator query.

    Returns:
        Two texts at most: its last words then its first ones, or the start of its only word.
    """
    words = query.split()
    if len(words) == 1:
        cuts = [words[0][: len(words[0]) * 2 // 3], words[0][: len(words[0]) * 3 // 5]]
    elif len(words) == 2:
        cuts = sorted(words, key=len, reverse=True)
    else:
        half = (len(words) + 1) // 2
        cuts = [" ".join(words[-half:]), " ".join(words[:half])]
    return [cut for cut in dict.fromkeys(cuts) if len(cut) >= SHORTEST_TEXT and cut != query]


def is_known_by_name(query: str, results: list[SearchResult]) -> bool:
    """Tell whether a lot holds a known medium called what was typed, on its own titles or its aliases.

    Args:
        query: The title typed.
        results: The candidates.

    Returns:
        ``False`` when what was answered is an obscure namesake, or a known medium of another name.
    """
    return any(
        (one.vote_count or 0) >= EXACT_KNOWN_VOTES
        and _title_similarity(query, one, unseen=False) >= ALIAS_ONLY * CLOSE_BEGUN
        for one in results
    )


def other_writing(query: str, results: list[SearchResult]) -> str | None:
    """How else a title may be written, when what was answered is not a known medium of that name.

    TMDB wants the very words of one of the titles it holds: « les intouchables » is not « Intouchables », nor « trois
    corps » « 3 corps ». And it may answer a known medium one of whose names holds the mistake typed (« jurasic park »).

    Args:
        query: The title typed.
        results: What was answered.

    Returns:
        The title with the word misspelt as the titles answered write it, else with its numbers in figures (or its
        figures in words), else without its article; ``None`` when none of the three applies.
    """
    from rapidfuzz import fuzz, process

    words = query.lower().split()
    held = {word for one in results for title in _own_titles(one) for word in media_processor(title).split()}
    right = []
    for word in words:
        plain = media_processor(word)
        near = None
        if len(plain) >= MISSPELT_FROM and plain.isalpha() and plain not in held:
            near = process.extractOne(plain, held, scorer=fuzz.ratio, score_cutoff=MISSPELT_LETTERS)
        right.append(near[0] if near is not None else word)
    if right != words:
        return " ".join(right)
    plain_words = [media_processor(word) for word in words]
    in_words = {figure: written[0] for figure, written in _NUMBER_WORDS.items()}
    swapped = [
        (_FIGURES.get(plain) or in_words.get(plain) or word) if _is_alone(plain_words, place) else word
        for place, (word, plain) in enumerate(zip(words, plain_words, strict=True))
    ]
    if swapped != words:
        return " ".join(swapped)
    bare = _ARTICLE.sub("", " ".join(words))
    return bare if bare != " ".join(words) and len(bare) >= SHORTEST_TEXT else None


def is_named(query: str, result: SearchResult) -> bool:
    """Tell whether a candidate another text found is called what was typed, or almost.

    Args:
        query: The title typed.
        result: The candidate.

    Returns:
        ``True`` when it is, its article aside.
    """
    return _named_exactly(query, result) is not None or is_near(query, result)


def is_near(query: str, result: SearchResult) -> bool:
    """Tell whether a candidate is called almost what was typed.

    Args:
        query: The raw operator query.
        result: The candidate, found by another text.

    Returns:
        ``True`` when a few letters separate the two, or only the spaces (« starwars »).
    """
    asked = _words(query)
    return any(
        _letters(asked, _words(title)) >= NEAR_LETTERS or _closeness(asked, title) >= CLOSE_SCATTERED
        for title in _own_titles(result)
    )


def show_to_name_again(query: str, ranked: list[RankedResult]) -> SearchResult | None:
    """Find the show TVDB should be asked again, by the title TMDB gives it.

    TVDB tells « à » from « a »: « demain a la une » finds nothing there, and the show TMDB knows was offered under
    its TMDB id, as a show nobody follows nor owns.

    Args:
        query: The text TVDB was asked.
        ranked: The candidates, best first.

    Returns:
        The first show only TMDB answered, among the first results, called what was typed and written otherwise;
        ``None`` when there is none.
    """
    asked = _spelled(query)
    for one in ranked[:NAMED_AGAIN_WITHIN]:
        row = one.result
        # Every word as it was typed: TVDB was asked them, and does not know the show.
        if row.provider != "tmdb" or str(row.media_type) != "tv" or asked <= _spelled(row.title):
            continue
        if _title_similarity(query, row) >= CLOSE_BEGUN or is_near(query, row):
            return row
    return None


def _spelled(title: str) -> set[str]:
    """The words of a title as they are written, their accents kept.

    Args:
        title: The title.

    Returns:
        Its words, in lower case.
    """
    return set(re.findall(r"\w+", unicodedata.normalize("NFC", title).casefold()))


def identify_shows(candidates: list[SearchResult], tvdb_rows: list[SearchResult]) -> list[SearchResult]:
    """Give the shows only TMDB answered the TVDB row they are, once another question brought one of the two.

    Args:
        candidates: The candidates of the search, whatever text found each.
        tvdb_rows: What TVDB answered to the title TMDB gives; empty to join the candidates among themselves.

    Returns:
        The candidates, each show the two providers know once, under its TVDB id. A row of ``tvdb_rows`` that is
        none of them is left out.
    """
    alone = [one for one in candidates if one.provider == "tmdb" and str(one.media_type) == "tv"]
    # A TVDB row that has its popularity has its TMDB row already.
    unjoined = [one for one in candidates if one.provider == "tvdb" and one.popularity is None]
    known = {one.provider_id for one in candidates if one.provider == "tvdb"}
    asked = [*unjoined, *(row for row in tvdb_rows if row.provider_id not in known)]
    found = _correlated(asked, alone)
    joined = merge_tv_results([row for row in asked if row.provider_id in found], list(found.values()))
    left = {(one.provider, one.provider_id) for one in joined} | {("tmdb", one.provider_id) for one in found.values()}
    return [
        *joined,
        *(one for one in candidates if str(one.media_type) != "tv" or (one.provider, one.provider_id) not in left),
    ]


def _correlation_keys(result: SearchResult) -> set[tuple[str, int]]:
    """Every name and year a show can be recognised under across providers, when no id tells.

    The ~20% of live TVDB rows that carry no ``remote_ids`` are recognised so. TVDB titles a row in English
    (« DuckTales (2017) ») where TMDB answers in the client's language (« La Bande à Picsou »): the title alone
    never matched them, and the show was listed twice. So every name counts, the translations included, without what
    tells namesakes apart, the year telling it.

    Args:
        result: The candidate.

    Returns:
        The keys; none for a row without a year.
    """
    if result.year is None:
        return set()
    return {(name, result.year) for name in plain_names((*_own_titles(result), *result.aliases))}


def plain_names(titles: Iterable[str]) -> set[str]:
    """The names of a medium as two sources are compared: bare, without what tells namesakes apart.

    Args:
        titles: Its titles.

    Returns:
        The names, none empty.
    """
    return {_bare(_DISAMBIGUATOR.sub("", title)) for title in titles} - {""}


def shows_by_name(lot: list[SearchResult]) -> dict[tuple[str, int], list[SearchResult]]:
    """Sort the shows of a lot under every name and year they are known by.

    Args:
        lot: The candidates of a search.

    Returns:
        ``{(bare name, year): the shows called so}``.
    """
    named: dict[tuple[str, int], list[SearchResult]] = {}
    for one in lot:
        if str(one.media_type) == "tv":
            for key in _correlation_keys(one):
                named.setdefault(key, []).append(one)
    return named


def _correlated(tvdb_results: list[SearchResult], tmdb_results: list[SearchResult]) -> dict[str, SearchResult]:
    """Find the TMDB row of each TVDB row: by the id TVDB names, then by a name and a year only the two share.

    Args:
        tvdb_results: The TVDB rows.
        tmdb_results: The TMDB rows.

    Returns:
        ``{TVDB id: its TMDB row}``, a TMDB row at most once.
    """
    by_id = {row.provider_id: row for row in tmdb_results}
    found: dict[str, SearchResult] = {}
    for row in tvdb_results:
        match = by_id.pop((row.external_ids or {}).get("tmdb", ""), None)
        if match is not None:
            found[row.provider_id] = match
    # A name two rows of one side share says nothing: both are left as they are, and shown apart.
    sides = ([row for row in tvdb_results if row.provider_id not in found], list(by_id.values()))
    of_tvdb, of_tmdb = (shows_by_name(rows) for rows in sides)
    taken: set[str] = set()
    for key, (tvdb_row, *others) in of_tvdb.items():
        match, *more = of_tmdb.get(key, [None])
        if match is None or others or more or tvdb_row.provider_id in found or match.provider_id in taken:
            continue
        # A provider naming another id on each row says two shows, whatever their name and year.
        named = {"tmdb": match.provider_id, **(match.external_ids or {})}
        if any(
            value and named.get(provider) not in (None, "", value)
            for provider, value in (tvdb_row.external_ids or {}).items()
        ):
            continue
        found[tvdb_row.provider_id] = match
        taken.add(match.provider_id)
    return found


def merge_tv_results(
    tvdb_results: list[SearchResult],
    tmdb_results: list[SearchResult],
) -> list[SearchResult]:
    """Merge TVDB and TMDB TV search results into one candidate set.

    The scrape path consults TMDB for a show only when TVDB is entirely silent, and
    TVDB counts as "speaking" as soon as it returns any row at all — even one
    scoring zero. For identification that rule is right (TVDB is canonical). For a
    SEARCH it is what hid the answer: on 'monarch', one junk TVDB row was enough to
    suppress TMDB, which ranked the wanted show first.

    So the search merges both. TVDB keeps the identity, because the follow id must
    remain the TVDB id (§5 — the media is scraped by the id chosen at add time),
    while TMDB contributes the popularity TVDB does not publish.

    A row that correlates with nothing is KEPT rather than dropped: an operator can
    arbitrate between two candidates on screen, but not between one and one that
    silently vanished.

    Args:
        tvdb_results: TVDB search results (may be empty).
        tmdb_results: TMDB TV search results (may be empty).

    Returns:
        Merged candidates: correlated pairs collapsed onto the TVDB row enriched
        with TMDB's popularity, then the TMDB rows TVDB did not know.
    """
    found = _correlated(tvdb_results, tmdb_results)
    merged: list[SearchResult] = []
    for tvdb_row in tvdb_results:
        match = found.get(tvdb_row.provider_id)
        # Graft ONLY the signals TVDB lacks. Identity, title and artwork stay TVDB's.
        merged.append(
            tvdb_row
            if match is None
            else replace(
                tvdb_row,
                popularity=match.popularity,
                vote_count=match.vote_count,
                overview=tvdb_row.overview or match.overview,
                external_ids={**match.external_ids, **tvdb_row.external_ids, "tmdb": match.provider_id},
            )
        )
    consumed = {match.provider_id for match in found.values()}
    joined = {key for row in tvdb_results if row.provider_id in found for key in _correlation_keys(row)}
    undated = {name for row in tvdb_results if row.year is None for name in plain_names(_own_titles(row))}
    merged.extend(
        row for row in tmdb_results if row.provider_id not in consumed and not _is_empty_double(row, joined, undated)
    )
    return _without_doubles(merged)


def _without_doubles(shows: list[SearchResult]) -> list[SearchResult]:
    """Leave out the second entry a provider holds of one show.

    TVDB holds « Vikings : La saga des Bluetooth » twice, with one text. The name and the year are not enough: two
    « Sherlock Holmes » began in 1984, the one of Granada and the one of the dogs.

    Args:
        shows: The shows of a search, those the two providers share joined.

    Returns:
        The shows, in their order, each once. Of two entries, the one the other provider knows is kept.
    """
    left_out: set[int] = set()
    for rows in shows_by_name(shows).values():
        kept: list[SearchResult] = []
        for one in sorted(rows, key=lambda row: (not _measured(row), -(row.vote_count or 0))):
            if any(_is_the_same_entry(other, one) for other in kept):
                left_out.add(id(one))
            else:
                kept.append(one)
    return [one for one in shows if id(one) not in left_out]


def _is_the_same_entry(kept: SearchResult, other: SearchResult) -> bool:
    """Tell whether two entries of one name and one year are one show: the same first day, or the same text.

    Args:
        kept: The entry kept.
        other: The other entry.

    Returns:
        ``True`` when they are. Two entries of two providers are read so only when the first was joined to its other
        entry: joining them is :func:`_correlated`'s.
    """
    from rapidfuzz import fuzz

    if kept.provider != other.provider and "tmdb" not in kept.external_ids:
        return False
    if kept.released and kept.released == other.released:
        return True
    return min(len(kept.overview), len(other.overview)) >= SAME_TEXT_FROM and (
        fuzz.ratio(kept.overview, other.overview) >= SAME_TEXT
    )


def _is_empty_double(row: SearchResult, joined: set[tuple[str, int]], undated: set[str]) -> bool:
    """Whether a TMDB row is a second, empty entry of a show the two providers already share.

    « La casa de papel » (2017) is twice at TMDB: the show, and an entry with no text that two people voted for.

    Args:
        row: The TMDB row, which no TVDB row was joined to.
        joined: The names and years of the shows the two providers share.
        undated: The names of the shows TVDB announces without a date, which no year can join.

    Returns:
        ``True`` when it has one of these names that year, or one announced and no year either, no text and hardly a
        vote.
    """
    if row.overview or (row.vote_count or 0) >= DOUBLE_VOTES:
        return False
    if row.year is None:
        return not undated.isdisjoint(plain_names(_own_titles(row)))
    return not joined.isdisjoint(_correlation_keys(row))


#: The television providers :func:`gather_tv_candidates` asks.
_TV_PROVIDERS = 2


class TvProvidersFailed(Exception):
    """Both television providers raised: nobody could answer, which is not « nothing found ».

    Attributes:
        failures: What each provider raised, for a caller that tells a refused key from an outage.
    """

    def __init__(self, query: str, failures: tuple[BaseException, ...] = ()) -> None:
        """Keep the query and what each provider raised.

        Args:
            query: The query nobody answered.
            failures: What each provider raised.
        """
        super().__init__(query)
        self.failures = failures


def gather_tv_candidates(
    tvdb_client: TVDBClient,
    tmdb_client: TMDBClient,
    query: str,
    *,
    year: int | None = None,
    raise_when_all_fail: bool = False,
    failed: list[tuple[str, BaseException]] | None = None,
) -> list[SearchResult]:
    """Query both TV providers and merge, degrading when one of them fails.

    A search must not die because a provider coughs: whichever side answers is
    served. But the failure is LOGGED rather than swallowed (§8, nothing in
    silence) — a search quietly running on half its sources looks identical to a
    healthy one, and that is precisely how a degraded result set gets mistaken for
    the truth.

    Args:
        tvdb_client: Client exposing ``search_series(query, year)``.
        tmdb_client: Client exposing ``search_tv(query, year)``.
        query: The operator query.
        year: Optional year hint forwarded to both providers.
        raise_when_all_fail: When ``True``, both providers raising is a :class:`TvProvidersFailed`
            instead of an empty list, for a caller that must tell « unreachable » from « no
            match » (v1's search). ``False`` keeps the degrade-to-empty every other caller relies on.
        failed: Where each provider that raised is noted with what it raised, for a caller that
            says which side a degraded lot is missing; nothing is noted when ``None``.

    Returns:
        Merged candidates; empty only when BOTH providers yielded nothing.

    Raises:
        TvProvidersFailed: Both providers raised, and ``raise_when_all_fail`` is set.
    """
    tvdb_rows: list[SearchResult] = []
    tmdb_rows: list[SearchResult] = []
    failures: list[BaseException] = []
    try:
        tvdb_rows = list(tvdb_client.search_series(query, year))
        if not tvdb_rows:
            # TVDB finds nothing for ``L Institut`` yet the show for ``L'Institut``: retry once with
            # the French elisions restored, keeping only the rows that carry the typed title (the
            # same rule as the scrape matcher, ``match_tvshow_tvdb_detailed``).
            restored = _restore_french_elisions(query)
            if restored is not None:
                tvdb_rows = _exact_title_hits(list(tvdb_client.search_series(restored, year)), query)
    except Exception as exc:  # noqa: BLE001 — provider adapters raise a mixed bag
        failures.append(exc)
        if failed is not None:
            failed.append(("tvdb", exc))
        log.warning("search_tv_provider_degraded", provider="tvdb", query=query, error=str(exc))
    try:
        tmdb_rows = list(tmdb_client.search_tv(query, year))
    except Exception as exc:  # noqa: BLE001 — same contract
        failures.append(exc)
        if failed is not None:
            failed.append(("tmdb", exc))
        log.warning("search_tv_provider_degraded", provider="tmdb", query=query, error=str(exc))
    if raise_when_all_fail and len(failures) == _TV_PROVIDERS:
        raise TvProvidersFailed(query, tuple(failures))
    return merge_tv_results(tvdb_rows, tmdb_rows)
