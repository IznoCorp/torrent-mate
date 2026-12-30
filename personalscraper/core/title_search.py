"""The search of a list by title: what « typed » finds, and which answer comes first.

ONE RULE, for the server and for the lists the interface filters itself (``webui/design/src/lib/title-search.ts``);
``contract/title-search-cases.json`` is the table of cases both are held to:

- accents, case, ligatures, invisible characters, punctuation, apostrophes and hyphens do not count, nor
  does the order of the words;
- each word typed is found at the START of a word of the title (« seign » finds « Le Seigneur des anneaux »);
- a word typed may run over several words of the title when only punctuation parts them (« spiderman », « walle »,
  « swat »), or when it ends where one of them ends (« mrrobot »): « them » does not find « The Matrix »;
- the whole text typed is also looked for without its spaces (« spider man » finds « Spiderman »);
- the best answers come first: the title typed whole, then the titles it opens, then those holding the words side by
  side, then those holding each somewhere.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from personalscraper.core.visible_text import visible

#: What Unicode's decomposition does not split, spelt as it is typed.
_SPELT: Final[Mapping[int, str]] = str.maketrans(
    {"œ": "oe", "æ": "ae", "ø": "o", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i", "ς": "σ"}
)

_WORD: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")

#: The ranks of an answer, the best first.
WHOLE, OPENS, SIDE_BY_SIDE, EACH_WORD, WITHOUT_SPACES = range(5)

#: How many titles are kept once cut into words: a library's few thousand, with the other titles of each.
_KEPT: Final[int] = 32768


def folded(text: str) -> str:
    """Drop accents, case and the characters nobody sees, and spell ligatures out.

    Args:
        text: Any text, NFC or NFD.

    Returns:
        The folded text, its punctuation kept.
    """
    bare = "".join(
        char for char in unicodedata.normalize("NFKD", visible(text)) if unicodedata.category(char)[0] != "M"
    )
    return bare.lower().translate(_SPELT)


@dataclass(frozen=True)
class _Cut:
    """A title cut into its words.

    Attributes:
        joined: The words, nothing between them.
        starts: Where each word starts in ``joined``.
        ends: Where each word ends in ``joined``.
        blocks: For each word, where the last word that punctuation alone parts from it ends.
    """

    joined: str
    starts: tuple[int, ...]
    ends: frozenset[int]
    blocks: tuple[int, ...]


@lru_cache(maxsize=_KEPT)
def _cut(title: str) -> _Cut:
    """Cut a title into words.

    Args:
        title: The title.

    Returns:
        Its words.
    """
    joined = ""
    starts: list[int] = []
    ends: list[int] = []
    blocks: list[int] = []
    for block in folded(title).split():
        words = _WORD.findall(block)
        for word in words:
            starts.append(len(joined))
            joined += word
            ends.append(len(joined))
        blocks += [len(joined)] * len(words)
    return _Cut(joined, tuple(starts), frozenset(ends), tuple(blocks))


@lru_cache(maxsize=256)
def _words(typed: str) -> tuple[str, ...]:
    """The words of a text typed.

    Args:
        typed: The text.

    Returns:
        Its folded words, in order.
    """
    return tuple(_WORD.findall(folded(typed)))


def _found(title: _Cut, word: str) -> bool:
    """Whether a word typed is found at the start of a word of a title.

    Args:
        title: The title, cut.
        word: The word, folded.

    Returns:
        Whether it is, by the module's rule.
    """
    if word not in title.joined:
        return False
    return any(
        title.joined.startswith(word, start) and (start + len(word) <= block or start + len(word) in title.ends)
        for start, block in zip(title.starts, title.blocks, strict=True)
    )


def rank(title: str, typed: str) -> int | None:
    """How well a title answers what was typed.

    Args:
        title: The title.
        typed: The text typed; one that holds no word answers nothing here (:func:`says_something`).

    Returns:
        :data:`WHOLE` for the best to :data:`WITHOUT_SPACES`; ``None`` when it does not answer.
    """
    words = _words(typed)
    if not words:
        return None
    cut, whole = _cut(title), "".join(words)
    if cut.joined == whole:
        return WHOLE
    beside = [start for start in cut.starts if cut.joined.startswith(whole, start)]
    if all(_found(cut, word) for word in words):
        return OPENS if 0 in beside else SIDE_BY_SIDE if beside else EACH_WORD
    return WITHOUT_SPACES if any(start + len(whole) in cut.ends for start in beside) else None


def best_rank(titles: Iterable[str | None], typed: str) -> int | None:
    """How well a medium of several titles answers what was typed.

    Args:
        titles: Its titles, the one the reader sees first.
        typed: The text typed.

    Returns:
        Twice the best :func:`rank`, one more when another title than the first gives it; ``None`` when none answers.
    """
    found = [
        2 * place + (index > 0)
        for index, title in enumerate(titles)
        if title and (place := rank(title, typed)) is not None
    ]
    return min(found, default=None)


def says_something(typed: str | None) -> bool:
    """Whether a text typed holds a word to look for: spaces and punctuation alone filter nothing.

    Args:
        typed: The text typed, if any.

    Returns:
        Whether it does.
    """
    return typed is not None and bool(_words(typed))
