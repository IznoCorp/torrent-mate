"""The TVDB genre table every installation was seeded with, misnumbered: what is shown, applied and saved is one."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.configuration.files import load_files
from personalscraper.conf.loader import load_config_dir, load_json5_file
from tests.unit.app.configuration.test_save import Rig, env_path, rig, writer

__all__ = ["env_path", "rig", "writer"]

_SEEDED = """    tvdb: {
      "27": "anime",              // Anime
      "17": "tv_shows_animation", // Animation
      "3": "tv_shows_documentary", // Documentary
      "8": "tv_programs",          // Reality
      "10": "tv_programs",         // Talk
      "11": "tv_programs",         // News
    },
"""
_RIGHT = {
    "27": "anime",
    "17": "tv_shows_animation",
    "13": "tv_shows_documentary",
    "3": "tv_programs",
    "4": "tv_programs",
    "8": "tv_programs",
    "23": "tv_programs",
    "36": "tv_programs",
}
#: The table ``config.example/`` holds today: « anime » and the animated series are one there.
_EXAMPLE = {**_RIGHT, "27": "tv_shows_animation"}

_ADDED_BY_A_SYNC = '"13": "tv_shows_documentary", "4": "tv_programs", "23": "tv_programs", "36": "tv_programs",'


def _seed(config_dir: Path, *edits: tuple[str, str]) -> None:
    """Give the directory the table it was seeded with.

    Args:
        config_dir: The configuration directory.
        *edits: What a person changed in it since, each text and its replacement.
    """
    path = config_dir / "categories.json5"
    text = path.read_text(encoding="utf-8")
    start = text.index("    tvdb: {")
    end = text.index("    },\n", start) + len("    },\n")
    seeded = _SEEDED
    for before, after in edits:
        assert before in seeded
        seeded = seeded.replace(before, after)
    path.write_text(text[:start] + seeded + text[end:], encoding="utf-8")


def _shown(config_dir: Path) -> dict[str, Any]:
    """Read the table as the settings screen does.

    Args:
        config_dir: The configuration directory.

    Returns:
        The table.
    """
    return dict(load_files(config_dir)["categories"].values["genre_mapping"]["tvdb"])


def _applied(config_dir: Path) -> dict[str, str]:
    """Read the table as the application applies it.

    Args:
        config_dir: The configuration directory.

    Returns:
        The table, in its order.
    """
    return {str(genre): category for genre, category in load_config_dir(config_dir).genre_mapping.tvdb.items()}


@pytest.mark.parametrize(
    ("edit", "right"),
    [
        (None, _RIGHT),
        (('"27": "anime"', '"27": "tv_shows"'), {**_RIGHT, "27": "tv_shows"}),
        (('"3": "tv_shows_documentary"', '"3": "tv_shows"'), {**_RIGHT, "3": "tv_shows"}),
        (('"10": "tv_programs"', '"10": "tv_shows"'), {**_RIGHT, "10": "tv_shows"}),
        (('      "17": "tv_shows_animation", // Animation\n', ""), {k: v for k, v in _RIGHT.items() if k != "17"}),
        (('"11": "tv_programs",', '"11": "tv_programs", "28": "tv_shows",'), {**_RIGHT, "28": "tv_shows"}),
        # ``config sync`` adds the right lines beside the wrong ones, which it leaves.
        (('"11": "tv_programs",', f'"11": "tv_programs", {_ADDED_BY_A_SYNC}'), _RIGHT),
    ],
    ids=["as-seeded", "anime-edited", "3-edited", "10-edited", "a-line-removed", "a-line-added", "synced"],
)
def test_the_seeded_table_is_shown_as_it_applies(
    config_dir: Path, edit: tuple[str, str] | None, right: dict[str, str]
) -> None:
    """Untouched or edited on one line, it is read as the right one, what a person changed kept."""
    _seed(config_dir, *([edit] if edit else []))

    assert _shown(config_dir) == right
    assert list(_applied(config_dir).items()) == list(_shown(config_dir).items())


@pytest.mark.parametrize("whole", [False, True], ids=["one-line", "the-table-a-stale-page-holds"])
def test_a_save_writes_the_table_that_applies(
    rig: Rig, writer: Actor, actor_with: Callable[..., Actor], whole: bool
) -> None:
    """One line edited puts no wrong id in force: the file then holds what was shown and what applies."""
    _seed(rig.config_dir)
    stale = {"27": "tv_shows", "17": "tv_shows_animation", "3": "tv_shows_documentary"}
    edit: dict[str, Any] = (
        {"genre_mapping.tvdb": {**stale, "8": "tv_programs", "10": "tv_programs", "11": "tv_programs"}}
        if whole
        else {"genre_mapping.tvdb.27": "tv_shows"}
    )

    rig.save.update(writer, "categories", edit, rig.digest("categories"))

    written = (rig.config_dir / "categories.json5").read_text(encoding="utf-8")
    table = written[written.index("tvdb: {") :]
    table = table[: table.index("}")]
    assert '"13"' in table and '"10"' not in table and '"11"' not in table
    assert _shown(rig.config_dir) == {**_RIGHT, "27": "tv_shows"}
    assert list(_applied(rig.config_dir).items()) == list(_shown(rig.config_dir).items())


def test_family_and_fantasy_chosen_beside_documentary_are_kept(config_dir: Path) -> None:
    """A person may file both of them as TV programs: their table is no seeded one."""
    path = config_dir / "categories.json5"
    text = path.read_text(encoding="utf-8")
    line = '"13": "tv_shows_documentary",'
    path.write_text(text.replace(line, f'{line} "10": "tv_programs", "11": "tv_programs",'), encoding="utf-8")

    assert _shown(config_dir) == {**_EXAMPLE, "10": "tv_programs", "11": "tv_programs"} == _applied(config_dir)


def test_a_table_of_ones_own_is_read_as_written(config_dir: Path) -> None:
    """A right table where one genre is filed elsewhere by choice is no seeded one."""
    path = config_dir / "categories.json5"
    text = path.read_text(encoding="utf-8").replace('"13": "tv_shows_documentary",', '"10": "tv_programs",')
    path.write_text(text, encoding="utf-8")

    own = {**{k: v for k, v in _EXAMPLE.items() if k != "13"}, "10": "tv_programs"}
    assert _shown(config_dir) == own == load_json5_file(path)["genre_mapping"]["tvdb"]
