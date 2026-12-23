"""A name read only by the spelled-out episode pattern is of unknown coverage, never purged (row 783, v1 twin).

``_covered_episodes`` (``dispatch/_item.py``) is the merge purge's coverage reader
(``purge_episode_conflicts``, ``dispatch/_tv.py``), the v1 twin of v0's ``dispatch/_tv.py``
``_covered_episodes``. « Saison 1 Episode 1 & Episode 2 » is read by the spelled-out pattern as E01 alone,
so a staged ``S01E01`` « covered » it and the purge set it aside, then cleared it: E02 in no copy.
Every tree is real, under ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.dispatch._item import _covered_episodes
from personalscraper.dispatch._tv import purge_episode_conflicts

_SPELLED = "Saison 1 Episode 1 & Episode 2.mkv"  # french-ok: a release's spelled-out episode name


def test_a_spelled_out_name_is_of_unknown_coverage() -> None:
    """The spelled-out pattern reads one episode where the name may hold more: ``None``, not ``(1, 1)``."""
    assert _covered_episodes(_SPELLED) is None
    assert _covered_episodes("S01E01E02 - Pilot.mkv") == ((1, 1), (1, 2))


def test_the_merge_purge_keeps_a_library_file_of_unknown_coverage(tmp_path: Path) -> None:
    """Row 783: a library ``Saison 1 Episode 1 & Episode 2.mkv`` and a staged ``S01E01 - New.mkv``: E02 stays."""
    staged = tmp_path / "staging" / "Show (2020)"
    library = tmp_path / "disk" / "Show (2020)"
    backup = tmp_path / "backup"
    (staged / "Saison 01").mkdir(parents=True)
    (library / "Saison 01").mkdir(parents=True)
    (staged / "Saison 01" / "S01E01 - New.mkv").write_bytes(b"NEW E01")
    spelled = library / "Saison 01" / _SPELLED
    spelled.write_bytes(b"E01 AND E02")

    purge_episode_conflicts(staged, library, backup)

    assert spelled.read_bytes() == b"E01 AND E02"
    assert not backup.exists() or not any(backup.rglob("*.mkv"))
