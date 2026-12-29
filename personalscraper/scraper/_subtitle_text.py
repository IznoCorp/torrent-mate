"""The language of a subtitle, read in the file when its name says nothing.

An ``idx`` writes it down. A text is told by its script, or by the small words each language cannot do without: a text
too short, or as near to a second language as to the first, tells none. Images (``sup``, a ``sub`` alone) never do.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from personalscraper.core.languages import language_code
from personalscraper.logger import get_logger

__all__ = ["languages_said"]

log = get_logger("scraper")

#: What is read of a file: a whole subtitle's text is seldom more, and the rest would say the same.
_READ: Final = 262_144
_INDEX_LANGUAGE: Final = re.compile(r"^id:\s*([A-Za-z]{2,3})\b", re.MULTILINE)
#: What is no speech: a tag, an override, the nine fields before a line of ``ass``.
_MARKUP: Final = re.compile(r"<[^>]*>|\{[^}]*\}|^Dialogue:(?:[^,\n]*,){9}", re.MULTILINE)
_WORD: Final = re.compile(r"[^\W\d_]+")

#: The small words of each language, without their accents, which a text often lacks. Those of a language that cannot be
#: answered stop it being taken for another.
_SMALL_WORDS: Final[dict[str, frozenset[str]]] = {
    code: frozenset(words.split())
    for code, words in {
        "en": "the and you that this what not is are was have with they your for of to it he she we do don my",
        "fr": "le la les des est que qui pas je tu vous nous il elle ne une un dans pour avec ce mais et ca qu",  # french-ok: word list
        "es": "el la los las que no es una un por para con pero lo esta yo tu me te se de en y mi",
        "de": "der die das ist nicht ich du sie wir und ein eine mit was fur auf es haben war sind den dem",
        "it": "il la che non e un una per con sono ma di lo gli mi ti si ho hai questo cosa della sei",  # french-ok: word list
        "pt": "o a os as que nao e um uma para com mas de eu voce esta isso me do da em por ele ela",
        "nl": "de het een en is niet ik je dat van wat we zijn hij met voor heb maar er op ze aan",
        "da": "og det er ikke jeg du en et pa til med af den har hvad vi for der skal mig",  # french-ok: word list
        "no": "og det er ikke jeg du en et pa til med av den har hva vi for som skal meg",  # french-ok: word list
        "sv": "och det ar inte jag du en ett pa till med av den har vad vi for som ska mig att",
        "fi": "on ei ja se etta mina sina han mita en ole mutta oli me tama niin kun nyt olen",
        "pl": "nie to sie na jest ze co jak w z do tak ja ale mnie ty czy tego jestem i",
        "tr": "bir bu ne ve icin ben sen mi degil cok var o da de evet hayır ama beni",
        "ro": "nu sa si este ca ce o un in de la cu pe eu te ma am ai mai pentru",  # french-ok: word list
        "ca": "el la els les que no es una un per amb pero de en i aixo jo aquest",  # french-ok: word list
    }.items()
}
#: The languages above that are there to tell the others apart, and have no code Plex is given here.
_NEVER_ANSWERED: Final[frozenset[str]] = frozenset({"ca"})
#: A script one language alone writes, or nearly; the kana before the Chinese characters Japanese shares.
_SCRIPTS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),
    ("ko", re.compile(r"[\uac00-\ud7af]")),
    ("zh", re.compile(r"[\u4e00-\u9fff]")),
    ("el", re.compile(r"[\u0370-\u03ff]")),
    ("he", re.compile(r"[\u0590-\u05ff]")),
    ("th", re.compile(r"[\u0e00-\u0e7f]")),
)
#: How many letters of a script are a text, and how many words a text needs to tell its language.
_LETTERS: Final = 40
_WORDS: Final = 20
#: The share of a text its language's small words are at the least, and how far ahead of the second they must be.
_SHARE: Final = 0.15
_AHEAD: Final = 1.4


def _text(path: Path) -> str:
    """The text of a subtitle, without its times nor its styles.

    Args:
        path: The file.

    Returns:
        It; nothing for a file of images, or one that cannot be read.
    """
    try:
        with path.open("rb") as file:
            raw = file.read(_READ)
    except OSError as exc:
        log.warning("subtitle_unreadable", filename=path.name, error=str(exc))
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    elif b"\x00" in raw:
        return ""
    else:
        try:
            # Cut in the middle of a letter, the end of what was read is no proof of another encoding.
            text = raw.decode("utf-8-sig", errors="ignore" if len(raw) == _READ else "strict")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
    return _MARKUP.sub(" ", text.replace("\r", ""))


def _language_of(text: str) -> str | None:
    """The language a text is written in.

    Args:
        text: The text.

    Returns:
        Its code; ``None`` when the text does not tell.
    """
    for code, script in _SCRIPTS:
        if len(script.findall(text)) >= _LETTERS:
            return code
    bare = "".join(one for one in unicodedata.normalize("NFKD", text) if not unicodedata.combining(one))
    words = [word.casefold() for word in _WORD.findall(bare)]
    if len(words) < _WORDS:
        return None
    counts = sorted(
        ((sum(word in small for word in words), code) for code, small in _SMALL_WORDS.items()), reverse=True
    )
    (first, code), (second, _other) = counts[0], counts[1]
    if first < _SHARE * len(words) or first < _AHEAD * second or code in _NEVER_ANSWERED:
        return None
    return code


def languages_said(files: Iterable[Path]) -> tuple[str, ...]:
    """The languages the files of one subtitle hold.

    Args:
        files: Its files: one, or an ``idx`` and its ``sub``.

    Returns:
        Their codes: several for an index that holds several, none when nothing tells.
    """
    texts = {file.suffix.lower(): _text(file) for file in files}
    if (index := texts.get(".idx")) is not None:
        codes = (language_code(one) for one in _INDEX_LANGUAGE.findall(index))
        return tuple(dict.fromkeys(code for code in codes if code is not None))
    code = next((code for code in map(_language_of, texts.values()) if code is not None), None)
    return () if code is None else (code,)
