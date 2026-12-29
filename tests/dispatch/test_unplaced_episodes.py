"""A filing takes the episodes the scrape placed, and leaves in the staging the ones it did not.

The episodes of one show share its staged folder. One the catalogue does not know stays in its release's folder,
unnamed: the show's checks pass with the first episode placed, and the filing took that folder into the library.
Every path of the dispatch that moves or removes a staged file is run here for real, over ``tmp_path`` disks.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from personalscraper.app.tunnels.model import FilingUnit
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.dispatch import _transfer
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.dispatch.media_index import MediaIndex
from tests.dispatch.test_filing_precedence import _dispatch, _folder, _in_place, _on_disk, _precedence, config, disk

__all__ = ["config", "disk"]

_KEY = "tvdb:403245"
_SHOW = "Drift (2020)"
_SEASON = "Saison 01"
#: Brackets and a star are pattern characters for rsync: they are read as themselves.
_RAW_11 = "Drift.S01E11.1080p.WEB-[GRP]*"
_RAW_12 = "Drift.S01E12.1080p.WEB-GRP"
_PLACED = f"{_SEASON}/S01E01 - Pilot.mkv"
_LEFT = {
    f"{_RAW_11}/Drift.S01E11.1080p.WEB-GRP.mkv": b"raw-e11",
    f"{_RAW_11}/Drift.S01E11.1080p.WEB-GRP.srt": b"raw-e11-srt",
    f"{_RAW_12}/Drift.S01E12.1080p.WEB-GRP.mkv": b"raw-e12",
}


def _staged(tmp_path: Path, left: dict[str, bytes] | None = None) -> Path:
    """Stage a show whose first episode is placed, beside two releases nothing named.

    Args:
        tmp_path: The test's directory.
        left: The files the scrape did not place; the two releases when ``None``.

    Returns:
        The staged folder.
    """
    return _folder(
        tmp_path / "staging",
        _SHOW,
        {
            "tvshow.nfo": b"<tvshow/>",
            "poster.jpg": b"poster",
            _PLACED: b"placed-e1",
            f"{_SEASON}/S01E01 - Pilot.nfo": b"<episodedetails/>",
            f"{_SEASON}/S01E01 - Pilot-thumb.jpg": b"thumb",
            **(_LEFT if left is None else left),
        },
    )


def _files(folder: Path) -> dict[str, bytes]:
    """Read every file of a folder.

    Args:
        folder: The folder.

    Returns:
        Their bytes, by path below it.
    """
    return {str(one.relative_to(folder)): one.read_bytes() for one in folder.rglob("*") if one.is_file()}


@pytest.mark.parametrize("known", [False, True], ids=["new-show", "show-in-library"])
def test_the_unplaced_releases_stay_in_the_staging(config: Config, disk: Path, tmp_path: Path, known: bool) -> None:
    """Moved new or merged: the placed episode is filed alone, the two raw releases stay whole where they were."""
    if known:
        _on_disk(config, disk, CID.TV_SHOWS, _SHOW, {f"{_SEASON}/S01E02 - Two.mkv": b"library-e2"})
    source = _staged(tmp_path)
    events: list[Event] = []

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_KEY, 100), events=events)

    assert result.action == ("merged" if known else "moved")
    assert result.episodes_filed == ((1, 1),)
    assert result.destination is not None
    library = _files(result.destination)
    assert library[_PLACED] == b"placed-e1"
    assert not [name for name in library if "E11" in name or "E12" in name]
    staged = _files(source)
    assert {name: data for name, data in staged.items() if name in _LEFT} == _LEFT
    # What was filed left the staging; what names the show stays, so its folder is still the show's.
    assert not (source / _SEASON).exists()
    assert {name for name in staged if name not in _LEFT} == {"tvshow.nfo", "poster.jpg"}
    assert len([one for one in events if isinstance(one, ItemDispatched)]) == 1


def test_a_lone_unplaced_video_at_the_show_root_stays_with_its_subtitles(config: Config, tmp_path: Path) -> None:
    """A release that is a lone file is left at the show's root, the files bearing its name with it."""
    left = {"Drift.S01E11.mkv": b"raw", "Drift.S01E11.fr.srt": b"srt"}
    source = _staged(tmp_path, left)

    result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert result.action == "moved" and result.destination is not None
    assert not set(left) & set(_files(result.destination))
    assert {name: data for name, data in _files(source).items() if name in left} == left


def test_an_unplaced_double_episode_beside_a_placed_one_stays(config: Config, tmp_path: Path) -> None:
    """``S01E05E08`` beside ``S01E06-E07``: the first covers what nothing placed, and is not filed raw."""
    raw = "Drift.S01E05E08.WEB/Drift.S01E05E08.WEB.mkv"
    source = _staged(tmp_path, {raw: b"raw", f"{_SEASON}/S01E06-E07 - Both.mkv": b"both"})

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_KEY, 100))

    assert result.episodes_filed == ((1, 1), (1, 6), (1, 7))
    assert _files(source)[raw] == b"raw"


def test_the_extras_the_trailers_and_the_samples_are_filed_as_before(config: Config, tmp_path: Path) -> None:
    """Only an episode's video is ever left: a show with none unplaced leaves the staging whole."""
    source = _staged(tmp_path, {"Extras/Making of.mkv": b"extra", "Trailers/Drift-trailer.mp4": b"trailer"})

    result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert result.destination is not None
    assert {"Extras/Making of.mkv", "Trailers/Drift-trailer.mp4"} <= set(_files(result.destination))
    assert not source.exists()


def test_an_unplaced_release_a_later_choice_holds_is_not_removed_with_the_aside(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """The episodes a later choice holds are set aside, then removed: a release nothing placed is none of them."""
    _on_disk(
        config, disk, CID.TV_SHOWS, _SHOW, {f"{_SEASON}/S01E02 - Two.mkv": b"newer", f"{_SEASON}/S01E11 - X.mkv": b"x"}
    )
    source = _staged(tmp_path, {**_LEFT, f"{_SEASON}/S01E02 - Deux.mkv": b"older"})
    held = [_in_place(FilingUnit(_KEY, 1, number), f"Drift.S01E{number:02d}.2160p", 200) for number in (2, 11)]

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_KEY, 100, *held))

    assert result.action == "merged"
    assert (result.episodes_filed, result.kept_newer) == (((1, 1),), ((1, 2),))
    assert {name: data for name, data in _files(source).items() if name in _LEFT} == _LEFT


def test_a_merge_destroys_no_library_file_for_what_it_leaves(config: Config, disk: Path, tmp_path: Path) -> None:
    """The library's own S01E11 is not moved away for the raw S01E11 that stays in the staging."""
    in_place = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, {f"{_RAW_12}/Drift.S01E12.old.mkv": b"library-e12"})
    source = _staged(tmp_path)

    result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert result.action == "merged"
    assert _files(in_place)[f"{_RAW_12}/Drift.S01E12.old.mkv"] == b"library-e12"


@pytest.mark.parametrize("known", [False, True], ids=["new-show", "show-in-library"])
def test_a_filing_that_fails_leaves_the_staged_show_whole(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    """The copy is not verified: nothing leaves the staging, placed or not."""
    if known:
        _on_disk(config, disk, CID.TV_SHOWS, _SHOW, {f"{_SEASON}/S01E02 - Two.mkv": b"library-e2"})
    source = _staged(tmp_path)
    monkeypatch.setattr(_transfer, "verify_transfer", lambda *_args, **_kwargs: False)

    result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert result.action == "error"
    assert _LEFT.items() <= _files(source).items()
    assert _files(source)[_PLACED] == b"placed-e1"


def test_a_file_that_is_not_in_the_library_is_never_removed_from_the_staging(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A file dropped in the show once its copy was verified is in no other place: it stays, and is said."""
    source = _staged(tmp_path)
    late = source / _SEASON / "S01E03 - Late.mkv"
    verify = _transfer.verify_transfer

    def drop_after(*args: object, **kwargs: object) -> bool:
        """Verify, then drop the file.

        Args:
            *args: The verification's.
            **kwargs: The verification's.

        Returns:
            What it said.
        """
        said = verify(*args, **kwargs)  # type: ignore[arg-type]
        late.write_bytes(b"late")
        return said

    monkeypatch.setattr(_transfer, "verify_transfer", drop_after)

    with caplog.at_level(logging.WARNING):
        result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert result.action == "moved"
    assert late.read_bytes() == b"late"
    assert not (source / _PLACED).exists()
    assert "staged_file_not_filed_kept" in [
        one.msg["event"] for one in caplog.records if isinstance(one.msg, dict) and "event" in one.msg
    ]


def test_a_dry_run_names_what_it_would_file_and_touches_nothing(config: Config, disk: Path, tmp_path: Path) -> None:
    """The preview counts the placed episode alone."""
    _on_disk(config, disk, CID.TV_SHOWS, _SHOW, {f"{_SEASON}/S01E02 - Two.mkv": b"library-e2"})
    source = _staged(tmp_path)
    before = _files(source)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_KEY, 100), dry_run=True)

    assert result.episodes_filed == ((1, 1),)
    assert _files(source).keys() >= before.keys()


@pytest.mark.parametrize("today", [CID.ANIME, CID.TV_SHOWS_DOCUMENTARY, CID.TV_SHOWS])
def test_a_show_held_in_another_category_is_not_split(config: Config, disk: Path, tmp_path: Path, today: str) -> None:
    """New episodes join the folder the library holds, and the index keeps saying where that folder is."""
    held = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, {f"{_SEASON}/S01E02 - Two.mkv": b"library-e2"})
    events: list[Event] = []

    result = _dispatch(config, _staged(tmp_path, {}), today, None, events=events)

    assert (result.action, result.destination) == ("merged", held)
    assert {_PLACED, f"{_SEASON}/S01E02 - Two.mkv"} <= set(_files(held))
    assert [one for one in disk.rglob(_SHOW) if one.is_dir()] == [held]
    assert [one.category_id for one in events if isinstance(one, ItemDispatched)] == [CID.TV_SHOWS]
    assert config.indexer.db_path is not None
    index = MediaIndex(config.indexer.db_path, event_bus=EventBus())
    try:
        entry = index.find(_SHOW, "tvshow")
    finally:
        index.close()
    assert entry is not None and (entry.category, Path(entry.path)) == (CID.TV_SHOWS, held)
