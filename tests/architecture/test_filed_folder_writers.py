"""Every act that changes the files of a filed medium's folder has the index told of it.

48 images of episodes waited for the weekly scan: the act that brought them told Plex, and not the index. An act on a
filed folder takes that folder's lock, or is a rescrape, which runs alone: the table names every function that begins
one, and what tells the index of it. One added later without its line fails here, and so does a line whose function no
longer makes the call it names.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import textwrap
from functools import reduce
from pathlib import Path
from typing import Final

import pytest

_PACKAGE: Final = Path(__file__).parents[2] / "personalscraper"

#: What an act on a filed folder begins with, everywhere.
_BEGINS: Final = frozenset({"library_folder_lock", "library_folders_lock", "rescrape_library"})

#: The functions of a module that take the lock for its others: theirs is the line, not the taker's.
_TAKERS: Final[dict[str, frozenset[str]]] = {
    "app/library/deleting.py": frozenset({"_hold"}),
    "app/library/episode_correction.py": frozenset({"_hold"}),
    "app/owed/work.py": frozenset({"_holding", "_held_for"}),
    "app/tunnels/kernels.py": frozenset({"_library_held", "_correcting"}),
    "app/tunnels/quarantine.py": frozenset({"_held"}),
    "dispatch/_item.py": frozenset({"hold_folder"}),
    "trailers/vertical.py": frozenset({"_held"}),
}

type _Told = tuple[str, str]
"""The function that has the index told, and the call it makes."""

_TUNNELS: Final = "personalscraper.app.tunnels"
_DELETION: Final = "personalscraper.app.library.deleting:LibraryDeletion"
_CORRECTION: Final = "personalscraper.app.library.episode_correction:EpisodeCorrections"

#: A filing, which owes the index its folder from before its copy (``owing_filings``).
_FILED: Final[tuple[_Told, ...]] = (
    (f"{_TUNNELS}.kernels:EngineKernels._file", "settle_filing"),
    ("personalscraper.pipeline_steps:DispatchStep._dispatch", "settle_filing"),
    ("personalscraper.commands.pipeline:dispatch", "settle_filing"),
)
#: Images, a trailer, posters under the name Plex finds: the job owes each folder the pass changed.
_OBTAINED: Final[tuple[_Told, ...]] = (("personalscraper.app.jobs.owed_retry:run", "owe_written"),)

_WRITERS: Final[dict[str, tuple[_Told, ...]]] = {
    "dispatch/_item.py::_dispatch_item": _FILED,
    "dispatch/_item.py::_dispatch_item_holding": _FILED,
    "dispatch/_item.py::_hold_destination": _FILED,
    # HOLDS the destination disk's dispatch lock then its library folder's, taken by ``_hold_destination`` in the
    # order of every filing, from before the library is read again until the staged files are gone and the journey's
    # folder is saved: no copy in between, removals only. Both are let go by ``_dispatch_item``'s stack.
    "dispatch/_item.py::_finish_cut_filing": _FILED,
    # HOLDS the library folder's lock alone, one record at a time, for the renames that end its commit and the removal
    # of its backup: no copy. Taken before its caller takes any disk's or folder's lock, waited for by the medium's own
    # journey only, so no two locks are ever crossed. The record's own lock is never waited for.
    # A cut filing brought to its end by whoever comes first: its journey's dispatch then owes the index its folder, as
    # one that copies does. The filing that was cut had owed it too, before its copy.
    "dispatch/commit_record.py::settle_cut_filings": (
        ("personalscraper.dispatch._item:_finish_cut_filing", "announce_filing_begins"),
        *_FILED,
    ),
    "app/owed/work.py::OwedWork._owing_the_word": _OBTAINED,
    "app/owed/work.py::OwedWork._try": _OBTAINED,
    "app/owed/work.py::OwedWork.run": _OBTAINED,
    # « Rendre au dossier », and the end of one cut short.
    "app/tunnels/quarantine.py::Quarantine.give_back": (
        (f"{_TUNNELS}.quarantine:Quarantine.give_back", "owe_written"),
    ),
    "app/tunnels/quarantine.py::Quarantine._exchange_ended": (
        (f"{_TUNNELS}.quarantine:Quarantine._exchange_ended", "owe_written"),
    ),
    "app/supervisor/execution.py::rescrape_item": (
        ("personalscraper.app.supervisor.execution:rescrape_item", "owe_written"),
    ),
    "commands/library/analyze.py::_rescrape": (("personalscraper.commands.library.analyze:_rescrape", "owe_written"),),
    "maintenance/subtitle_names.py::name_filed_subtitles": (
        ("personalscraper.commands.library.name_subtitles:library_name_subtitles", "owe_written"),
    ),
    **{
        f"maintenance/nfo_language.py::{act}": (
            ("personalscraper.commands.library.fix_nfo_language:_follower", "owe_written"),
        )
        for act in ("repair_nfo_language", "undo_nfo_language")
    },
    # A correction: its scrape, one that broke off, and a folder whose renaming a kill cut short.
    "app/tunnels/kernels.py::EngineKernels._scraped": (
        (f"{_TUNNELS}.kernels:EngineKernels.scrape", "refresh_corrected"),
        (f"{_TUNNELS}.kernels:EngineKernels._told_as_it_is", "owe_corrected"),
    ),
    "app/tunnels/kernels.py::EngineKernels._cut_short": (
        (f"{_TUNNELS}.kernels:EngineKernels._cut_short", "refresh_corrected"),
    ),
    # An episode's files renamed: their rows follow.
    "app/library/episode_correction.py::EpisodeCorrections.correct": ((f"{_CORRECTION}._carry_out", "follow_moves"),),
    "app/library/episode_correction.py::EpisodeCorrections.undo": ((f"{_CORRECTION}._carry_out", "follow_moves"),),
    # A correction that stopped, settled or closed: the files' rows follow, and the folder it had made is read again.
    "app/library/episode_correction.py::EpisodeCorrections._settled": (
        (f"{_CORRECTION}._settled", "follow_moves"),
        (f"{_CORRECTION}._settled", "_read_folder"),
    ),
    "app/library/episode_correction.py::EpisodeCorrections.dismiss": (
        (f"{_CORRECTION}._follow_where_left", "follow_moves"),
        (f"{_CORRECTION}.dismiss", "_read_folder"),
    ),
    # A folder moved to another category of its disk: its rows follow, in the same step.
    "app/library/refiling.py::Refiling._hold": (
        ("personalscraper.app.library.refiling:Refiling._carry_out", "rebase_folder"),
    ),
    # A vertical trailer moved out: the folder is owed a reading.
    "trailers/vertical.py::_remove": (("personalscraper.trailers.vertical:_remove", "owe_written"),),
    # A deletion.
    **{
        f"app/library/deleting.py::LibraryDeletion.{act}": ((f"{_DELETION}.{act}", "_drain_outbox"),)
        for act in ("delete_media", "delete_confirmed", "delete_lesser_copies")
    },
    # One file of an episode held twice: its rows are forgotten with it.
    "app/library/deleting.py::LibraryDeletion.delete_episode_copies": (
        (f"{_DELETION}._delete_episode_files", "forget_copy_files"),
        (f"{_DELETION}._delete_episode_files", "_drain_outbox"),
    ),
}

#: What takes a folder's lock and changes no file of it.
_CHANGES_NO_FILE: Final[dict[str, str]] = {
    "app/tunnels/kernels.py::EngineKernels._staged": "gives a folder back the name the index knows it by",
    "former_files.py::place_held": "the lock of a place kept apart, which is no media folder",
}


def _acts() -> set[str]:
    """Every function that begins an act on a filed folder.

    Returns:
        ``path::function``, the path below the package; those that only take the lock for others left out.
    """
    found: set[str] = set()

    def walk(node: ast.AST, inside: tuple[str, ...], path: str, names: frozenset[str]) -> None:
        """Look under a node.

        Args:
            node: It.
            inside: The classes and functions it is in.
            path: Its module.
            names: What begins an act there.
        """
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                walk(child, (*inside, child.name), path, names)
                continue
            # Read by its name, called or handed over.
            name = child.id if isinstance(child, ast.Name) else child.attr if isinstance(child, ast.Attribute) else None
            if name in names and inside and inside[-1] not in names:
                found.add(f"{path}::{'.'.join(inside)}")
            walk(child, inside, path, names)

    for file in sorted(_PACKAGE.rglob("*.py")):
        path = file.relative_to(_PACKAGE).as_posix()
        walk(ast.parse(file.read_text(encoding="utf-8")), (), path, _BEGINS | _TAKERS.get(path, frozenset()))
    return found


def test_every_act_on_a_filed_folder_says_what_tells_the_index() -> None:
    """An act added later without its line, or a line of an act that is gone."""
    assert _acts() == set(_WRITERS) | set(_CHANGES_NO_FILE)


@pytest.mark.parametrize(("teller", "call"), sorted({told for tellers in _WRITERS.values() for told in tellers}))
def test_what_the_table_names_tells_the_index(teller: str, call: str) -> None:
    """The function named makes the call: a comment that names it is none."""
    module, name = teller.split(":")
    function = reduce(getattr, name.split("."), importlib.import_module(module))
    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    called = {
        getattr(node.func, "id", getattr(node.func, "attr", None))
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }

    assert call in called, f"{teller} calls no {call}"
