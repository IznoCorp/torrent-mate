"""The absence reading's spelling is the guards' one fold (row 885), and gives the answers it gave."""

from __future__ import annotations

import errno
import unicodedata
from pathlib import Path

import pytest

from personalscraper.core import listed_absent as module
from personalscraper.core.listed_absent import absence, listed_absent


def _former_spelling(name: str) -> str:
    """The rule ``listed_absent`` compared names by before row 885: NFC, then casefold.

    Args:
        name: A file name.

    Returns:
        Its former key.
    """
    return unicodedata.normalize("NFC", name).casefold()


def _letter(name: str) -> str:
    """One character by its Unicode name, so the test's sources stay ASCII.

    Args:
        name: The character's Unicode name.

    Returns:
        The character.
    """
    return unicodedata.lookup(name)


_E_ACUTE = _letter("LATIN CAPITAL LETTER E WITH ACUTE")
_SHARP_S = _letter("LATIN SMALL LETTER SHARP S")
_FI = _letter("LATIN SMALL LIGATURE FI")
_DOTTED_I = _letter("LATIN CAPITAL LETTER I WITH DOT ABOVE")
_DOT_ABOVE = _letter("COMBINING DOT ABOVE")
_DOTLESS_I = _letter("LATIN SMALL LETTER DOTLESS I")
_SUMMER = f"{_E_ACUTE}t{_E_ACUTE.lower()}.mkv"

#: (the name the folder lists, the name asked for, whether they are one name)
_PAIRS = [
    pytest.param(_SUMMER, unicodedata.normalize("NFD", _SUMMER), True, id="nfc-nfd"),
    pytest.param("Movie.MKV", "movie.mkv", True, id="case"),
    pytest.param(f"Stra{_SHARP_S}e.mkv", "STRASSE.mkv", True, id="sharp-s"),
    pytest.param(f"{_FI}lm.mkv", "film.mkv", True, id="ligature"),
    pytest.param(f"{_DOTTED_I}stanbul.mkv", f"i{_DOT_ABOVE}stanbul.mkv", True, id="dotted-capital-i"),
    pytest.param(f"{_DOTLESS_I}stanbul.mkv", "istanbul.mkv", False, id="dotless-i"),
    pytest.param("Other.mkv", "movie.mkv", False, id="another-name"),
]


@pytest.mark.parametrize(("listed", "asked", "same"), _PAIRS)
def test_the_fold_answers_as_the_former_spelling_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, listed: str, asked: str, same: bool
) -> None:
    """Both rules read the pair alike, and the folder listing *listed* reads *asked* present exactly then."""
    monkeypatch.setattr(module.os, "listdir", lambda path: [listed])

    assert (_former_spelling(listed) == _former_spelling(asked)) is same
    assert listed_absent(tmp_path / "Folder" / asked, tmp_path) is not same


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO], ids=["refused", "io-error"])
def test_a_listing_that_fails_reads_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    """A folder whose listing fails with another error than « no such file » answers neither gone nor there."""

    def failing(path: object) -> list[str]:
        raise OSError(code, "listing failed", str(path))

    monkeypatch.setattr(module.os, "listdir", failing)

    assert (
        absence(tmp_path / "Folder" / "movie.mkv", tmp_path),
        listed_absent(tmp_path / "Folder" / "movie.mkv", tmp_path),
    ) == (None, False)
