"""Wave 5 (v0 hotfix): a double episode is never renamed as one, the repair never deletes what it cannot read.

Rule (i), the scrape: a file takes the ordinary single-episode path only when v0's reader
(``dispatch._tv._covered_episodes``) answers EXACTLY ONE episode and it is the ``(season, episode)``
read from its name. Otherwise it is kept under its name and warned: no rename, no NFO, no thumb, no
season folder. Season packs and already-ranged names keep today's behaviour.

Rule (ii), the repair: the keeper passes the same test, is filed FIRST, and an older copy is removed
only after, and only when its name covers exactly the same episode. An unreadable time, a failed or
refused move, an occupied destination remove nothing. ``_repair_season_dir`` replaces an organised
file only when both names' coverages are known and equal.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import create_season_dirs, match_episode_files, rename_episodes
from personalscraper.scraper.existing_validator import ExistingValidatorMixin
from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode

_API = {(1, e): {"title": f"Title {e}", "still_path": ""} for e in range(1, 9)}
_REPAIR_API = {(1, 1): {"title": "Pilot", "still_path": ""}}


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    """Return the captured structlog event dicts named *name*.

    Args:
        caplog: Pytest log capture.
        name: The event name.

    Returns:
        Every captured event dict with that name.
    """
    return [r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == name]


def _file(path: Path, content: str, mtime: int | None = None) -> Path:
    """Write *content* to *path*, optionally setting its mtime.

    Args:
        path: The file to write.
        content: Its text.
        mtime: Epoch seconds for both atime and mtime, or None to leave them.

    Returns:
        The path.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _scrape(show: Path, videos: list[Path], markers: list[str] | None = None) -> int:
    """Run the scrape's episode steps the way ``TvServiceMixin._match_seasons`` does.

    Args:
        show: The show folder.
        videos: The video files.
        markers: Season-pack markers, None to disable the pack path.

    Returns:
        The renamed count.
    """
    matched = match_episode_files(videos, _API, season_pack_markers=markers)
    seasons = sorted({info["season"] for info in matched.values()})
    create_season_dirs(show, [{"season_number": s, "episode_number": 0} for s in seasons], NamingPatterns(), False)
    return rename_episodes(matched, show, NamingPatterns(), False)


# ---------------------------------------------------------------------------
# Rule (i): the scrape
# ---------------------------------------------------------------------------


class TestTheScrapeRenamesOnlyAFileNamingExactlyItsEpisode:
    """One positive rule: exactly one episode, the one read, or the file is kept under its name."""

    @pytest.mark.parametrize(
        ("name", "renamed_to"),
        [
            ("Show.S01E04.1080p.mkv", "S01E04 - Title 4.mkv"),
            ("Show - S01E04 - 2 Fast.mkv", "S01E04 - Title 4.mkv"),
            ("Show.1x04.mkv", "S01E04 - Title 4.mkv"),
            ("Show.S01E01E02.mkv", None),
            ("Show.S01E01-E02.mkv", None),
            ("Show.S01E01-02.mkv", None),
            ("Show.S01E02E01.mkv", None),
            ("Show.S01E04.1920x1080.mkv", None),
            ("Show.S01E04.E05.mkv", None),
        ],
        ids=[
            "single",
            "single-title",
            "single-1x",
            "chained",
            "dash-e",
            "dash",
            "reversed",
            "frame-size",
            "further-marker",
        ],
    )
    def test_a_file_is_renamed_only_when_its_name_covers_exactly_the_episode_read(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str, renamed_to: str | None
    ) -> None:
        """A single is renamed as before; anything else stays under its name, warned, with no season folder."""
        show = tmp_path / "Show (2020)"
        video = _file(show / name, "the only copy")

        with caplog.at_level(logging.INFO):
            count = _scrape(show, [video])

        if renamed_to is not None:
            assert count == 1
            assert (show / "Saison 01" / renamed_to).read_text() == "the only copy"
            assert not video.exists()
            assert _events(caplog, "episode_coverage_kept") == []
        else:
            assert count == 0
            assert video.read_text() == "the only copy"
            assert not (show / "Saison 01").exists()
            assert [e["filename"] for e in _events(caplog, "episode_coverage_kept")] == [name]

    def test_a_later_single_never_replaces_a_kept_double(self, tmp_path: Path) -> None:
        """The loss path: the double kept under its name, a later E01 is renamed beside it, both survive."""
        show = tmp_path / "Show (2020)"
        double = _file(show / "Show.S01E01E02.mkv", "E01 and E02")
        _scrape(show, [double])
        single = _file(show / "Show.S01E01.1080p.mkv", "E01 alone")

        _scrape(show, [double, single])

        assert double.read_text() == "E01 and E02"
        assert (show / "Saison 01" / "S01E01 - Title 1.mkv").read_text() == "E01 alone"

    def test_rename_episodes_keeps_a_hand_built_double_entry(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The guard inside rename_episodes holds for a matched dict built without match_episode_files."""
        show = tmp_path / "Show (2020)"
        double = _file(show / "Show.S01E01-E02.mkv", "E01 and E02")

        with caplog.at_level(logging.INFO):
            count = rename_episodes(
                {double: {"season": 1, "episode": 1, "api_title": "Title 1"}}, show, NamingPatterns(), False
            )

        assert count == 0
        assert double.read_text() == "E01 and E02"
        assert [e["filename"] for e in _events(caplog, "episode_coverage_kept")] == [double.name]

    def test_rename_episodes_reads_the_name_not_a_remapped_season(self, tmp_path: Path) -> None:
        """A phantom-season remap (name S17, entry S04) is a single by its name: renamed as before."""
        show = tmp_path / "Show (2020)"
        video = _file(show / "Show.S17E03.mkv", "E03")

        count = rename_episodes({video: {"season": 4, "episode": 3, "api_title": "T"}}, show, NamingPatterns(), False)

        assert count == 1
        assert (show / "Saison 04" / "S04E03 - T.mkv").read_text() == "E03"


class TestPacksAndRangesAreNamedAsBefore:
    """Pins: the season-pack branch and the already-ranged branch never reach the refusal."""

    def test_an_already_ranged_file_keeps_its_name(self, tmp_path: Path) -> None:
        """« S01E01-E08 - T » reads eight episodes, yet is re-affirmed and left as it is."""
        show = tmp_path / "Show (2020)"
        video = _file(show / "Saison 01" / "S01E01-E08 - Title 1.mkv", "the pack")

        matched = match_episode_files([video], _API)
        count = rename_episodes(matched, show, NamingPatterns(), False)

        assert matched[video]["episode_end"] == 8
        assert count == 1
        assert video.read_text() == "the pack"

    def test_a_marker_gated_season_pack_is_named_with_its_range(self, tmp_path: Path) -> None:
        """A whole-season file is named « S01E01-E08 - … » as before."""
        show = tmp_path / "Show (2020)"
        video = _file(show / "Show.Integrale.S01.mkv", "the pack")

        count = _scrape(show, [video], markers=["integrale"])

        assert count == 1
        assert (show / "Saison 01" / "S01E01-E08 - Title 1.mkv").read_text() == "the pack"

    def test_a_range_entry_is_renamed_with_its_range(self, tmp_path: Path) -> None:
        """An entry carrying ``episode_end`` is named with its range, whatever its name reads."""
        show = tmp_path / "Show (2020)"
        video = _file(show / "Show.Integrale.S01.mkv", "the pack")

        count = rename_episodes(
            {video: {"season": 1, "episode": 1, "episode_end": 2, "api_title": "T"}}, show, NamingPatterns(), False
        )

        assert count == 1
        assert (show / "Saison 01" / "S01E01-E02 - T.mkv").read_text() == "the pack"

    def test_a_one_episode_season_pack_is_still_renamed(self, tmp_path: Path) -> None:
        """A pack whose range is one episode takes the single form, and its empty coverage does not refuse it."""
        show = tmp_path / "Show (2020)"
        video = _file(show / "Show.Integrale.S03.mkv", "the pack")
        matched = {video: {"season": 3, "episode": 1, "episode_end": 1, "api_title": "Only", "is_season_pack": True}}

        count = rename_episodes(matched, show, NamingPatterns(), False)

        assert count == 1
        assert (show / "Saison 03" / "S03E01 - Only.mkv").read_text() == "the pack"


# ---------------------------------------------------------------------------
# Rule (ii): the repair's root dedup and move
# ---------------------------------------------------------------------------


def _repair(show: Path, candidates: list[Path], dry_run: bool = False, key: tuple[int, int] = (1, 1)) -> bool:
    """Call ``_dedup_and_move_root_episode`` for one root key.

    Args:
        show: The show folder.
        candidates: The root copies sharing *key*.
        dry_run: Dry-run flag.
        key: The ``(season, episode)`` the repair keyed them by (its first ``SxxEyy``).

    Returns:
        Its result.
    """
    return _dedup_and_move_root_episode(show, *key, candidates, _REPAIR_API, NamingPatterns(), dry_run=dry_run)


class TestTheRepairFilesTheKeeperFirstAndRemovesOnlyWhatItCovers:
    """The keeper is filed first; an older copy goes only when its name covers exactly the same episode."""

    def test_an_older_double_and_a_newer_single_remove_nothing(self, tmp_path: Path) -> None:
        """The double holds E02, which the single does not: it stays; the single is filed."""
        show = tmp_path / "Show (2020)"
        older = _file(show / "Show.S01E01E02.mkv", "E01 and E02", mtime=1_000)
        newer = _file(show / "Show.S01E01.1080p.mkv", "E01", mtime=2_000)

        assert _repair(show, [older, newer]) is True

        assert older.read_text() == "E01 and E02"
        assert (show / "Saison 01" / "S01E01 - Pilot.mkv").read_text() == "E01"

    def test_two_copies_of_the_same_single_remove_the_older_after_the_keeper_is_filed(self, tmp_path: Path) -> None:
        """Same episode twice: the older goes, and only once the keeper is in its season folder."""
        show = tmp_path / "Show (2020)"
        older = _file(show / "Show.S01E01.720p.mkv", "old E01", mtime=1_000)
        newer = _file(show / "Show.S01E01.1080p.mkv", "new E01", mtime=2_000)
        calls: list[str] = []
        real_rename, real_unlink = Path.rename, Path.unlink

        def _rename(self: Path, target: Any) -> Path:
            calls.append(f"rename {self.name}")
            return real_rename(self, target)

        def _unlink(self: Path, missing_ok: bool = False) -> None:
            calls.append(f"unlink {self.name}")
            real_unlink(self, missing_ok)

        with patch.object(Path, "rename", _rename), patch.object(Path, "unlink", _unlink):
            assert _repair(show, [older, newer]) is True

        assert calls == [f"rename {newer.name}", f"unlink {older.name}"]
        assert not older.exists()
        assert (show / "Saison 01" / "S01E01 - Pilot.mkv").read_text() == "new E01"

    def test_a_failed_keeper_move_removes_nothing(self, tmp_path: Path) -> None:
        """The keeper cannot be filed: the older copy is still the episode, it stays."""
        show = tmp_path / "Show (2020)"
        older = _file(show / "Show.S01E01.720p.mkv", "old E01", mtime=1_000)
        newer = _file(show / "Show.S01E01.1080p.mkv", "new E01", mtime=2_000)

        with patch.object(Path, "rename", side_effect=OSError("EACCES")):
            assert _repair(show, [older, newer]) is False

        assert older.read_text() == "old E01"
        assert newer.read_text() == "new E01"

    @pytest.mark.parametrize(
        ("older_name", "newer_name", "keeper_filed"),
        [
            ("Show.S01E01.720p.mkv", "Show.S01E01.1920x1080.mkv", False),
            ("Show.S01E01.1920x1080.mkv", "Show.S01E01.1080p.mkv", True),
        ],
        ids=["unknown-keeper", "unknown-older"],
    )
    def test_an_unknown_coverage_on_either_side_removes_nothing(
        self, tmp_path: Path, older_name: str, newer_name: str, keeper_filed: bool
    ) -> None:
        """An unknown keeper is not filed; an unknown older copy is not removed."""
        show = tmp_path / "Show (2020)"
        older = _file(show / older_name, "older", mtime=1_000)
        newer = _file(show / newer_name, "newer", mtime=2_000)

        assert _repair(show, [older, newer]) is keeper_filed

        assert older.read_text() == "older"
        filed_copy = show / "Saison 01" / "S01E01 - Pilot.mkv"
        assert (filed_copy.read_text() == "newer") if keeper_filed else newer.read_text() == "newer"

    @pytest.mark.parametrize(
        ("keeper_name", "key"),
        [("Show.S01E01E02.mkv", (1, 1)), ("Show.S01E02E01.mkv", (1, 2)), ("Show.S1946E14.S01E01.mkv", (1946, 14))],
        ids=["double", "reversed-double", "another-episode"],
    )
    def test_a_keeper_not_naming_exactly_its_key_is_not_filed(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, keeper_name: str, key: tuple[int, int]
    ) -> None:
        """A lone root double, or a name whose reader answers another episode than the key, stays at the root."""
        show = tmp_path / "Show (2020)"
        keeper = _file(show / keeper_name, "the only copy")

        with caplog.at_level(logging.INFO):
            assert _repair(show, [keeper], key=key) is False

        assert keeper.read_text() == "the only copy"
        assert [p.name for p in show.iterdir()] == [keeper_name]
        assert [e["filename"] for e in _events(caplog, "repair_episode_coverage_kept")] == [keeper_name]

    def test_an_occupied_destination_is_never_replaced(self, tmp_path: Path) -> None:
        """Something already at the filed name: nothing moves, nothing is removed."""
        show = tmp_path / "Show (2020)"
        there = _file(show / "Saison 01" / "S01E01 - Pilot.mkv", "already there")
        older = _file(show / "Show.S01E01.720p.mkv", "old E01", mtime=1_000)
        newer = _file(show / "Show.S01E01.1080p.mkv", "new E01", mtime=2_000)

        assert _repair(show, [older, newer]) is False

        assert there.read_text() == "already there"
        assert older.read_text() == "old E01"
        assert newer.read_text() == "new E01"

    def test_an_unreadable_time_removes_nothing_and_does_not_raise(self, tmp_path: Path) -> None:
        """A copy's mtime cannot be read: no keeper can be chosen, every copy stays."""
        show = tmp_path / "Show (2020)"
        older = _file(show / "Show.S01E01.720p.mkv", "old E01")
        newer = _file(show / "Show.S01E01.1080p.mkv", "new E01")
        real_stat = Path.stat

        def _stat(self: Path, **kwargs: Any) -> os.stat_result:
            if self == newer:
                raise OSError("EIO")
            return real_stat(self, **kwargs)

        with patch.object(Path, "stat", _stat):
            assert _repair(show, [older, newer]) is False

        assert older.read_text() == "old E01"
        assert newer.read_text() == "new E01"

    def test_the_dry_run_says_the_refusal_and_deletes_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Dry run: the move is announced, the double is said kept, no deletion is announced."""
        show = tmp_path / "Show (2020)"
        older = _file(show / "Show.S01E01E02.mkv", "E01 and E02", mtime=1_000)
        newer = _file(show / "Show.S01E01.1080p.mkv", "E01", mtime=2_000)

        with caplog.at_level(logging.INFO):
            assert _repair(show, [older, newer], dry_run=True) is True

        assert len(_events(caplog, "repair_episode_would_move")) == 1
        assert [e["kept_copy"] for e in _events(caplog, "repair_duplicate_coverage_kept")] == [older.name]
        assert _events(caplog, "repair_duplicate_would_delete") == []
        assert older.exists() and newer.exists()


# ---------------------------------------------------------------------------
# The repair's callers: the sheet map and the organised-file replacement
# ---------------------------------------------------------------------------


def _validator(dry_run: bool = False) -> ExistingValidatorMixin:
    """Return a bare validator mixin with a mocked TMDB client.

    Args:
        dry_run: Dry-run flag.

    Returns:
        The mixin instance.
    """
    instance = ExistingValidatorMixin.__new__(ExistingValidatorMixin)
    instance.patterns = NamingPatterns()
    instance.dry_run = dry_run
    tmdb = MagicMock()
    tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
    tmdb.get_tv_season.return_value = SeasonDetails(
        provider="tmdb",
        tv_id="42",
        season_number=1,
        episodes=[EpisodeInfo(episode_number=1, title="Pilot"), EpisodeInfo(episode_number=3, title="Third")],
    )
    registry = MagicMock()
    registry.get.side_effect = lambda name: tmdb if name == "tmdb" else MagicMock()
    instance._registry = registry
    instance._artwork = MagicMock()
    instance._generate_episode_nfos = MagicMock()
    return instance


class TestTheRepairsCallers:
    """Only filed keepers get a sheet; an organised file is replaced only by an equal coverage."""

    def test_only_a_filed_keeper_is_mapped_for_its_sheet(self, tmp_path: Path) -> None:
        """A root double left in place gets no sheet in Saison 01; a filed single does."""
        show = tmp_path / "Show (2020)"
        (show).mkdir()
        (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">42</uniqueid></tvshow>')
        double = _file(show / "Show.S01E01E02.mkv", "E01 and E02")
        _file(show / "Show.S01E03.mkv", "E03")
        validator = _validator()

        assert validator._repair_episode_files(show, organized=set()) is True

        assert double.read_text() == "E01 and E02"
        mapped = validator._generate_episode_nfos.call_args.args[0]  # type: ignore[attr-defined]
        assert sorted(p.name for p in mapped) == ["S01E03 - Third.mkv"]

    @pytest.mark.parametrize(
        ("organised_name", "root_name", "replaced"),
        [
            ("S01E01-E02 - Pilot.mkv", "Show.S01E01.mkv", False),
            ("S01E01 - Pilot.mkv", "Show.S01E01E02.mkv", False),
            ("S01E01 - Pilot.mkv", "Show.S01E01.1920x1080.mkv", False),
            ("S01E01 - Pilot.E05.mkv", "Show.S01E01.1920x1080.mkv", False),
            ("S01E01 - Pilot.mkv", "Show.S01E01.1080p.mkv", True),
        ],
        ids=["organised-double", "root-double", "root-unknown", "both-unknown", "equal"],
    )
    def test_an_organised_file_is_replaced_only_by_an_equal_coverage(
        self, tmp_path: Path, organised_name: str, root_name: str, replaced: bool
    ) -> None:
        """Both coverages known and equal, or both files stay and the key stays organised."""
        show = tmp_path / "Show (2020)"
        organised = _file(show / "Saison 01" / organised_name, "organised")
        root = _file(show / root_name, "root")

        organized, repaired = _validator()._repair_season_dir(show)

        assert repaired is replaced
        assert organised.exists() is not replaced
        assert ((1, 1) in organized) is not replaced
        assert root.read_text() == "root"
