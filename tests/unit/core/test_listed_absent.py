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


#: (the name the folder lists, the name asked for, whether they are one name)
_PAIRS = [
    pytest.param("Été.mkv", unicodedata.normalize("NFD", "Été.mkv"), True, id="nfc-nfd"),
    pytest.param("Movie.MKV", "movie.mkv", True, id="case"),
    pytest.param("Straße.mkv", "STRASSE.mkv", True, id="sharp-s"),
    pytest.param("ﬁlm.mkv", "film.mkv", True, id="ligature"),
    pytest.param("İstanbul.mkv", "i̇stanbul.mkv", True, id="dotted-capital-i"),
    pytest.param("ıstanbul.mkv", "istanbul.mkv", False, id="dotless-i"),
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
