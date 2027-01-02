"""A scrape killed at any change of a file, then run again: the medium is what an uncut scrape leaves.

A real SIGKILL, in a worker forked for it: what a reboot or a delivery does in the middle of the identification's own
writes, the folder's new name, the episodes', their sheets and their images.
"""

from __future__ import annotations

import os
import shutil
import signal
import sys
from collections.abc import Callable
from functools import partial
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.orchestrator import Scraper
from tests._images import jpeg
from tests.scraper.test_scrape_forced import _MOVIE_DATA
from tests.scraper.test_specials import _scrape, scraper

__all__ = ["scraper"]

#: Every change of a file a scrape makes, a file opened to be written apart.
_CHANGES = frozenset({"os.rename", "os.remove", "os.rmdir", "os.mkdir", "shutil.rmtree"})


def _killed_before(act: Callable[[], object], under: Path, at: int) -> bool:
    """Run an act in a worker killed just before its Nth change of a file.

    Args:
        act: The act.
        under: The folder whose changes count.
        at: The N.

    Returns:
        Whether it was killed; an act that went to its end was not.
    """
    worker = os.fork()
    if worker == 0:
        met = 0

        def hook(event: str, args: tuple[object, ...]) -> None:
            nonlocal met
            writes = event == "open" and isinstance(args[2], int) and bool(args[2] & (os.O_WRONLY | os.O_RDWR))
            if (event in _CHANGES or writes) and str(under) in f"{args[0]} {args[1:2]}":
                met += 1
                if met == at:
                    os.kill(os.getpid(), signal.SIGKILL)

        sys.addaudithook(hook)
        status = 1
        try:
            act()
            status = 0
        finally:
            os._exit(status)
    _pid, ended = os.waitpid(worker, 0)
    assert os.WIFSIGNALED(ended) or os.waitstatus_to_exitcode(ended) == 0, f"the scrape failed before its change {at}"
    return os.WIFSIGNALED(ended)


def _tree(root: Path) -> dict[str, str | None]:
    """What a staging holds.

    Args:
        root: It.

    Returns:
        Each file by its path: a video's digest, ``None`` for a sheet or an image, written anew by each scrape.
    """
    return {
        str(one.relative_to(root)): sha256(one.read_bytes()).hexdigest() if one.suffix == ".mkv" else None
        for one in sorted(root.rglob("*"))
        if one.is_file()
    }


@pytest.mark.parametrize("by_hand", [False, True])
def test_a_scrape_killed_anywhere_is_ended_by_the_next(
    scraper: Scraper, test_config: Config, tmp_path: Path, by_hand: bool
) -> None:
    """No episode is lost, doubled or left under the release's name, whichever change the process died before."""
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)

    def lay(name: str) -> Path:
        """Stage the show as it arrives.

        Args:
            name: The staging's name.

        Returns:
            The staging.
        """
        root = tmp_path / name
        for number in (1, 2):
            video = root / "Sherlock.S01.1080p" / f"Sherlock.S01E0{number}.1080p.mkv"
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(f"episode {number}".encode())
        return root

    def scrape(root: Path) -> None:
        """Scrape the one folder a staging holds.

        Args:
            root: The staging.
        """
        (folder,) = (one for one in root.iterdir() if one.is_dir())
        _scrape(scraper, folder, by_hand=by_hand)

    uncut = lay("uncut")
    scrape(uncut)
    whole = _tree(uncut)
    videos = sorted(one for one in whole.values() if one)
    assert len(videos) == 2

    for at in range(1, 100):
        cut = lay(f"cut-{at}")
        if not _killed_before(partial(scrape, cut), cut, at):
            break
        assert sorted(one for one in _tree(cut).values() if one) == videos, at
        scrape(cut)
        assert _tree(cut) == whole, at
        shutil.rmtree(cut)
    assert at > 8


@pytest.mark.parametrize("folder", ["the.matrix.1999.1080p", "the matrix (1999)"])
@pytest.mark.parametrize("by_hand", [False, True])
def test_a_film_s_scrape_killed_anywhere_is_ended_by_the_next(
    scraper: Scraper, test_config: Config, by_hand: bool, folder: str
) -> None:
    """Its video, its subtitle and its sheet are under its name, in its one folder; a name changing its case too."""
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    match = MatchResult(api_id=603, api_title="The Matrix", api_year=1999, confidence=1.0, source="tmdb")
    images = {"posters": [{"file_path": "/p.jpg", "iso_639_1": None}], "backdrops": [{"file_path": "/b.jpg"}]}

    def lay(name: str) -> Path:
        """Stage the film as it arrives.

        Args:
            name: The staging's name.

        Returns:
            The staging.
        """
        arrived = test_config.paths.staging_dir / name / folder
        arrived.mkdir(parents=True)
        (arrived / "the.matrix.1999.1080p.mkv").write_bytes(b"the film")
        (arrived / "the.matrix.1999.1080p.fr.srt").write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\nBonjour\n")
        return arrived.parent

    def download(_url: str, dest: Path, *, upright: bool | None = None) -> bool:
        """Write an image.

        Args:
            _url: Its address.
            dest: Its file.
            upright: Whether it is a poster.

        Returns:
            That it was written.
        """
        dest.write_bytes(jpeg(size=(160, 90) if upright is False else (60, 90)))
        return True

    def scrape(root: Path) -> None:
        """Scrape the one folder a staging holds.

        Args:
            root: The staging.
        """
        (held,) = (one for one in root.iterdir() if one.is_dir())
        with (
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value={**_MOVIE_DATA, "images": images}),
            patch.object(scraper._artwork, "download_image", side_effect=download),
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(match, [])),
        ):
            result = scraper.scrape_movie_forced(held, 603) if by_hand else scraper.scrape_movie(held)
        assert result.action in ("scraped", "repaired", "artwork_recovered", "skipped_already_done"), result.error

    uncut = lay("uncut")
    scrape(uncut)
    whole = _tree(uncut)
    for at in range(1, 100):
        cut = lay(f"cut-{at}")
        if not _killed_before(partial(scrape, cut), cut, at):
            break
        scrape(cut)
        assert _tree(cut) == whole, at
        shutil.rmtree(cut)
    assert at > 4
