"""The guards' one spelling of a path: Unicode form and letter case never tell two paths apart (row 879)."""

from __future__ import annotations

import unicodedata
from pathlib import Path

from personalscraper.core.path_forms import fold_text, is_same_or_under, path_key

#: An invented accented title, composed (one code point per accented letter).
TITLE_NFC = unicodedata.normalize("NFC", "\u00c9t\u00e9 Br\u00fbl\u00e9 (2031)")
#: The same title decomposed, as an HFS+ disk lists it.
TITLE_NFD = unicodedata.normalize("NFD", TITLE_NFC)


def test_the_two_unicode_forms_of_one_path_share_their_key() -> None:
    """Composed and decomposed spellings differ in bytes, not in key."""
    assert TITLE_NFC != TITLE_NFD
    assert path_key(f"/disk/films/{TITLE_NFC}") == path_key(f"/disk/films/{TITLE_NFD}")


def test_a_path_mixing_both_forms_shares_the_key_of_either() -> None:
    """A root typed composed and a folder listed decomposed: one path, whichever way it is spelt."""
    root_nfc = unicodedata.normalize("NFC", "/disk/m\u00e9dias")
    mixed = f"{root_nfc}/{TITLE_NFD}"

    assert path_key(mixed) == path_key(unicodedata.normalize("NFC", mixed))
    assert path_key(mixed) == path_key(unicodedata.normalize("NFD", mixed))


def test_letter_case_does_not_tell_two_paths_apart() -> None:
    """The library's disks are case-insensitive, so are the guards."""
    assert path_key(f"/disk/films/{TITLE_NFC}") == path_key(f"/DISK/Films/{TITLE_NFC.upper()}")


def test_dots_are_collapsed_and_a_path_object_reads_as_its_text() -> None:
    """``.`` and ``..`` collapse; a :class:`Path` and its string share a key."""
    assert path_key("/disk/./films/../films/x") == path_key(Path("/disk/films/x"))


def test_a_file_under_an_accented_folder_is_under_it_in_any_form() -> None:
    """The row's file below the folder spelt one way, the folder asked the other way."""
    assert is_same_or_under(f"/disk/films/{TITLE_NFC}/movie.mkv", f"/disk/films/{TITLE_NFD}")
    assert is_same_or_under(f"/disk/films/{TITLE_NFD}/movie.mkv", f"/disk/films/{TITLE_NFC}")
    assert is_same_or_under(f"/disk/films/{TITLE_NFD}", f"/disk/films/{TITLE_NFC}")


def test_a_folder_sharing_the_accented_prefix_is_not_under_it() -> None:
    """Whole components: the title followed by more letters is another folder."""
    assert not is_same_or_under(f"/disk/films/{TITLE_NFC}-bis/movie.mkv", f"/disk/films/{TITLE_NFD}")
    assert not is_same_or_under(f"/disk/films/{TITLE_NFC}s", f"/disk/films/{TITLE_NFD}")
    assert not is_same_or_under("/disk/films", f"/disk/films/{TITLE_NFD}")


def test_the_fold_answers_a_composed_text_even_when_case_folding_decomposes() -> None:
    """U+01F0 folds to "j" and a combining caron: the second composition gives the composed form back."""
    folded = fold_text("/disk/\u01f0")

    assert unicodedata.is_normalized("NFC", folded)
    assert folded == "/disk/\u01f0"
    assert path_key("/disk/J\u030c") == path_key("/disk/\u01f0")


def test_a_relative_path_is_read_from_the_working_directory() -> None:
    """The key is absolute, as the library folder lock's always was."""
    assert path_key("films/x") == path_key(Path.cwd() / "films" / "x")
