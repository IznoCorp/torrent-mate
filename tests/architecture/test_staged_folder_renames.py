"""No staged media folder changes its name without its records following: every rename goes through one place.

``core.folder_renames.rename_folder`` renames and tells, ``merging_folder`` tells what a merge did. A step that renamed
a folder itself left the seeding obligation of its torrent with no library folder, which then read as free to delete.

Every call of the steps that work on the staging, and that can move a path, is scanned. One that is not of those two
fails here until it goes through them, or is listed below with what it moves instead.
"""

from __future__ import annotations

import ast
from pathlib import Path

_PACKAGE_DIR = Path(__file__).parent.parent.parent / "personalscraper"

#: The packages whose code works on the staging.
_STAGING = ("app/tunnels", "enforce", "ingest", "process", "scraper", "sorter", "trailers", "verify")

#: ``path::function`` → what it moves, which is no staged medium's folder, or how its records follow.
_OTHERS: dict[str, str] = {
    "app/tunnels/audio_check.py::put": "to the quarantine, its records closed by _forget",
    "app/tunnels/real_audio.py::_move_inside": "an episode and its files, within its show's folder",
    "app/tunnels/staging.py::_move": "to the quarantine, to another category and back: its callers move the records",
    "enforce/file_sanitizer.py::_sanitize_directory": "files; its folders go through rename_folder",
    "enforce/structure_validator.py::_move_orphan_episodes_to_seasons": "a video into its season",
    "enforce/structure_validator.py::_validate_movie": "a sheet",
    "ingest/ingest.py::copy_verified": "a copy, from beside its place onto it, before the ingest records it",
    "ingest/ingest.py::transfer_torrent": "a download into the staging, which the ingest records",
    "process/bonuses.py::move": "a bonus, within its medium's folder",
    "process/extract.py::_place_landed_members": "the files taken out of an archive",
    "scraper/_extras.py::_put": "a bonus video, into its film's bonus folder",
    "scraper/_film_subtitles.py::_move_together": "a film's subtitle",
    "scraper/_film_subtitles.py::give_back": "a filed film's folder, video and subtitles, back under their names",
    "scraper/_root_videos.py::rename_video": "a video",
    "scraper/episode_manager.py::_cleanup_orphan_episode_siblings": "a file beside an episode",
    "scraper/episode_manager.py::_rename_subtitles": "a subtitle",
    "scraper/episode_manager.py::rename_episodes": "a video into its season",
    "scraper/existing_validator.py::_put_back": "a video",
    "scraper/existing_validator.py::_replace": "a video",
    "scraper/existing_validator_repair.py::_dedup_and_move_root_episode": "a video into its season",
    "scraper/rename_service.py::_merge_dirs": "the merge itself: its callers are the ones within merging_folder",
    "scraper/rename_service.py::_move_into": "the rename itself, handed to rename_folder",
    "scraper/rename_service.py::_rename_dir_case_safe": "the rename itself, handed to rename_folder",
    "scraper/rename_service.py::rename_filed": "a library folder: its records follow in its own transaction",
    "sorter/sorter.py::_place_item": "an item into its category, whose records the sort moves",
    "sorter/sorter.py::_replace": "idem",
    "verify/checks/ntfs.py::fix": "files",
}


def _moves(node: ast.AST) -> bool:
    """Tell whether a node may move a path.

    Args:
        node: The node.

    Returns:
        Whether it is ``x.rename(...)``, ``os.renames``, ``shutil.move`` or a ``replace`` of paths, or a merge.
    """
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id in {"_merge_dirs", "_rename_dir_case_safe"}
    if not isinstance(node.func, ast.Attribute):
        return False
    name, owner = node.func.attr, ast.unparse(node.func.value)
    if name in {"rename", "renames"}:
        return True
    if name == "move":
        return owner.endswith("shutil")
    # ``str.replace`` takes two arguments and ``dataclasses.replace`` is a name: one argument is a path's.
    return name == "replace" and (owner == "os" or (len(node.args) == 1 and not node.keywords))


def _within_a_merge(function: ast.AST) -> set[int]:
    """Name the nodes a function runs within ``merging_folder``.

    Args:
        function: The function.

    Returns:
        Their identities.
    """
    return {
        id(inner)
        for node in ast.walk(function)
        if isinstance(node, ast.With)
        and any(ast.unparse(item.context_expr).startswith("merging_folder(") for item in node.items)
        for inner in ast.walk(node)
    }


def _movers() -> set[str]:
    """List the functions of the staging's steps that move a path themselves.

    Returns:
        ``path::function``, by the innermost function.
    """
    found: set[str] = set()
    for package in _STAGING:
        for path in sorted((_PACKAGE_DIR / package).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            owner: dict[int, str] = {}
            merged: set[int] = set()
            for function in ast.walk(tree):  # breadth first: an inner function is met after the outer, and wins
                if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    owner |= {id(node): function.name for node in ast.walk(function)}
                    merged |= _within_a_merge(function)
            found |= {
                f"{path.relative_to(_PACKAGE_DIR).as_posix()}::{owner.get(id(node), '<module>')}"
                for node in ast.walk(tree)
                if _moves(node) and id(node) not in merged
            }
    return found


def test_every_rename_of_a_staged_folder_goes_through_the_one_place() -> None:
    """A mover is listed with what it moves, or renames by ``rename_folder``."""
    unlisted = sorted(_movers() - set(_OTHERS))

    assert unlisted == [], f"use rename_folder or merging_folder (core.folder_renames) for a media folder: {unlisted}"


def test_every_listed_mover_still_moves() -> None:
    """A function that moves nothing any more leaves the list."""
    assert sorted(set(_OTHERS) - _movers()) == []


def test_an_application_context_brings_the_listener() -> None:
    """The one place it is set for a process: whoever builds a context has its renames followed."""
    composition = (_PACKAGE_DIR / "app/composition.py").read_text(encoding="utf-8")
    builder = next(
        node
        for node in ast.walk(ast.parse(composition))
        if isinstance(node, ast.FunctionDef) and node.name == "build_app_context"
    )

    assert "follow_every_rename(RecordsOfTheProcess(" in ast.unparse(builder)
