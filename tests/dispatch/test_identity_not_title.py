"""The dispatch index finds a medium by its identity, never by its title alone (the operator, 2027-01-01).

A film found REPLACES the folder, a show is MERGED into it: a namesake found there destroys files. Invented titles.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from tests._provider_ids import write_id_nfo


def _index(tmp_path: Path) -> MediaIndex:
    """An empty index in the test's folder."""
    return MediaIndex(tmp_path / "library.db", event_bus=EventBus())


def _add(index: MediaIndex, tmp_path: Path, disk: str, name: str, kind: str, provider_id: str) -> Path:
    """File a medium of *kind* on a disk, with its id."""
    folder = write_id_nfo(tmp_path / disk / kind / name, kind, provider_id)
    index.add(IndexEntry(name, disk, "movies" if kind == "movie" else "tv_shows", str(folder), _media(kind)))
    return folder


def _media(kind: str) -> str:
    """The dispatch's word for a kind."""
    return "movie" if kind == "movie" else "tvshow"


def _staged(tmp_path: Path, name: str, kind: str, provider_id: str) -> Path:
    """A staged folder with its id."""
    return write_id_nfo(tmp_path / "staging" / name, kind, provider_id)


def test_a_folder_without_a_year_is_not_another_years_film(tmp_path: Path) -> None:
    """A staged folder that says no year found the film of the same title, whatever its year."""
    index = _index(tmp_path)
    _add(index, tmp_path, "a", "Amber Tide (2021)", "movie", "11")

    staged = _staged(tmp_path, "Amber Tide", "movie", "22")

    assert index.find("Amber Tide", "movie", media_dir=staged) is None


def test_a_film_of_one_title_and_year_under_another_id_is_not_found(tmp_path: Path) -> None:
    """Two films of one title and one year: the id tells them apart, not the spelling of their folders."""
    index = _index(tmp_path)
    _add(index, tmp_path, "a", "Amber Tide! (2001)", "movie", "11")

    staged = _staged(tmp_path, "Amber Tide (2001)", "movie", "22")

    assert index.find("Amber Tide (2001)", "movie", media_dir=staged) is None


def test_a_remake_a_year_apart_is_not_found_by_its_title(tmp_path: Path) -> None:
    """A fuzzy title with years one apart was a yes; without a common provider it is not known."""
    index = _index(tmp_path)
    _add(index, tmp_path, "a", "Amber Tide (2000)", "movie", "11")

    assert index.find("Amber Tide (2001)", "movie") is None


def test_the_id_finds_it_whatever_the_title(tmp_path: Path) -> None:
    """The same id is the same medium under another title and folder."""
    index = _index(tmp_path)
    folder = _add(index, tmp_path, "a", "La Marée d'ambre (2001)", "movie", "11")

    found = index.find("Amber Tide (2001)", "movie", media_dir=_staged(tmp_path, "Amber Tide (2001)", "movie", "11"))

    assert found is not None
    assert found.path == str(folder)


def test_two_alike_folders_are_not_known(tmp_path: Path) -> None:
    """Title and year agree with two rows and no id tells: neither is the one."""
    index = _index(tmp_path)
    _add(index, tmp_path, "a", "Amber Tide (2001)", "movie", "11")
    _add(index, tmp_path, "b", "Amber-Tide (2001)", "movie", "22")

    assert index.find("Amber Tide! (2001)", "movie") is None


def test_adding_a_namesake_never_takes_anothers_row(tmp_path: Path) -> None:
    """Filing a show of a title the index holds rewrote that show's row with the new folder."""
    index = _index(tmp_path)
    old = _add(index, tmp_path, "a", "Amber Tide", "show", "11")
    new = _add(index, tmp_path, "b", "Amber Tide", "show", "22")

    assert index.count == 2
    for folder, provider_id in ((old, "11"), (new, "22")):
        staged = _staged(tmp_path / provider_id, "Amber Tide", "show", provider_id)
        found = index.find("Amber Tide", "tvshow", media_dir=staged)
        assert found is not None
        assert found.path == str(folder)


def test_a_film_and_a_show_of_one_title_stay_two(tmp_path: Path) -> None:
    """The kind is part of the identity."""
    index = _index(tmp_path)
    _add(index, tmp_path, "a", "Amber Tide (2001)", "show", "11")

    assert index.find("Amber Tide (2001)", "movie") is None
