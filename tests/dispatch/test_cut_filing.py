"""A filing cut at any of its file changes: the library stays whole at every instant, and the medium is filed once.

Expected, written before the repair, for every point where a worker may die:

- just after the cut, every video the library shows under a final name is whole: the former one or the new one;
- once the journey is taken up, the library holds exactly what an uncut filing leaves, compared by digest; no backup,
  stage nor record is left on the disk, the staged medium is gone;
- the medium is said filed once: whatever the number of workers, its notices bear one correlation id;
- the next episode of the show passes, whichever of the two journeys comes first.

The workers are real processes, killed by SIGKILL just before their Nth change (:mod:`tests.dispatch._cut_worker`).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import pickle
import shutil
import signal
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.dispatch_marks import MERGE_BACKUP_NAME
from personalscraper.episode_names import covered_episodes
from tests._provider_ids import write_id_nfo

pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs the rsync binary")

_VIDEOS = (".mkv", ".mp4")
_SHOW, _FILM = "Le Gr\u00e9ement (2019)", "Am\u00e9lie (2001)"


class Case(NamedTuple):
    """A medium to file over a library."""

    category: str
    name: str
    library: dict[str, bytes]
    staged: dict[str, bytes]
    #: What an uncut filing leaves in the library, the NFO that names the medium apart.
    after: dict[str, bytes]
    action: str
    adds: bool


def _video(tag: str) -> bytes:
    """A video, its bytes its own.

    Args:
        tag: What tells it from the others.

    Returns:
        Its bytes.
    """
    return hashlib.sha256(tag.encode()).digest() * 6000


_FILED = {"Saison 01/S01E01 - Un.mkv": _video("one"), "Saison 01/S01E01 - Un.nfo": b"<one/>"}

CASES = {
    "a new film": Case(CID.MOVIES, _FILM, {}, {"film.mkv": _video("new")}, {"film.mkv": _video("new")}, "moved", True),
    "a new show": Case(CID.TV_SHOWS, _SHOW, {}, _FILED, _FILED, "moved", True),
    "a film replaced": Case(
        CID.MOVIES,
        _FILM,
        {"old.mkv": _video("old"), "old-trailer.mp4": _video("trailer")},
        {"film.mkv": _video("new")},
        {"film.mkv": _video("new"), "old-trailer.mp4": _video("trailer")},
        "replaced",
        False,
    ),
    "the next episode": Case(
        CID.TV_SHOWS,
        _SHOW,
        _FILED,
        {"Saison 01/S01E02 - Deux.mkv": _video("two")},
        {**_FILED, "Saison 01/S01E02 - Deux.mkv": _video("two")},
        "merged",
        True,
    ),
    "a season pack": Case(
        CID.TV_SHOWS,
        _SHOW,
        _FILED,
        {f"Saison 02/S02E0{n} - T{n}.mkv": _video(f"s2 {n}") for n in (1, 2, 3)},
        {**_FILED, **{f"Saison 02/S02E0{n} - T{n}.mkv": _video(f"s2 {n}") for n in (1, 2, 3)}},
        "merged",
        True,
    ),
    "an episode whose title changes its case alone": Case(
        CID.TV_SHOWS,
        _SHOW,
        {**_FILED, "Saison 01/S01E02 - DEUX.mkv": _video("old two")},
        {"Saison 01/S01E02 - Deux.mkv": _video("two")},
        {**_FILED, "Saison 01/S01E02 - Deux.mkv": _video("two")},
        "merged",
        False,
    ),
    # What a double replaces is read once, before the copy: a cut one goes on with what was written down.
    "a double for two singles": Case(
        CID.TV_SHOWS,
        _SHOW,
        {**_FILED, "Saison 01/S01E02 - Deux.mkv": _video("two"), "Saison 01/S01E03 - Trois.mkv": _video("three")},
        {"Saison 01/S01E02-E03 - Deux et trois.mkv": _video("two") + _video("three")},
        {**_FILED, "Saison 01/S01E02-E03 - Deux et trois.mkv": _video("two") + _video("three")},
        "merged",
        False,
    ),
    "an episode replaced": Case(
        CID.TV_SHOWS,
        _SHOW,
        {**_FILED, "Saison 01/S01E02 - Two.mkv": _video("old two"), "Saison 01/S01E02 - Two.nfo": b"<old two/>"},
        {
            "Saison 01/S01E01 - Un.mkv": _video("better one"),
            "Saison 01/S01E01 - Un.nfo": b"<one/>",
            "Saison 01/S01E02 - Deux.mkv": _video("two"),
            "Saison 01/S01E02 - Deux.nfo": b"<two/>",
        },
        {
            "Saison 01/S01E01 - Un.mkv": _video("better one"),
            "Saison 01/S01E01 - Un.nfo": b"<one/>",
            "Saison 01/S01E02 - Deux.mkv": _video("two"),
            "Saison 01/S01E02 - Deux.nfo": b"<two/>",
        },
        "merged",
        False,
    ),
}


def _digests(folder: Path) -> dict[str, str]:
    """What a folder holds, the medium's own NFO apart.

    Args:
        folder: The folder.

    Returns:
        The digest of each file, by path.
    """
    return {
        unicodedata.normalize("NFC", str(p.relative_to(folder))): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
        and unicodedata.normalize("NFC", p.name) not in ("tvshow.nfo", "movie.nfo", "Am\u00e9lie.nfo", ".DS_Store")
    }


def _expected(files: dict[str, bytes]) -> dict[str, str]:
    """The digests of a tree as a case writes it.

    Args:
        files: Its files.

    Returns:
        The digest of each.
    """
    return {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}


class World:
    """One library disk, one staging, and the workers that file from the one into the other."""

    def __init__(self, root: Path, disk: Path, config: Config) -> None:
        """Start the workers' parent.

        Args:
            root: The test's folder.
            disk: The library disk.
            config: The configuration, its disk this one.
        """
        self.root, self.disk, self.config = root, disk, config
        self.said = root / "said.jsonl"
        #: The command that takes the disk away, and the one that brings it back.
        self.unmounting: tuple[list[str], list[str]] = ([], [])
        (root / "config").write_bytes(pickle.dumps(config))
        self._workers = subprocess.Popen(
            [sys.executable, "-m", "tests.dispatch._cut_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def close(self) -> None:
        """End the workers' parent."""
        assert self._workers.stdin is not None
        self._workers.stdin.close()
        self._workers.wait(timeout=30)

    def _folder(self, category: str, name: str) -> Path:
        """A medium's library folder.

        Args:
            category: Its category.
            name: Its name.

        Returns:
            The folder.
        """
        return self.disk / self.config.category(category).folder_name / name

    def lay(self, case: Case) -> tuple[Path, Path]:
        """Write a case down anew: its library and its staged medium.

        Args:
            case: The case.

        Returns:
            The staged folder and the library's.
        """
        for old in (self.root / "staging", self.config.paths.data_dir, *self.disk.iterdir()):
            if old.is_dir() and old.name != ".Trashes":
                shutil.rmtree(old, ignore_errors=old.name.startswith("."))
            elif old.name.startswith(".tmp"):
                old.unlink()
        self.config.paths.data_dir.mkdir(parents=True)
        self.said.unlink(missing_ok=True)
        filed = self._folder(case.category, case.name)
        if case.library:
            self.write(filed, case.library, case.category)
        filed.parent.mkdir(exist_ok=True)
        return self.stage(case.category, case.name, case.staged), filed

    def stage(self, category: str, name: str, files: dict[str, bytes], where: str = "one") -> Path:
        """Stage a medium.

        Args:
            category: Its category.
            name: Its name.
            files: Its files.
            where: The staging it goes to.

        Returns:
            Its folder.
        """
        return self.write(self.root / "staging" / where / name, files, category)

    @staticmethod
    def write(folder: Path, files: dict[str, bytes], category: str) -> Path:
        """Write a medium's files, and the NFO that says which it is.

        Args:
            folder: Its folder.
            files: Its files.
            category: Its category.

        Returns:
            The folder.
        """
        for rel, data in files.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(data)
        write_id_nfo(folder, "movie" if category == CID.MOVIES else "show")
        return folder

    def file(
        self,
        source: Path,
        category: str,
        *,
        at: int = 0,
        journey: str = "journey-1",
        rsync: Path | None = None,
        later: dict[str, str] | None = None,
        refused_from: int = 0,
        die_in: str | None = None,
        lose: bool = False,
    ) -> int:
        """Have a worker file a staged medium.

        Args:
            source: The staged medium.
            category: Its category.
            at: The change before which it is killed; ``0`` for none.
            journey: The journey it files for.
            rsync: The folder of the ``rsync`` it runs; ``None`` for the machine's.
            later: The units a later choice holds (``film``, ``1x2``), each with its release.
            refused_from: The rename from which the disk refuses every one; ``0`` for none.
            die_in: The function at whose call it is killed; ``None`` for none.
            lose: Whether the disk is unmounted at that rename, in place of refusing it.

        Returns:
            How it ended: its exit code, or minus the signal.
        """
        order = {
            "config": str(self.root / "config"),
            "source": str(source),
            "category": category,
            "journey": journey,
            "at": at,
            "said": str(self.said),
            "rsync": None if rsync is None else str(rsync),
            "later": later,
            "refused_from": refused_from,
            **({} if die_in is None else {"die_in": die_in}),
            **({} if not lose else {"lose": self.unmounting[0]}),
            "under": [str(self.disk), str(self.root / "staging"), str(self.config.paths.data_dir / "filings")],
        }
        assert self._workers.stdin is not None and self._workers.stdout is not None
        self._workers.stdin.write(json.dumps(order) + "\n")
        self._workers.stdin.flush()
        return int(self._workers.stdout.readline())

    def told(self, key: str) -> list[Any]:
        """What the workers said under a name.

        Args:
            key: The name.

        Returns:
            Each, in order.
        """
        lines = self.said.read_text(encoding="utf-8").splitlines() if self.said.exists() else []
        return [one[key] for one in map(json.loads, lines) if key in one]

    def left_on_disk(self) -> list[str]:
        """What a filing left at the disk's root beside the categories.

        Returns:
            The names.
        """
        return sorted(p.name for p in self.disk.iterdir() if p.name.startswith(".tmp"))

    def records(self) -> list[Path]:
        """The records of commits left.

        Returns:
            Their files.
        """
        return list((self.config.paths.data_dir / "filings").glob("*"))


@pytest.fixture(params=["folder", "image"])
def world(request: pytest.FixtureRequest, tmp_path: Path, test_config: Config) -> Iterator[World]:
    """A library disk: a folder everywhere, and a small HFS+ image on a machine that makes them.

    Args:
        request: Which.
        tmp_path: The test's folder.
        test_config: The synthetic config.

    Yields:
        The world.
    """
    disk = tmp_path / "disk"
    disk.mkdir()
    image = request.param == "image"
    if image:
        if shutil.which("hdiutil") is None:
            pytest.skip("this system makes no HFS+ image")
        made = tmp_path / "disk.sparseimage"
        subprocess.run(
            ["hdiutil", "create", "-quiet", "-size", "64m", "-type", "SPARSE", "-fs", "HFS+", str(made)], check=True
        )
        subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(disk), str(made)], check=True)
    data_dir = tmp_path / "data"
    config = test_config.model_copy(
        update={
            "disks": [DiskConfig(id="disk1", path=disk, categories=[CID.MOVIES, CID.TV_SHOWS])],
            "paths": test_config.paths.model_copy(update={"data_dir": data_dir}),
            "indexer": test_config.indexer.model_copy(update={"db_path": data_dir / "library.db"}),
            "thresholds": test_config.thresholds.model_copy(
                update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
            ),
        }
    )
    (disk / ".here").touch()
    one = World(tmp_path, disk, config)
    away = str(tmp_path / "away")
    one.unmounting = (["mv", str(disk), away], ["mv", away, str(disk)])
    if image:
        attach = ["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(disk), str(made)]
        one.unmounting = (["hdiutil", "detach", "-quiet", "-force", str(disk)], attach)
    try:
        yield one
    finally:
        one.close()
        if image:
            subprocess.run(["hdiutil", "detach", "-quiet", "-force", str(disk)], check=True)


def _at_each_cut(world: World, case: Case, then: Callable[[Path, Path, str], None]) -> int:
    """Cut the filing of a case before each of its changes, one after the other.

    Args:
        world: The world.
        case: The case.
        then: Called after each cut with the staged folder, the library's and what was cut.

    Returns:
        How many points were cut.
    """
    at = 0
    while True:
        at += 1
        source, filed = world.lay(case)
        ended = world.file(source, case.category, at=at)
        if ended == 0:
            return at - 1
        assert ended == -signal.SIGKILL
        then(source, filed, f"cut {at}, {world.told('killed_before')[0]}")


def _whole(case: Case, filed: Path, where: str) -> None:
    """Every video the library shows is one of the case's, whole.

    Args:
        case: The case.
        filed: The library folder.
        where: The cut.
    """
    known = {*_expected(case.library).values(), *_expected(case.staged).values()}
    shown = {rel: digest for rel, digest in _digests(filed).items() if MERGE_BACKUP_NAME not in rel}
    assert [rel for rel, digest in shown.items() if rel.endswith(_VIDEOS) and digest not in known] == [], where


def _episodes(rel: str) -> tuple[tuple[int, int], ...]:
    """The episodes a video covers.

    Args:
        rel: Its path.

    Returns:
        Each season and number; none for what is not an episode.
    """
    return covered_episodes(Path(rel).name) or () if rel.endswith(_VIDEOS) else ()


def _filed_once(world: World, case: Case, source: Path, filed: Path, where: str) -> None:
    """The library is what an uncut filing leaves, and the medium was said filed once.

    Args:
        world: The world.
        case: The case.
        source: The staged folder.
        filed: The library folder.
        where: The cut.
    """
    assert _digests(filed) == _expected(case.after), where
    assert not (filed / MERGE_BACKUP_NAME).exists(), where
    assert world.left_on_disk() == [] and world.records() == [], where
    assert not source.exists(), where
    assert len(set(world.told("notice"))) == 1, where
    assert set(world.told("action")) == {case.action} and set(world.told("adds")) == {case.adds}, where
    came = {one for rel in case.staged for one in _episodes(rel)}
    held = {one for rel in case.library for one in _episodes(rel)}
    assert all(arrived == sorted(map(list, came - held)) for arrived in world.told("arrived")), where
    assert set(world.told("saved")) == {str(filed)}, where


@pytest.mark.parametrize("name", CASES)
def test_a_filing_cut_anywhere_is_taken_up_and_said_once(world: World, name: str) -> None:
    """Killed before each of its changes, up to the end of what tells of it, then taken up by its journey."""
    case = CASES[name]

    def taken_up(source: Path, filed: Path, where: str) -> None:
        _whole(case, filed, where)
        assert not (world.told("saved") and source.exists()), f"{where}: saved as filed, its staged files still there"
        assert world.file(source, case.category) == 0, where
        _filed_once(world, case, source, filed, where)

    assert _at_each_cut(world, case, taken_up) >= 5


#: How far into the taking up the second stop falls, one after the other: each first stop meets one of them.
_SECOND_STOPS = (1, 2, 3, 5, 8, 13)


@pytest.mark.parametrize("name", ["a new film", "a film replaced", "a season pack", "an episode replaced"])
def test_a_filing_cut_again_while_it_is_taken_up_is_still_whole(world: World, name: str) -> None:
    """Killed before one of its changes, then again on the way of what repairs that: the third goes to its end."""
    case = CASES[name]
    cut_twice: list[str] = []

    def again(source: Path, filed: Path, where: str) -> None:
        """Kill the taking up, then take it up."""
        second = _SECOND_STOPS[len(cut_twice) % len(_SECOND_STOPS)]
        ended = world.file(source, case.category, at=second)
        cut_twice.append(f"{where}, then {second}")
        assert ended in (0, -signal.SIGKILL), cut_twice[-1]
        _whole(case, filed, cut_twice[-1])
        if ended != 0:
            assert world.file(source, case.category) == 0, cut_twice[-1]
        _filed_once(world, case, source, filed, cut_twice[-1])

    assert _at_each_cut(world, case, again) > len(_SECOND_STOPS)


@pytest.mark.parametrize("name", CASES)
def test_a_disk_lost_among_the_renames_is_finished_at_its_return(world: World, name: str) -> None:
    """Its worker lives: files are set aside, the undoing fails too, and the show was refused for its own backup."""
    case = CASES[name]
    for refused in range(1, 60):
        source, filed = world.lay(case)
        assert world.file(source, case.category, refused_from=refused) == 0
        if not world.told("refused"):
            break
        where = f"refused from rename {refused}, {world.told('refused')[0]}"
        _whole(case, filed, where)
        if world.told("saved"):
            continue  # lost once the medium is filed: what is refused is the tidying after it
        assert world.told("result") == ["error"] and source.exists(), where

        assert world.file(source, case.category) == 0, where
        _filed_once(world, case, source, filed, where)
    assert refused > 1, "the disk refused nothing"


@pytest.mark.parametrize(
    ("name", "later"),
    [
        ("a new film", None),
        ("a film replaced", None),
        ("a season pack", None),
        ("an episode replaced", None),
        ("an episode replaced", {"1x1": "Later.Release"}),
    ],
)
def test_a_disk_unmounted_at_any_rename_is_finished_at_its_return(
    world: World, name: str, later: dict[str, str] | None
) -> None:
    """Nothing of it can be read any more: that is no proof that the renames were undone, nor that all is tidied."""
    case = CASES[name]
    kept = {rel: data for rel, data in case.library.items() if later and "S01E01" in rel}
    case = case._replace(after={**case.after, **kept})
    for lost in range(1, 60):
        source, filed = world.lay(case)
        assert world.file(source, case.category, refused_from=lost, lose=True, later=later) == 0
        if not world.told("refused"):
            break
        where = f"unmounted at rename {lost}, {world.told('refused')[0]}"
        subprocess.run(world.unmounting[1], check=True)

        if world.told("saved"):
            # Nothing is left to its journey: any other dispatch tidies the library.
            other = world.stage(CID.MOVIES, "Un autre film (2005)", {"other.mkv": _video("other")}, where="two")
            assert world.file(other, CID.MOVIES, journey="journey-2") == 0, where
        else:
            assert world.file(source, case.category, later=later) == 0, where
        videos = {rel: digest for rel, digest in _digests(filed).items() if rel.endswith(_VIDEOS)}
        assert videos == {rel: one for rel, one in _expected(case.after).items() if rel.endswith(_VIDEOS)}, where
        assert not (filed / MERGE_BACKUP_NAME).exists() and world.records() == [], where
        assert not [left for left in world.left_on_disk() if not left.startswith(".tmp_copy")], where
        assert not source.exists(), where
    assert lost > 1, "the disk was never lost"


@pytest.mark.parametrize("name", ["the next episode", "an episode replaced"])
def test_the_next_episode_passes_before_the_cut_one_is_taken_up(world: World, name: str) -> None:
    """Another journey files the show's following episode first, then the one that was cut is told filed."""
    case = CASES[name]
    third = {"Saison 01/S01E03 - Trois.mkv": _video("three")}

    def other_first(source: Path, filed: Path, where: str) -> None:
        if world.told("saved"):
            return
        other = world.stage(case.category, case.name, third, where="two")
        assert world.file(other, case.category, journey="journey-2") == 0, where
        assert world.told("result")[-1] == "merged", where
        world.said.unlink()
        assert world.file(source, case.category) == 0, where
        assert world.told("result") == [case.action], where
        assert _digests(filed) == _expected({**case.after, **third}), where
        assert not (filed / MERGE_BACKUP_NAME).exists() and world.left_on_disk() == [] and world.records() == [], where

    assert _at_each_cut(world, case, other_first) >= 5


def test_a_backup_nothing_proves_is_kept_and_said(world: World) -> None:
    """Whatever it holds, no record of ours names it: the merge is refused, the reason says where to look."""
    case = CASES["the next episode"]
    source, filed = world.lay(case)
    kept = world.write(filed / MERGE_BACKUP_NAME, {"Saison 01/S01E09 - Neuf.mkv": _video("nine")}, case.category)
    before = _digests(filed)

    assert world.file(source, case.category) == 0

    assert world.told("result") == ["skipped"]
    assert world.told("why") == [["step.dispatch.merge_backup_left", {"path": str(kept)}]]
    assert _digests(filed) == before
    assert _digests(source) == _expected(case.staged)


def test_a_parked_film_nothing_proves_is_kept_and_said_or_put_back_in_an_empty_place(world: World) -> None:
    """An earlier replacement left it: beside a film in place it is said, alone it is the library's film."""
    from personalscraper.dispatch.crash_recovery import replace_tmp_dirs

    case = CASES["a film replaced"]
    source, filed = world.lay(case)
    older = world.stage(case.category, case.name, {"film.mkv": _video("older")}, where="older")
    parked = Path(shutil.copytree(older, replace_tmp_dirs(filed)[1]))

    assert world.file(source, case.category) == 0
    assert world.told("why") == [["step.dispatch.merge_backup_left", {"path": str(parked)}]]
    assert (parked / "film.mkv").read_bytes() == _video("older")
    assert _digests(filed) == _expected(case.library)

    shutil.rmtree(filed)
    world.said.unlink()
    assert world.file(source, case.category) == 0
    assert world.told("result") == ["replaced"]
    assert _digests(filed) == _expected(case.staged)
    assert world.left_on_disk() == []


def test_another_release_staged_under_the_same_name_is_filed(world: World) -> None:
    """The record of a cut filing never speaks for files it was not made from."""
    case = CASES["the next episode"]
    source, filed = world.lay(case)
    renames = [at for at in range(1, 40) if _cut_in_commit(world, case, at)]
    assert renames, "no cut fell within the commit"
    source, filed = world.lay(case)
    assert world.file(source, case.category, at=renames[-1]) == -signal.SIGKILL
    shutil.rmtree(source, ignore_errors=True)
    better = {"Saison 01/S01E02 - Deux.mkv": _video("two, better")}
    world.stage(case.category, case.name, better)

    assert world.file(source, case.category) == 0

    assert _digests(filed) == _expected({**case.library, **better})


def _cut_when(world: World, case: Case, *, staged: bool, later: dict[str, str] | None = None) -> tuple[Path, Path]:
    """Cut a filing once its medium is in the library and nothing of the former files waits, its journey not told yet.

    Args:
        world: The world.
        case: The case.
        staged: Whether the staged folder is still there.
        later: What a later choice holds, by unit; ``None`` when nothing is known of the choices.

    Returns:
        The staged folder and the library's.
    """
    if not staged:
        # No file changes between the removal of the staged folder and the save: cut as the index is told.
        source, filed = world.lay(case)
        told = "personalscraper.dispatch.media_index.MediaIndex.add"
        assert world.file(source, case.category, die_in=told, later=later) == -signal.SIGKILL
        assert not source.exists()
    else:
        for at in range(1, 60):
            source, filed = world.lay(case)
            assert world.file(source, case.category, at=at) == -signal.SIGKILL
            if world.told("killed_before") == [f"shutil.rmtree {source}"]:
                break
        else:
            raise AssertionError("no cut fell there")
    assert world.records() and world.told("saved") == [] and world.told("result") == []
    assert _digests(filed) == _expected(case.after) and not (filed / MERGE_BACKUP_NAME).exists()
    assert not [left for left in world.left_on_disk() if not left.startswith(".tmp_copy")]
    return source, filed


@pytest.mark.parametrize("name", ["a new film", "the next episode"])
@pytest.mark.parametrize("why", ["another worker has the record", "the disk answers errors"])
def test_a_filing_whose_record_cannot_be_read_yet_waits_and_is_never_said_absent(
    world: World, name: str, why: str
) -> None:
    """Its staged folder is gone: closed on that, its journey said « files absent » of a medium in the library."""
    case = CASES[name]
    source, filed = _cut_when(world, case, staged=False)
    (record,) = world.records()
    with record.open("rb") as held:
        if why == "the disk answers errors":
            filed.chmod(0)
        else:
            fcntl.flock(held, fcntl.LOCK_EX)
        try:
            assert world.file(source, case.category) == 0
        finally:
            filed.chmod(0o755)

    assert world.told("result") == ["waits"]
    assert world.records() == [record]
    assert world.file(source, case.category) == 0
    _filed_once(world, case, source, filed, why)


@pytest.mark.parametrize("name", ["a new film", "a film replaced", "the next episode", "a season pack"])
@pytest.mark.parametrize("settled", [False, True], ids=["not settled", "settled by another dispatch"])
def test_a_medium_deleted_from_the_library_before_the_relaunch_is_filed_again(
    world: World, name: str, settled: bool
) -> None:
    """The staged copy is then the last one: it is never removed on the word of a record."""
    case = CASES[name]
    source, filed = _cut_when(world, case, staged=True)
    if settled:
        other = world.stage(CID.MOVIES, "Un autre film (2005)", {"other.mkv": _video("other")}, where="two")
        assert world.file(other, CID.MOVIES, journey="journey-2") == 0
        assert len(world.records()) == 1 and world.told("result") == ["moved"]
        world.said.unlink()
    for rel in case.staged:
        (filed / rel).unlink()

    assert world.file(source, case.category) == 0

    shown = _digests(filed)
    assert {rel: shown.get(rel) for rel in case.staged} == _expected(case.staged)
    assert not source.exists() and world.records() == []
    assert len(set(world.told("notice"))) == 1


def test_a_medium_deleted_from_the_library_with_no_staged_copy_left_is_never_said_filed(world: World) -> None:
    """Nothing is left of it anywhere: the journey says so."""
    case = CASES["a new film"]
    source, filed = _cut_when(world, case, staged=False)
    shutil.rmtree(filed)

    assert world.file(source, case.category) == 0

    assert world.told("result") == ["files_absent"]
    assert world.told("notice") == [] and world.records() == []


def test_a_journey_that_comes_back_months_later_is_still_said_filed(world: World) -> None:
    """Its record was erased after thirty days, without a trace, and the medium then said not filed."""
    case = CASES["the next episode"]
    source, filed = _cut_when(world, case, staged=False)
    (record,) = world.records()
    first, end, rest = record.read_text(encoding="utf-8").partition("\n")
    record.write_text(json.dumps({**json.loads(first), "at": 1.0}) + end + rest, encoding="utf-8")
    other = world.stage(case.category, case.name, {"Saison 01/S01E03 - Trois.mkv": _video("three")}, where="two")
    assert world.file(other, case.category, journey="journey-2") == 0  # another dispatch reads the records first
    world.said.unlink()

    assert world.file(source, case.category) == 0

    assert world.told("result") == ["merged"] and len(world.told("notice")) == 1
    assert world.told("saved") == [str(filed)] and world.records() == []


@pytest.mark.parametrize("staged", [True, False], ids=["still staged", "no more staged"])
def test_a_film_a_later_choice_replaced_since_is_not_put_back_in_its_place(world: World, staged: bool) -> None:
    """Taken up late, the cut filing leaves the later release its place, its files and its record."""
    case = CASES["a new film"]
    source, filed = _cut_when(world, case, staged=staged)
    (filed / "film.mkv").write_bytes(_video("the later choice"))

    assert world.file(source, case.category, later={"film": "Later.Release"}) == 0

    assert world.told("result") == ["superseded"]
    assert world.told("recorded") == [] and world.told("notice") == []
    assert _digests(filed) == _expected({"film.mkv": _video("the later choice")})
    assert world.records() == []


def test_an_episode_a_later_choice_replaced_since_keeps_its_record(world: World) -> None:
    """The rest of the pack is recorded as filed by it, that episode is not."""
    case = CASES["a season pack"]
    source, filed = _cut_when(world, case, staged=False, later={"9x9": "Another.Release"})
    (filed / "Saison 02/S02E02 - T2.mkv").write_bytes(_video("the later choice"))

    assert world.file(source, case.category, later={"2x2": "Later.Release"}) == 0

    assert world.told("result") == ["merged"] and world.told("recorded") == [[[2, 1], [2, 3]]]
    assert (filed / "Saison 02/S02E02 - T2.mkv").read_bytes() == _video("the later choice")
    assert world.records() == []


#: An ``rsync`` that runs the machine's own on a real copy, and has it stop in the middle of the video.
_STOPPING_RSYNC = """#!/bin/sh
case "$*" in *--version*) exec {real} "$@";; esac
for stage; do :; done
if [ {how} = full ]; then
    free=$(df -m {disk} | awk 'NR==2 {{print $4}}')
    dd if=/dev/zero of={disk}/ballast bs=1048576 count=$((free - 4)) 2>/dev/null
    {real} "$@"
    code=$?
    echo $code > {met}
    exit $code
fi
{real} --bwlimit=8000 "$@" &
copy=$!
until [ -n "$(find "$stage" -name '*.mkv' -size +2048 2>/dev/null)" ]; do kill -0 $copy || exit 99; sleep 0.02; done
kill -9 $copy
echo cut > {met}
[ {how} = worker ] && kill -9 $PPID
exit 137
"""


@pytest.mark.parametrize("how", ["rsync", "worker", "full"])
def test_a_copy_stopped_in_the_middle_of_an_episode_leaves_the_show_as_before(
    world: World, tmp_path: Path, request: pytest.FixtureRequest, how: str
) -> None:
    """Rsync dies, its worker with it, or the disk fills up: nothing of the copy shows, and a relaunch files it."""
    if how == "full" and "image" not in request.node.name:
        pytest.skip("only a disk of its own is filled")
    case = CASES["the next episode"]
    heavy = {"Saison 01/S01E02 - Deux.mkv": _video("two") * 80, "Saison 01/S01E02 - Deux-thumb.jpg": b"image"}
    case = case._replace(staged=heavy, after={**case.library, **heavy})
    source, filed = world.lay(case)
    stopping, met = tmp_path / "bin" / "rsync", tmp_path / "met"
    stopping.parent.mkdir()
    stopping.write_text(_STOPPING_RSYNC.format(real=shutil.which("rsync"), how=how, disk=world.disk, met=met))
    stopping.chmod(0o755)

    ended = world.file(source, case.category, rsync=stopping.parent)

    assert ended == (-signal.SIGKILL if how == "worker" else 0)
    assert met.read_text().strip() not in ("", "0"), "the copy was not stopped"
    assert _digests(filed) == _expected(case.library)
    assert not (filed / MERGE_BACKUP_NAME).exists()
    assert _digests(source) == _expected(heavy)
    assert world.told("saved") == [] and world.told("notice") == []
    assert set(world.told("result")) == (set() if how == "worker" else {"error"})

    (world.disk / "ballast").unlink(missing_ok=True)
    assert world.file(source, case.category) == 0
    _filed_once(world, case, source, filed, how)


def _cut_in_commit(world: World, case: Case, at: int) -> bool:
    """Whether a cut leaves a commit begun.

    Args:
        world: The world.
        case: The case.
        at: The change it is cut before.

    Returns:
        Whether a record is left while the staged files are still there.
    """
    source, filed = world.lay(case)
    return (
        world.file(source, case.category, at=at) == -signal.SIGKILL
        and bool(world.records())
        and set(_expected(case.staged)) <= set(_digests(filed))
        and not world.told("saved")
    )
