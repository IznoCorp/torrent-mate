"""Whether an upload a YouTube search answered is the trailer of the medium asked.

A search always answers something: asked for « Vina (2025) » it answers the trailer of another film, of
2024, whose title begins with the same word. A wrong trailer filed beside a film is worse than none, and
nothing would ever replace it, so an upload is taken only when all of this holds:

- the medium's title (or its original title) stands whole in the upload's title: what touches it is a
  separator, a year, or a word of the trailers' vocabulary, never another word nor a subtitle;
- a year named in the upload's title is the medium's, give or take one (a festival year); with no year,
  the title must be long enough (:data:`_TELLING_WORDS`) to name one medium, or be a title of two words
  the caller knows no other medium bears;
- the upload calls itself a trailer, and nothing says it is a review, a reaction, a fan's edit or a scene;
- it lasts what a trailer lasts.

Two media of the same title and the same year cannot be told apart here.

What TMDB lists under a medium is judged too, more lightly (:func:`other_than_the_trailer`): a person tied it
to that very medium, but called « trailer » a critic's review, a prize's speech, the film whole or a meme.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class Upload:
    """One answer of a YouTube search.

    Attributes:
        id: The video's id.
        title: Its title.
        duration_s: Its length in seconds, or ``None`` when the search does not say it.
    """

    id: str
    title: str
    duration_s: float | None


#: What a trailer lasts, in seconds: under it a spot or a short, over it an excerpt or the film.
_SHORTEST_S: Final = 20
_LONGEST_S: Final = 300

#: From this many words, a title names one medium without its year.
_TELLING_WORDS: Final = 3

#: From this many, it does when no other medium bears it.
_SOLE_WORDS: Final = 2

#: The most uploads kept from one search.
MAX_UPLOADS: Final = 3

_KIND_WORDS: Final = frozenset({"trailer", "trailers", "teaser", "annonce", "annonces"})

#: The words that may touch the medium's title without making it another title.
_PLAIN_WORDS: Final = _KIND_WORDS | frozenset(
    {
        *("official", "officiel", "officielle", "original", "originale", "new", "final", "first", "theatrical"),
        *("bande", "vf", "vo", "vost", "vostfr", "stfr", "st", "fr", "french", "english", "francais", "hd", "uhd"),
        *("4k", "720p", "1080p", "2160p", "film", "movie", "serie", "series", "saison", "season"),
        *("de", "du", "d", "by", "a", "from", "le", "la", "les", "the", "avec", "with"),
    }
)

#: The words that say the upload is something else about the medium.
_OTHER_THINGS: Final = frozenset(
    {
        *("review", "reviews", "critique", "avis", "reaction", "reactions", "reacts", "reagit", "explained", "analyse"),
        *("analysis", "breakdown", "parody", "parodie", "fan", "fanmade", "concept", "recut", "edit", "modern"),
        *("honest", "interview", "extrait", "extraits", "excerpt", "scene", "scenes", "clip", "ost", "soundtrack"),
        *("gameplay", "game", "lego", "ai", "ia", "podcast", "behind", "making", "featurette", "sweded"),
    }
)

#: What a video TMDB lists says when it is something about the medium, and does not call itself a trailer.
_ABOUT_IT: Final = _OTHER_THINGS | {
    *("video", "song", "theme", "opening", "ending", "prologue", "epilogue", "wins", "winning", "won"),
    *("oscar", "oscars", "bafta", "cesar", "critics", "critic"),
    *("trecho", "cena", "extracto", "escena", "fragmento", "estratto", "scena", "ausschnitt", "szene"),
}

#: What a video that calls itself a trailer says when it is about one, or an imitation of one. The other words of
#: :data:`_OTHER_THINGS` are left: a trailer may well be of « The Rules of the Game ».
_ABOUT_A_TRAILER: Final = frozenset(
    {
        *("review", "reviews", "critique", "reaction", "reactions", "reacts", "reagit", "explained", "analyse"),
        *("analysis", "breakdown", "parody", "parodie", "fan", "fanmade", "concept", "recut", "honest", "sweded"),
    }
)

_SEPARATORS: Final = frozenset('|-–—()[]{}/\\•·,.!?"«»“”+*~#&')
_TOKEN: Final = re.compile(r"\w+|[^\w\s]")
_YEAR: Final = re.compile(r"(?:19|20)\d\d")


def _tokens(text: str) -> list[str]:
    """Split a title into its words, folded, and its punctuation; an apostrophe only separates words.

    Args:
        text: The title.

    Returns:
        The words and the marks, in order.
    """
    plain = unicodedata.normalize("NFKD", text.casefold().replace("’", " ").replace("'", " "))
    return _TOKEN.findall("".join(char for char in plain if not unicodedata.combining(char)))


#: How a video calls itself a trailer, across languages and scripts; some write no space around the word.
_CALLS_ITSELF: Final = tuple(
    "".join(_tokens(word))
    for word in (
        *("trailer", "teaser", "annonce", "zwiastun", "fragman", "upoutavka", "elozetes", "forhandsvisning"),
        *("трейлер", "тизер", "τρέιλερ", "טריילר", "تريلر", "إعلان", "ट्रेलर", "ตัวอย่าง"),  # french-ok: other alphabets
        *("予告", "特報", "预告", "預告", "예고"),
    )
)


def _is_word(token: str) -> bool:
    """Whether a token is a word or a number, not a mark."""
    return token[0].isalnum() or token[0] == "_"


def _title_spans(tokens: Sequence[str], title: Sequence[str]) -> Iterable[tuple[int, int]]:
    """Every place where the title's words stand one after the other, whatever marks separate them.

    Args:
        tokens: The upload's tokens.
        title: The title's words.

    Yields:
        The first token's index and the one after the last.
    """
    words = [index for index, token in enumerate(tokens) if _is_word(token)]
    for start in range(len(words) - len(title) + 1):
        if [tokens[index] for index in words[start : start + len(title)]] == list(title):
            yield words[start], words[start + len(title) - 1] + 1


def _touches_plainly(neighbour: str | None) -> bool:
    """Whether what touches the title leaves it the same title.

    Args:
        neighbour: The token before or after it, or ``None`` at the end.

    Returns:
        True for nothing, a separator, a year or a word of the vocabulary.
    """
    return (
        neighbour is None
        or neighbour in _SEPARATORS
        or neighbour in _PLAIN_WORDS
        or _YEAR.fullmatch(neighbour) is not None
    )


def _stands_whole(tokens: Sequence[str], start: int, end: int) -> bool:
    """Whether the title found there is the whole title: no word nor subtitle prolongs it.

    Args:
        tokens: The upload's tokens.
        start: Where the title begins.
        end: The index after it.

    Returns:
        Whether it is.
    """
    after = tokens[end] if end < len(tokens) else None
    if after == ":":  # « Vina: Before 7 Days » is another title; « Heat: official trailer » is not
        after = tokens[end + 1] if end + 1 < len(tokens) else None
        if after is not None and after not in _PLAIN_WORDS:
            return False
    before = tokens[start - 1] if start else None
    return _touches_plainly(after) and (before == ":" or _touches_plainly(before))


def same_title(one: str, other: str) -> bool:
    """Whether two titles are the same words, whatever their case, accents and marks.

    Args:
        one: A title.
        other: Another.

    Returns:
        Whether they are.
    """
    return [token for token in _tokens(one) if _is_word(token)] == [t for t in _tokens(other) if _is_word(t)]


def bears_a_title(title: str, titles: Sequence[str]) -> bool:
    """Whether a video's title holds one of the medium's.

    Args:
        title: The video's title.
        titles: The medium's.

    Returns:
        Whether it does.
    """
    tokens = _tokens(title)
    own = ([token for token in _tokens(one) if _is_word(token)] for one in titles)
    return any(next(iter(_title_spans(tokens, words)), None) is not None for words in own if words)


def medium_named(title: str) -> str | None:
    """Read which medium a trailer's title names: « blue planet ii » in « Blue Planet II Official Trailer 2 | BBC ».

    Args:
        title: The video's title.

    Returns:
        The first words that are neither the trailers' vocabulary nor a year, folded, up to a mark or to the word
        « trailer »; ``None`` when there is none.
    """
    named: list[str] = []
    for token in (*_tokens(title), "|"):
        ends = token in _SEPARATORS or token == ":" or any(mark in token for mark in _CALLS_ITSELF)
        if not ends:
            named.append(token)
            continue
        while named and (named[-1] in _PLAIN_WORDS or _YEAR.fullmatch(named[-1])):
            named.pop()
        if any(word not in _PLAIN_WORDS and _is_word(word) for word in named):
            return " ".join(named)
        named = []
    return None


def is_the_trailer(
    upload: Upload, titles: Sequence[str], year: int | None, season: int | None = None, *, sole: bool = False
) -> bool:
    """Whether an upload is the trailer of the medium.

    Args:
        upload: The upload.
        titles: The medium's title, then its original one when it has another.
        year: The medium's year, or ``None``.
        season: The season asked, which the upload must name; ``None`` for a film or a whole show.
        sole: No other medium bears these titles.

    Returns:
        Whether it is taken.
    """
    if upload.duration_s is None or not _SHORTEST_S <= upload.duration_s <= _LONGEST_S:
        return False
    tokens = _tokens(upload.title)
    telling_words = _SOLE_WORDS if sole else _TELLING_WORDS
    for title in titles:
        words = [token for token in _tokens(title) if _is_word(token)]
        for start, end in _title_spans(tokens, words) if words else ():
            others = [token for token in (*tokens[:start], *tokens[end:]) if _is_word(token)]
            if (
                _stands_whole(tokens, start, end)
                and not _KIND_WORDS.isdisjoint(others)
                and _OTHER_THINGS.isdisjoint(others)
                and _year_agrees(others, year, telling=len(words) >= telling_words)
                and (season is None or {str(season), f"{season:02d}", f"s{season:02d}"} & set(others))
            ):
                return True
    return False


def other_than_the_trailer(title: str, duration_s: float | None, titles: Sequence[str]) -> str | None:
    """Say why a video TMDB lists as the medium's trailer is not one.

    TMDB says which medium it is about: a title in another language, a year of re-release or none at all refuse
    nothing. It is refused on its length, on a word that says it is something else, or when it neither calls itself
    a trailer nor bears the medium's title, whole or first.

    Args:
        title: The video's title.
        duration_s: Its length in seconds, or ``None`` when the site does not say it: not judged on it.
        titles: Every title the medium is known by: their words say nothing against it.

    Returns:
        The reason, or ``None`` when it is taken.
    """
    if duration_s is not None and not _SHORTEST_S <= duration_s <= _LONGEST_S:
        return f"it lasts {duration_s:.0f} s"
    tokens = _tokens(title)
    said = {token for token in tokens if _is_word(token)}
    bears_title = False
    for own in titles:
        words = [token for token in _tokens(own) if _is_word(token)]
        for start, end in _title_spans(tokens, words) if words else ():
            said -= set(words)
            bears_title = bears_title or start == 0 or _stands_whole(tokens, start, end)
    trailer = any(mark in word for word in said for mark in _CALLS_ITSELF)
    if about := said & (_ABOUT_A_TRAILER if trailer else _ABOUT_IT):
        return f"it says « {sorted(about)[0]} »"
    return None if trailer or bears_title else "it neither calls itself a trailer nor bears the title"


def _year_agrees(others: Sequence[str], year: int | None, *, telling: bool) -> bool:
    """Whether the years an upload names are compatible with the medium's.

    Args:
        others: The upload's words but the title's.
        year: The medium's year, or ``None``.
        telling: The title names one medium without a year.

    Returns:
        Whether they are.
    """
    years = [int(word) for word in others if _YEAR.fullmatch(word)]
    if not years or year is None:
        return telling
    return any(abs(named - year) <= 1 for named in years)


def trailers_among(
    uploads: Iterable[Upload],
    titles: Sequence[str],
    year: int | None,
    season: int | None = None,
    *,
    sole: bool = False,
) -> list[Upload]:
    """Keep the uploads that are the medium's trailer, those naming its very year first.

    Args:
        uploads: What the search answered, best first.
        titles: The medium's title, then its original one when it has another.
        year: The medium's year, or ``None``.
        season: The season asked, or ``None``.
        sole: No other medium bears these titles.

    Returns:
        :data:`MAX_UPLOADS` uploads at most, in the order they should be tried.
    """
    kept = [upload for upload in uploads if is_the_trailer(upload, titles, year, season, sole=sole)]
    kept.sort(key=lambda upload: str(year) not in upload.title)
    return kept[:MAX_UPLOADS]
