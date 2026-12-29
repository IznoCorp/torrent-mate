"""The language of a subtitle, read in the file when its name says nothing.

An ``idx`` writes it down. A text is told by its script, or by the small words of its language: it must hold many, and
clearly more of those a neighbour does not have than of the neighbour's own (Czech and Slovak, Danish and Norwegian). A
text too short, or without that margin, tells none. Images (``sup``, a ``sub`` alone) never do.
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

#: What is read of a text: its first minutes, enough to tell its language.
_READ: Final = 65_536
#: What is read of an index, which says a language at the head of each of its parts: one that is longer says none.
_READ_INDEX: Final = 8_388_608
_INDEX_LANGUAGE: Final = re.compile(r"^id:[ \t]*([A-Za-z]{2,3})\b", re.MULTILINE)
#: What is no speech: a tag, an override, the nine fields before a line of ``ass``. A mark never closed is read up to
#: the next one alone, so that a file of them is read once.
_MARKUP: Final = re.compile(r"<[^<>]*>|\{[^{}]*\}|^Dialogue:(?:[^,\n]*,){9}", re.MULTILINE)
_WORD: Final = re.compile(r"[^\W\d_]+")

#: The small words of each language, without their accents, which a text often lacks.
_SMALL_WORDS: Final[dict[str, frozenset[str]]] = {
    code: frozenset(words.split())
    for code, words in {
        "en": "the and you that this what not is are was have with they your for of to it he "
        "she we do don my did me in on be there who how why",  # french-ok: word list
        "fr": "le la les des est que qui pas je tu vous nous il elle ne une dans pour avec ce "
        "et de un en mais sur ils sont moi toi",  # french-ok: word list
        "es": "el la los las que no es una un por para con pero lo esta yo tu me te se de en "
        "y mi del como muy eso esto donde cuando porque sus ha he al",  # french-ok: word list
        "pt": "o a os as que nao e um uma para com mas de eu voce esta isso me do da em por "
        "ele ela no na dos das ao foi muito tem se porque eles sao minha meu",  # french-ok: word list
        "it": "il la che non e un una per con sono ma di lo gli mi ti si ho hai questo cosa "
        "del della nella sei io tu perche molto anche ci come stato",  # french-ok: word list
        "ca": "el la els les que no es una un per amb pero de en i aixo jo aquest aquesta hem "
        "molt perque mes ell ho aqui tu meu dels",  # french-ok: word list
        "gl": "o a os as que non un unha para con pero de eu iso me do da en por el ela na "
        "moi porque eles ti temos estan esta mais",  # french-ok: word list
        "de": "der die das ist nicht ich du sie wir und ein eine mit was fur auf es haben war "
        "sind den dem er in zu aber wie mir mich hier von wenn",  # french-ok: word list
        "nl": "de het een en is niet ik je dat van wat we zijn hij met voor heb maar er op ze "
        "aan in te was dit die hier nu ook naar",  # french-ok: word list
        "da": "og det er ikke jeg du en et pa til som med af den har hvad vi for der skal mig han "
        "de sa at var kan dig ud nu men os hvor hvorfor noget fra være blev vil",  # french-ok: word list
        "no": "og det er ikke jeg du en et pa til med av den har hva vi for som skal meg han "
        "de sa at var kan deg ut na men oss hvor hvorfor noe fra være ble vil",  # french-ok: word list
        "sv": "och det ar inte jag du en ett pa till med av den har vad vi for som ska mig "
        "att han de sa var kan dig ut nu men oss dar varfor nagot fran vara blev vill",  # french-ok: word list
        "is": "og það ekki eg þu er a i að við hann hun en sem þetta til fyrir með hvað af "
        "mer þer var um eru ertu nuna þvi",  # french-ok: word list
        "fi": "on ei ja se etta mina sina han mita en ole mutta oli me tama niin kun nyt olen "
        "ovat minulle miksi he sen minun sinun siita jos",  # french-ok: word list
        "et": "on ei ja see et ma sa ta mida ole aga oli me seda nii kui nuud mulle miks nad "
        "olen minu sinu mis siin kas",  # french-ok: word list
        "pl": "nie to sie na jest ze co jak w z do tak ja ale mnie ty czy tego jestem i on o "
        "mi za po tu byc dla sa",  # french-ok: word list
        "cs": "to je se na ze v co ale jak tak by si uz mi jsem jsi neni jsou jsme byt proc "
        "kdyz nebo pro ten ta jako jeho bych me mam tady ne a do s z ja ty o protoze "
        "musime",  # french-ok: word list
        "sk": "to je sa na ze v co ale ako tak by si uz mi som nie sme byt preco ked alebo "
        "pre ten ta jeho ma mam tu ne a do s z ja ty o su pretoze musime ste bol",  # french-ok: word list
        "sl": "to je se na da v kaj ali kako tako bi si ze mi sem ni so smo biti zakaj ko za "
        "ta njegov me imam tukaj ne in do s z jaz ti o ker pa",  # french-ok: word list
        "hr": "to je se na da u sto ali kako tako bi si vec mi sam nije su smo biti zasto kad "
        "za ta njegov me imam ovdje ne i do s ja ti o jer nisi nisam ovo gdje",  # french-ok: word list
        "sr": "to je se na da u sta ali kako tako bi si vec mi sam nije su smo biti zasto kad "
        "za ta njegov me imam ovde ne i do sa ja ti o jer nisi nisam ovo gde",  # french-ok: word list
        "hu": "a az es nem hogy egy ez is van mit de csak meg te en ha mar itt most vagy volt "
        "azt ezt mi miert kell nekem o vagyok ne",  # french-ok: word list
        "ro": "nu sa si este ca ce o un in de la cu pe eu te ma am ai mai pentru sunt asta "
        "imi dar el ea din tu fost aici",  # french-ok: word list
        "tr": "bir bu ne ve icin ben sen mi degil cok var o da de evet hayir ama beni bana "
        "seni sana neden burada simdi gibi daha onlar bunu",  # french-ok: word list
        "id": "aku kamu tidak ini itu yang dan di ada apa untuk dengan saya kita dia akan ke "
        "dari bisa sudah kau mereka tapi harus",  # french-ok: word list
    }.items()
}
#: The languages above that are there to tell the others apart, and are never answered: a text in one is unknown.
_NEVER_ANSWERED: Final[frozenset[str]] = frozenset({"ca", "gl", "hr", "sr", "sl", "is", "et", "id"})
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
#: The share of a text its language's small words are at the least.
_SHARE: Final = 0.2
#: How many of a text's words its language must have that a neighbour has not, and how many times the neighbour's own.
_OWN: Final = 3
_AHEAD: Final = 3


def _text(path: Path) -> str:
    """The text of a subtitle, without its times nor its styles.

    Args:
        path: The file.

    Returns:
        It; nothing for a file of images, one that cannot be read, or an index too long to be read whole.
    """
    index = path.suffix.lower() == ".idx"
    most = _READ_INDEX if index else _READ
    try:
        with path.open("rb") as file:
            raw = file.read(most)
            if index and file.read(1):
                log.warning("subtitle_index_too_long", filename=path.name)
                return ""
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
            text = raw.decode("utf-8-sig", errors="ignore" if len(raw) == most else "strict")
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
    counts = {code: sum(word in small for word in words) for code, small in _SMALL_WORDS.items()}
    code = max(counts, key=lambda one: counts[one])
    if code in _NEVER_ANSWERED or counts[code] < _SHARE * len(words):
        return None
    return code if all(_is_ahead(words, code, other) for other in _SMALL_WORDS if other != code) else None


def _is_ahead(words: list[str], code: str, other: str) -> bool:
    """Whether a text is clearly in one language rather than in another: the words both have tell nothing.

    Args:
        words: The text's words, folded.
        code: The one.
        other: The other.

    Returns:
        Whether it is.
    """
    own = [word for word in words if word in _SMALL_WORDS[code] - _SMALL_WORDS[other]]
    others = sum(word in _SMALL_WORDS[other] - _SMALL_WORDS[code] for word in words)
    # One word said again and again is one proof.
    return len(set(own)) > 1 and len(own) >= max(_OWN, _AHEAD * others)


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
