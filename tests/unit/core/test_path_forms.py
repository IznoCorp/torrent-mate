"""The guards' one spelling of a path: Unicode form and letter case never tell two paths apart (row 879)."""

from __future__ import annotations

import errno
import unicodedata
from pathlib import Path

import pytest

from personalscraper.core import path_forms
from personalscraper.core.path_forms import exists_in_any_form, fold_text, is_same_or_under, path_key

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


def test_a_path_present_as_spelt_exists(tmp_path: Path) -> None:
    """The first stat answers: a folder created composed and asked composed exists."""
    (tmp_path / TITLE_NFC).mkdir()

    assert exists_in_any_form(tmp_path / TITLE_NFC)


def test_a_path_absent_under_every_spelling_does_not_exist(tmp_path: Path) -> None:
    """No entry folds to the missing component: absent, in either form."""
    (tmp_path / "other").mkdir()

    assert not exists_in_any_form(tmp_path / TITLE_NFC / "movie.mkv")
    assert not exists_in_any_form(tmp_path / TITLE_NFD / "movie.mkv")


def test_a_file_taken_for_a_folder_is_absent(tmp_path: Path) -> None:
    """ENOTDIR, a file met where a folder is named, means absent."""
    (tmp_path / "movie.mkv").write_text("x")

    assert not exists_in_any_form(tmp_path / "movie.mkv" / "inside")


def test_the_other_spelling_is_found_through_the_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the stat of the asked spelling misses (a byte-exact disk), the parent's listing holds the other."""
    (tmp_path / TITLE_NFC).mkdir()
    real_stat = path_forms._stat

    def _exact(path: str) -> None:
        if TITLE_NFD in path:
            raise FileNotFoundError(errno.ENOENT, "byte-exact disk", path)
        real_stat(path)

    monkeypatch.setattr(path_forms, "_stat", _exact)

    assert exists_in_any_form(tmp_path / TITLE_NFD)


def test_a_stat_error_other_than_absent_propagates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """EACCES is unknown, never absent: the caller gets the error."""

    def _refused(path: str) -> None:
        raise PermissionError(errno.EACCES, "refused", path)

    monkeypatch.setattr(path_forms, "_stat", _refused)

    with pytest.raises(PermissionError):
        exists_in_any_form(tmp_path / TITLE_NFC)


def test_a_byte_exact_disk_holding_both_forms_is_walked_through_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The asked spelling's folder is there but lacks the file, its sibling of the other form holds it: found.

    The disk is simulated byte-exact (this machine folds the two names into one folder): the walk follows
    the component as spelt AND every sibling of the same fold, never the first match alone.
    """
    tree = {
        str(tmp_path): [TITLE_NFC, TITLE_NFD],
        str(tmp_path / TITLE_NFC): [],
        str(tmp_path / TITLE_NFD): ["movie.mkv"],
        str(tmp_path / TITLE_NFD / "movie.mkv"): None,
    }

    def _exact_stat(path: str) -> None:
        if path not in tree and not str(tmp_path).startswith(path):
            raise FileNotFoundError(errno.ENOENT, "byte-exact disk", path)

    def _exact_listdir(path: str) -> list[str]:
        listed = tree.get(path)
        if listed is None:
            raise FileNotFoundError(errno.ENOENT, "byte-exact disk", path)
        return listed

    monkeypatch.setattr(path_forms, "_stat", _exact_stat)
    monkeypatch.setattr(path_forms, "_listdir", _exact_listdir)

    assert exists_in_any_form(tmp_path / TITLE_NFC / "movie.mkv")


def test_a_child_found_as_spelt_whose_parent_will_not_list_is_still_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder is there as spelt, its parent refuses its listing (EACCES): the walk goes on, nothing raised.

    The file is asked composed and listed decomposed, so the walk runs component by component; every
    folder above it answers its stat but refuses its listing, save the one holding the file.
    """
    folder = tmp_path / TITLE_NFC
    listed = f"{TITLE_NFD}.mkv"
    there = {str(folder / listed), str(folder), *(str(one) for one in folder.parents)}

    def _exact_stat(path: str) -> None:
        if path not in there:
            raise FileNotFoundError(errno.ENOENT, "byte-exact disk", path)

    def _refused(path: str) -> list[str]:
        if path == str(folder):
            return [listed]
        raise PermissionError(errno.EACCES, "listing refused", path)

    monkeypatch.setattr(path_forms, "_stat", _exact_stat)
    monkeypatch.setattr(path_forms, "_listdir", _refused)

    assert exists_in_any_form(folder / f"{TITLE_NFC}.mkv")
