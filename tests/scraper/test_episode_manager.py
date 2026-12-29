"""Tests for episode management: season dirs, file matching, and renaming.

Tests cover season directory creation, S/E extraction from filenames,
episode-to-API matching, renaming with proper titles, subtitle handling,
and dry-run mode. Uses tmp_path for filesystem operations.
"""

import os
import tempfile
import unicodedata
from pathlib import Path

import pytest

from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import (
    _destination_taken,
    _extract_season_episode,
    create_season_dirs,
    match_episode_files,
    may_hold_episodes,
    rename_episodes,
    title_after_episode,
)
from tests._destruction_journal import RecordingJournal
from tests._written_files import AllOurs


@pytest.fixture
def patterns() -> NamingPatterns:
    """Create a NamingPatterns instance."""
    return NamingPatterns()


# ---------------------------------------------------------------------------
# S/E extraction tests
# ---------------------------------------------------------------------------


class TestExtractSeasonEpisode:
    """Tests for _extract_season_episode regex parsing."""

    def test_standard_format(self) -> None:
        """Should parse S01E04."""
        assert _extract_season_episode("Show.S01E04.720p.mkv") == (1, 4)

    def test_lowercase(self) -> None:
        """Should parse s03e12."""
        assert _extract_season_episode("show.s03e12.hdtv.avi") == (3, 12)

    def test_x_format(self) -> None:
        """Should parse 2x05."""
        assert _extract_season_episode("Show.2x05.avi") == (2, 5)

    def test_double_episode(self) -> None:
        """Should return first episode from S02E01E02."""
        assert _extract_season_episode("Show.S02E01E02.mkv") == (2, 1)

    def test_no_match(self) -> None:
        """Should return (None, None) for non-episodic names."""
        assert _extract_season_episode("Movie.2024.1080p.mkv") == (None, None)

    def test_high_episode_number(self) -> None:
        """Should handle high episode numbers."""
        assert _extract_season_episode("Show.S01E100.mkv") == (1, 100)

    def test_already_renamed(self) -> None:
        """Should parse already-renamed format: S01E01 - Title."""
        assert _extract_season_episode("S01E01 - La Fin.mkv") == (1, 1)

    def test_spelled_out_season_episode(self) -> None:
        """Should parse spelled-out French and English season/episode names.

        Regression: a release naming its episodes "<Show> - Saison 1 <E-acute>pisode 1.mkv"
        matched no pattern, so the scrape never laid out Saison 01/ and verify blocked it.
        """
        # \u00c9 / \u00e9 are the accented E of the French word for "episode".
        assert _extract_season_episode("Show - Saison 1 \u00c9pisode 1.mkv") == (1, 1)
        assert _extract_season_episode("SHOW - SAISON 1 \u00c9PISODE 4.mkv") == (1, 4)
        assert _extract_season_episode("Show.Saison.02.\u00e9pisode.12.mkv") == (2, 12)
        assert _extract_season_episode("Show - Saison 1 Episode 4.mkv") == (1, 4)
        assert _extract_season_episode("Show - Season 3 Episode 7.mkv") == (3, 7)
        # The same word with a decomposed accent (E + combining acute), as some filesystems return it.
        assert _extract_season_episode("Show - Saison 1 E\u0301pisode 2.mkv") == (1, 2)


# ---------------------------------------------------------------------------
# Season directory creation tests
# ---------------------------------------------------------------------------


class TestCreateSeasonDirs:
    """Tests for create_season_dirs."""

    def test_creates_season_dirs(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Should create Saison XX/ directories."""
        episodes = [
            {"season_number": 1, "episode_number": 1},
            {"season_number": 1, "episode_number": 2},
            {"season_number": 2, "episode_number": 1},
        ]
        result = create_season_dirs(tmp_path, episodes, patterns)

        assert len(result) == 2
        assert (tmp_path / "Saison 01").exists()
        assert (tmp_path / "Saison 02").exists()

    def test_skips_existing(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Should not fail on existing directories."""
        (tmp_path / "Saison 01").mkdir()
        episodes = [{"season_number": 1, "episode_number": 1}]

        result = create_season_dirs(tmp_path, episodes, patterns)
        assert len(result) == 1

    def test_specials_have_their_folder(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Season 0 (specials) has its folder, as any season."""
        episodes = [
            {"season_number": 0, "episode_number": 1},
            {"season_number": 1, "episode_number": 1},
        ]
        result = create_season_dirs(tmp_path, episodes, patterns)

        assert len(result) == 2
        assert (tmp_path / "Saison 00").is_dir()

    def test_dry_run(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Dry run should not create directories."""
        episodes = [{"season_number": 1, "episode_number": 1}]

        result = create_season_dirs(tmp_path, episodes, patterns, dry_run=True)
        assert len(result) == 1
        assert not (tmp_path / "Saison 01").exists()


# ---------------------------------------------------------------------------
# Episode file matching tests
# ---------------------------------------------------------------------------


class TestMatchEpisodeFiles:
    """Tests for match_episode_files."""

    def test_matches_standard_filenames(self, tmp_path: Path) -> None:
        """Should match S01E01 files to API data."""
        video1 = tmp_path / "Show.S01E01.720p.mkv"
        video2 = tmp_path / "Show.S01E02.720p.mkv"
        video1.touch()
        video2.touch()

        api_episodes = {
            (1, 1): {"title": "La Fin", "still_path": "/abc123.jpg"},
            (1, 2): {"title": "La Cible", "still_path": ""},
        }

        result = match_episode_files([video1, video2], api_episodes)

        assert len(result) == 2
        assert result[video1]["season"] == 1
        assert result[video1]["episode"] == 1
        assert result[video1]["api_title"] == "La Fin"
        assert result[video1]["still_path"] == "/abc123.jpg"
        assert result[video2]["still_path"] == ""

    def test_unmatched_episode_gets_synthetic_title(self, tmp_path: Path) -> None:
        """Parseable S/E absent from API → synthetic "Episode N" title + fallback flag.

        The season exists in the catalog but the specific episode does not
        (e.g. provider lags a freshly-aired E99). File is still moved under
        the labeled season, named with the configured default prefix.
        """
        video = tmp_path / "Show.S01E99.mkv"
        video.touch()

        api_episodes = {(1, 1): {"title": "La Fin", "still_path": ""}}
        result = match_episode_files([video], api_episodes, allow_synthetic_rename=True)

        assert len(result) == 1
        assert result[video]["api_title"] == "Episode 99"
        assert result[video]["season"] == 1
        assert result[video]["episode"] == 99
        assert result[video]["fallback"] is True

    def test_unmatched_episode_uses_configured_default_name(self, tmp_path: Path) -> None:
        """episode_default_name overrides the "Episode" prefix in synthetic titles."""
        video = tmp_path / "Show.S01E99.mkv"
        video.touch()

        api_episodes = {(1, 1): {"title": "La Fin", "still_path": ""}}
        result = match_episode_files([video], api_episodes, episode_default_name="Épisode", allow_synthetic_rename=True)

        assert result[video]["api_title"] == "Épisode 99"
        assert result[video]["fallback"] is True

    def test_phantom_season_remaps_to_max_season(self, tmp_path: Path) -> None:
        """Phantom labeled season + episode exists in max_season → remap with title.

        Covers parallel-numbering spin-offs: a torrent tagged S17E08 against
        a show whose catalog is S01..S04 is remapped to (S04, E08) when the
        provider actually has an episode 8 in its latest season. Metadata
        (title) from the provider is preserved.
        """
        video = tmp_path / "Show.S17E08.mkv"
        video.touch()

        # Catalog: S01..S04, each with E01..E08; labeled S17 is phantom.
        api_episodes = {
            (s, e): {"title": f"Ep S{s:02d}E{e:02d}", "still_path": ""} for s in range(1, 5) for e in range(1, 9)
        }
        result = match_episode_files([video], api_episodes, allow_synthetic_rename=True)

        assert len(result) == 1
        # File is remapped to the max season (4), keeping the episode number.
        assert result[video]["season"] == 4
        assert result[video]["episode"] == 8
        assert result[video]["api_title"] == "Ep S04E08"
        assert result[video]["fallback"] is False

    def test_phantom_season_no_remap_uses_synthetic_title(self, tmp_path: Path) -> None:
        """Phantom season + episode not in max_season → synthetic title, keeps labeled season."""
        video = tmp_path / "Show.S17E08.mkv"
        video.touch()

        # Catalog only has S04 with E01..E07 (E08 hasn't aired yet per the API).
        api_episodes = {(4, e): {"title": f"Ep E{e:02d}", "still_path": ""} for e in range(1, 8)}
        result = match_episode_files([video], api_episodes, allow_synthetic_rename=True)

        assert len(result) == 1
        # No remap possible → keep the labeled season, synthesize a title.
        assert result[video]["season"] == 17
        assert result[video]["episode"] == 8
        assert result[video]["api_title"] == "Episode 8"
        assert result[video]["fallback"] is True

    def test_direct_match_wins_over_phantom_heuristic(self, tmp_path: Path) -> None:
        """When the labeled (S, E) exists in the catalog, don't trigger remap."""
        video = tmp_path / "Show.S01E01.mkv"
        video.touch()

        api_episodes = {
            (1, 1): {"title": "Pilot S01", "still_path": ""},
            # S04E01 also exists — must NOT be chosen since S01E01 is a direct match.
            (4, 1): {"title": "S04 opener", "still_path": ""},
        }
        result = match_episode_files([video], api_episodes)

        assert result[video]["season"] == 1
        assert result[video]["api_title"] == "Pilot S01"
        assert result[video]["fallback"] is False

    def test_empty_api_episodes_triggers_plain_fallback(self, tmp_path: Path) -> None:
        """No catalog at all → synthetic title, labeled season preserved."""
        video = tmp_path / "Show.S03E05.mkv"
        video.touch()

        result = match_episode_files([video], {}, allow_synthetic_rename=True)

        assert result[video]["season"] == 3
        assert result[video]["episode"] == 5
        assert result[video]["api_title"] == "Episode 5"
        assert result[video]["fallback"] is True

    def test_unparseable_filename_excluded(self, tmp_path: Path) -> None:
        """Files without S/E pattern should be excluded."""
        video = tmp_path / "Movie.2024.mkv"
        video.touch()

        api_episodes = {(1, 1): {"title": "La Fin", "still_path": ""}}
        result = match_episode_files([video], api_episodes)

        assert len(result) == 0


# ---------------------------------------------------------------------------
# Episode renaming tests
# ---------------------------------------------------------------------------


class TestRenameEpisodes:
    """Tests for rename_episodes."""

    def test_renames_and_moves_to_season_dir(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Should rename and move file to Saison XX/."""
        video = tmp_path / "Show.S01E01.720p.mkv"
        video.write_text("video content")

        matched = {
            video: {"season": 1, "episode": 1, "api_title": "La Fin"},
        }

        count = rename_episodes(matched, tmp_path, patterns)

        assert count == 1
        expected = tmp_path / "Saison 01" / "S01E01 - La Fin.mkv"
        assert expected.exists()
        assert not video.exists()

    def test_moves_synthetic_title_fallback_to_season_dir(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Fallback entries (synthetic "Episode N" title) are moved like real ones.

        The file must land in Saison XX/ as "SxxExx - Episode N.ext" so verify
        doesn't block dispatch. The synthetic title is produced by
        ``match_episode_files`` from the configured ``episode_default_name``.
        """
        video = tmp_path / "Show.S17E08.FRENCH.1080p.mkv"
        video.write_text("video content")

        matched = {
            video: {"season": 17, "episode": 8, "api_title": "Episode 8", "fallback": True},
        }

        count = rename_episodes(matched, tmp_path, patterns)

        assert count == 1
        expected = tmp_path / "Saison 17" / "S17E08 - Episode 8.mkv"
        assert expected.exists()
        assert not video.exists()

    def test_renames_subtitles(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Should rename associated subtitle files."""
        video = tmp_path / "Show.S01E01.720p.mkv"
        video.write_text("video")
        sub_fr = tmp_path / "Show.S01E01.720p.fra.srt"
        sub_fr.write_text("subtitle fr")
        sub_en = tmp_path / "Show.S01E01.720p.en.srt"
        sub_en.write_text("subtitle en")

        matched = {
            video: {"season": 1, "episode": 1, "api_title": "La Fin"},
        }

        rename_episodes(matched, tmp_path, patterns)

        season_dir = tmp_path / "Saison 01"
        # Subtitles should be renamed with the same base name
        expected_fr = season_dir / "S01E01 - La Fin.fra.srt"
        expected_en = season_dir / "S01E01 - La Fin.en.srt"
        assert expected_fr.exists()
        assert expected_en.exists()

    def test_dry_run_no_rename(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Dry run should not move or rename files."""
        video = tmp_path / "Show.S01E01.720p.mkv"
        video.write_text("video")

        matched = {
            video: {"season": 1, "episode": 1, "api_title": "La Fin"},
        }

        count = rename_episodes(matched, tmp_path, patterns, dry_run=True)

        assert count == 1  # Counted but not moved
        assert video.exists()  # Still in original location
        assert not (tmp_path / "Saison 01").exists()

    def test_already_correctly_named(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Should count already-renamed episodes without moving them."""
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        video = season_dir / "S01E01 - La Fin.mkv"
        video.write_text("video")

        matched = {
            video: {"season": 1, "episode": 1, "api_title": "La Fin"},
        }

        count = rename_episodes(matched, tmp_path, patterns)
        assert count == 1
        assert video.exists()


# ---------------------------------------------------------------------------
# End-to-end test with realistic structure
# ---------------------------------------------------------------------------


class TestEpisodeRenameE2E:
    """End-to-end test with realistic TV show directory structure."""

    def test_full_rename_workflow(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Test complete workflow: season dirs → match → rename."""
        # Set up: show directory with torrent-named files
        show_dir = tmp_path / "Fallout (2024)"
        show_dir.mkdir()

        # Create video files with typical torrent naming
        for i in range(1, 5):
            (show_dir / f"Fallout.S01E{i:02d}.2160p.WEB-DL.DDP5.1.Atmos.DV.H265.mkv").write_text(f"ep{i}")
            # Add a subtitle
            (show_dir / f"Fallout.S01E{i:02d}.2160p.WEB-DL.DDP5.1.Atmos.DV.H265.fra.srt").write_text(f"sub{i}")

        # API episode data
        api_episodes = {
            (1, 1): {"title": "La Fin", "still_path": ""},
            (1, 2): {"title": "La Cible", "still_path": ""},
            (1, 3): {"title": "La Tête", "still_path": ""},
            (1, 4): {"title": "Les Goules", "still_path": ""},
        }

        # Step 1: Create season directories
        episodes = [{"season_number": 1, "episode_number": i} for i in range(1, 5)]
        season_dirs = create_season_dirs(show_dir, episodes, patterns)
        assert len(season_dirs) == 1
        assert (show_dir / "Saison 01").exists()

        # Step 2: Collect video files
        video_files = sorted(f for f in show_dir.iterdir() if f.is_file() and f.suffix.lower() == ".mkv")
        assert len(video_files) == 4

        # Step 3: Match files to API
        matched = match_episode_files(video_files, api_episodes)
        assert len(matched) == 4

        # Step 4: Rename
        count = rename_episodes(matched, show_dir, patterns)
        assert count == 4

        # Verify results
        season_dir = show_dir / "Saison 01"
        assert (season_dir / "S01E01 - La Fin.mkv").exists()
        assert (season_dir / "S01E02 - La Cible.mkv").exists()
        assert (season_dir / "S01E03 - La Tête.mkv").exists()
        assert (season_dir / "S01E04 - Les Goules.mkv").exists()

        # Subtitles renamed too
        assert (season_dir / "S01E01 - La Fin.fra.srt").exists()
        assert (season_dir / "S01E04 - Les Goules.fra.srt").exists()

        # Original files should be gone
        assert not any(f.suffix == ".mkv" for f in show_dir.iterdir() if f.is_file())

    def test_dry_run_no_changes(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Dry run should leave everything untouched."""
        show_dir = tmp_path / "Show"
        show_dir.mkdir()
        video = show_dir / "Show.S01E01.720p.mkv"
        video.write_text("video")

        episodes = [{"season_number": 1, "episode_number": 1}]
        create_season_dirs(show_dir, episodes, patterns, dry_run=True)

        api_episodes = {(1, 1): {"title": "Pilot", "still_path": ""}}
        video_files = [video]
        matched = match_episode_files(video_files, api_episodes)

        count = rename_episodes(matched, show_dir, patterns, dry_run=True)

        assert count == 1
        assert video.exists()  # Not moved
        assert not (show_dir / "Saison 01").exists()  # Not created

    def test_missing_api_episode_moved_with_synthetic_title(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
    ) -> None:
        """Episode with S/E in filename but absent from API is still moved.

        Gets a synthetic "Episode N" title (configurable prefix) and is flagged
        as fallback so NFO generation can skip it. The file lands under its
        labeled season — verify/dispatch don't block on a stranded root mkv.
        """
        show_dir = tmp_path / "Show"
        show_dir.mkdir()
        video_found = show_dir / "Show.S01E01.mkv"
        video_found.write_text("ep1")
        video_missing = show_dir / "Show.S01E99.mkv"
        video_missing.write_text("ep99")

        api_episodes = {(1, 1): {"title": "Pilot", "still_path": ""}}  # No S01E99
        matched = match_episode_files([video_found, video_missing], api_episodes, allow_synthetic_rename=True)

        # Both files are included — the missing one with a synthetic title.
        assert len(matched) == 2
        assert matched[video_missing]["api_title"] == "Episode 99"
        assert matched[video_missing]["fallback"] is True
        assert matched[video_found]["api_title"] == "Pilot"
        assert matched[video_found]["fallback"] is False

        rename_episodes(matched, show_dir, patterns)

        # Matched file: renamed with real title.
        assert (show_dir / "Saison 01" / "S01E01 - Pilot.mkv").exists()
        # Fallback file: moved to Saison 01/ with synthetic title.
        assert (show_dir / "Saison 01" / "S01E99 - Episode 99.mkv").exists()
        # Original root files are gone.
        assert not video_found.exists()
        assert not video_missing.exists()


# ---------------------------------------------------------------------------
# Hotfix episode-season-remap: rename never overwrites, remap only a phantom
# ---------------------------------------------------------------------------


class TestRenameNeverOverwrites:
    """``rename_episodes`` must leave both files when the destination exists."""

    def test_existing_destination_is_kept_and_source_stays(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A destination already on disk is never replaced: the collision is logged and skipped."""
        season_dir = tmp_path / "Saison 02"
        season_dir.mkdir()
        existing = season_dir / "S02E01 - Real Opener.mkv"
        existing.write_text("the real S02E01")
        incoming = tmp_path / "Show.S02E01.mkv"
        incoming.write_text("another release of the same episode")
        subtitle = tmp_path / "Show.S02E01.fra.srt"
        subtitle.write_text("subtitle of the incoming file")

        matched = {incoming: {"season": 2, "episode": 1, "api_title": "Real Opener"}}

        with caplog.at_level("WARNING"):
            count = rename_episodes(matched, tmp_path, patterns)

        assert count == 0
        assert existing.read_text() == "the real S02E01"
        assert incoming.read_text() == "another release of the same episode"
        # The sub rides with its video: it stays too, so the pair is not split.
        assert subtitle.exists()
        assert not (season_dir / "S02E01 - Real Opener.fra.srt").exists()
        assert "episode_rename_collision" in caplog.text

    def test_skipped_collisions_are_handed_back_to_the_caller(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Each skipped rename is returned as ``(source, destination)``; a renamed episode is not."""
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        existing = season_dir / "S01E01 - Pilot.mkv"
        existing.write_text("kept")
        duplicate = tmp_path / "Show.S01E01.REPACK.mkv"
        duplicate.write_text("duplicate")
        fresh = tmp_path / "Show.S01E02.mkv"
        fresh.write_text("fresh")
        matched = {
            duplicate: {"season": 1, "episode": 1, "api_title": "Pilot"},
            fresh: {"season": 1, "episode": 2, "api_title": "Second"},
        }
        skipped: list[tuple[Path, Path]] = []

        count = rename_episodes(matched, tmp_path, patterns, skipped=skipped)

        assert count == 1
        assert skipped == [(duplicate, existing)]

    def test_collision_keeps_the_source_sidecars(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """The skipped source keeps its NFO and thumb: the orphan cleanup must not run."""
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        (season_dir / "S01E01 - Pilot.mkv").write_text("kept")
        incoming = tmp_path / "Show.S01E01.mkv"
        incoming.write_text("incoming")
        sidecar_nfo = tmp_path / "Show.S01E01.nfo"
        sidecar_nfo.write_text("<episodedetails/>")

        rename_episodes({incoming: {"season": 1, "episode": 1, "api_title": "Pilot"}}, tmp_path, patterns)

        assert incoming.exists()
        assert sidecar_nfo.exists()

    def test_collision_is_also_reported_in_dry_run(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A dry run does not claim a rename the real run would refuse."""
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        (season_dir / "S01E01 - Pilot.mkv").write_text("kept")
        incoming = tmp_path / "Show.S01E01.mkv"
        incoming.write_text("incoming")

        with caplog.at_level("WARNING"):
            count = rename_episodes(
                {incoming: {"season": 1, "episode": 1, "api_title": "Pilot"}}, tmp_path, patterns, dry_run=True
            )

        assert count == 0
        assert "episode_rename_collision" in caplog.text

    def test_existing_subtitle_destination_is_kept(
        self,
        tmp_path: Path,
        patterns: NamingPatterns,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A subtitle already under the new name is never replaced: both stay and the collision is logged."""
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        existing = season_dir / "S01E01 - Pilot.fra.srt"
        existing.write_text("already there")
        incoming = tmp_path / "Show.S01E01.mkv"
        incoming.write_text("video")
        subtitle = tmp_path / "Show.S01E01.fra.srt"
        subtitle.write_text("incoming subtitle")

        with caplog.at_level("WARNING"):
            rename_episodes({incoming: {"season": 1, "episode": 1, "api_title": "Pilot"}}, tmp_path, patterns)

        assert existing.read_text() == "already there"
        assert subtitle.read_text() == "incoming subtitle"
        assert "subtitle_rename_collision" in caplog.text


class TestPhantomRemapNeedsAbsentProviderSeason:
    """Pass 2 remaps a label only when the provider itself has no such season."""

    def test_season_listed_by_provider_is_not_remapped(self, tmp_path: Path) -> None:
        """S01 labelled, provider lists seasons 1 and 2, only season 2 fetched: no remap to season 2."""
        video = tmp_path / "Show.S01E01.mkv"
        video.touch()
        api_episodes = {(2, e): {"title": f"S2 title {e}", "still_path": ""} for e in range(1, 9)}

        result = match_episode_files([video], api_episodes, provider_seasons={1, 2}, allow_synthetic_rename=True)

        # Kept as itself: not turned into S02E01. The catalog lacks S01E01, so it falls to Pass 3.
        assert result[video]["season"] == 1
        assert result[video]["api_title"] == "Episode 1"
        assert result[video]["fallback"] is True

    def test_season_absent_from_provider_is_still_remapped(self, tmp_path: Path) -> None:
        """The parallel-numbering case (S17 label, catalog S01..S04) keeps its remap."""
        video = tmp_path / "Show.S17E03.mkv"
        video.touch()
        api_episodes = {(4, e): {"title": f"S4 title {e}", "still_path": ""} for e in range(1, 9)}

        result = match_episode_files([video], api_episodes, provider_seasons={1, 2, 3, 4}, allow_synthetic_rename=True)

        assert result[video]["season"] == 4
        assert result[video]["api_title"] == "S4 title 3"

    def test_unknown_provider_seasons_keep_the_legacy_remap(self, tmp_path: Path) -> None:
        """Callers that pass no season list (``None``) get the pre-existing behaviour."""
        video = tmp_path / "Show.S17E03.mkv"
        video.touch()
        api_episodes = {(4, e): {"title": f"S4 title {e}", "still_path": ""} for e in range(1, 9)}

        result = match_episode_files([video], api_episodes, allow_synthetic_rename=True)

        assert result[video]["season"] == 4


class TestDestinationTaken:
    """``_destination_taken`` tells a real clash from the same file seen under another name."""

    def test_missing_destination_is_free(self, tmp_path: Path) -> None:
        """No file at the destination: the rename may go on."""
        source = tmp_path / "a.mkv"
        source.write_text("a")

        assert _destination_taken(source, tmp_path / "b.mkv") is False

    def test_other_file_at_destination_is_a_clash(self, tmp_path: Path) -> None:
        """A different file at the destination is taken."""
        source = tmp_path / "a.mkv"
        source.write_text("a")
        dest = tmp_path / "b.mkv"
        dest.write_text("b")

        assert _destination_taken(source, dest) is True

    def test_same_file_under_the_destination_name_is_not_a_clash(self, tmp_path: Path) -> None:
        """A destination that is the source itself (a case-only rename on a case-insensitive disk) is free.

        A hard link stands in for the case-insensitive twin: same inode, two names.
        """
        source = tmp_path / "a.mkv"
        source.write_text("a")
        dest = tmp_path / "A.mkv.link"
        dest.hardlink_to(source)

        assert _destination_taken(source, dest) is False

    def test_identity_check_failure_counts_as_taken(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """When identity cannot be established, refusing the overwrite is the safe side."""
        source = tmp_path / "a.mkv"
        source.write_text("a")
        dest = tmp_path / "b.mkv"
        dest.write_text("b")

        def _boom(self: Path, other: Path) -> bool:
            """Simulate a failing stat."""
            raise OSError("stat failed")

        monkeypatch.setattr(Path, "samefile", _boom)

        assert _destination_taken(source, dest) is True


# ---------------------------------------------------------------------------
# Hotfix prod-library-nfd: a rename onto the same file keeps its NFO
# ---------------------------------------------------------------------------


# The accented title of Les Groos S02E04, written as a code point: its NFC and NFD
# spellings are the case under test, and the escape keeps the source in English.
_METRO = "M\u00e9tro"


def _normalization_insensitive(directory: Path) -> bool:
    """Whether *directory*'s filesystem treats NFC and NFD spellings as one name (APFS does).

    The probe lives in a private directory of its own: pytest-xdist workers collect this module
    at once, and a probe at a fixed path in *directory* is unlinked by one worker under another.
    """
    with tempfile.TemporaryDirectory(dir=directory) as private:
        probe = Path(private) / unicodedata.normalize("NFD", "\u00e9-probe")
        probe.write_text("probe")
        return (Path(private) / unicodedata.normalize("NFC", "\u00e9-probe")).exists()


class TestRenameOntoTheSameFileKeepsItsSidecars:
    """An NFD file renamed to its NFC name is renamed onto itself: its NFO is not a stale sibling."""

    @pytest.mark.skipif(
        not _normalization_insensitive(Path(tempfile.gettempdir())),
        reason="needs a normalization-insensitive filesystem (APFS), where NFD and NFC name one file",
    )
    def test_nfd_episode_keeps_the_nfo_of_its_nfc_name(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Les Groos E04 « Métro »: the NFD mkv and the NFC NFO are one stem; the NFO survives the rename."""
        season_dir = tmp_path / "Saison 02"
        season_dir.mkdir()
        video = season_dir / unicodedata.normalize("NFD", f"S02E04 - {_METRO}.mkv")
        video.write_text("video")
        nfo = season_dir / unicodedata.normalize("NFC", f"S02E04 - {_METRO}.nfo")
        nfo.write_text("<episodedetails/>")

        count = rename_episodes(
            {video: {"season": 2, "episode": 4, "api_title": _METRO}},
            tmp_path,
            patterns,
            remove_sibling=AllOurs().remover(RecordingJournal(), actor="scrape", detail="renamed"),
        )

        assert count == 1
        assert nfo.read_text() == "<episodedetails/>"
        # Video and NFO carry byte-identical stems (the indexer pairs them by exact stem):
        # NFC on APFS, which stores the spelling given, NFD on HFS+, which stores NFD.
        names = os.listdir(season_dir)
        assert sorted(unicodedata.normalize("NFC", n) for n in names) == [
            f"S02E04 - {_METRO}.mkv",
            f"S02E04 - {_METRO}.nfo",
        ]
        assert len({Path(n).stem for n in names}) == 1

    def test_sibling_that_is_the_new_sidecar_is_not_deleted(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Where the old and the new sidecar names are one file, the cleanup leaves it.

        A hard link stands for the normalization- or case-insensitive filesystem, where the
        old stem's NFO and the new stem's NFO are the same file: deleting the old name
        deletes the episode's NFO.
        """
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        video = season_dir / "S01E03 - Housewarming.mkv"
        video.write_text("video")
        new_nfo = season_dir / "S01E03 - The Housewarming.nfo"
        new_nfo.write_text("<episodedetails/>")
        old_nfo = season_dir / "S01E03 - Housewarming.nfo"
        old_nfo.hardlink_to(new_nfo)

        rename_episodes(
            {video: {"season": 1, "episode": 3, "api_title": "The Housewarming"}},
            tmp_path,
            patterns,
            remove_sibling=AllOurs().remover(RecordingJournal(), actor="scrape", detail="renamed"),
        )

        assert (season_dir / "S01E03 - The Housewarming.mkv").exists()
        assert new_nfo.read_text() == "<episodedetails/>"
        assert old_nfo.exists()

    def test_a_distinct_stale_sibling_is_still_deleted(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """The guard is identity, not name: a stale NFO that is another file still goes."""
        video = tmp_path / "Show.S01E01.mkv"
        video.write_text("video")
        stale = tmp_path / "Show.S01E01.nfo"
        stale.write_text("<episodedetails><uniqueid/></episodedetails>")

        remove = AllOurs().remover(RecordingJournal(), actor="scrape", detail="renamed")
        rename_episodes(
            {video: {"season": 1, "episode": 1, "api_title": "Pilot"}}, tmp_path, patterns, remove_sibling=remove
        )

        assert not stale.exists()

    def test_unknown_identity_keeps_both_sidecars(
        self, tmp_path: Path, patterns: NamingPatterns, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When identity cannot be established, neither sidecar is deleted nor overwritten."""
        season_dir = tmp_path / "Saison 01"
        season_dir.mkdir()
        video = season_dir / "Show.S01E01.mkv"
        video.write_text("video")
        old_nfo = season_dir / "Show.S01E01.nfo"
        old_nfo.write_text("old stem")
        new_nfo = season_dir / "S01E01 - Pilot.nfo"
        new_nfo.write_text("new stem")

        def _boom(self: Path, other: Path) -> bool:
            """Simulate a failing stat."""
            raise OSError("stat failed")

        monkeypatch.setattr(Path, "samefile", _boom)
        rename_episodes(
            {video: {"season": 1, "episode": 1, "api_title": "Pilot"}},
            tmp_path,
            patterns,
            remove_sibling=AllOurs().remover(RecordingJournal(), actor="scrape", detail="renamed"),
        )

        assert old_nfo.read_text() == "old stem"
        assert new_nfo.read_text() == "new stem"


@pytest.mark.parametrize(
    ("name", "season", "episode", "may"),
    [
        ("S01E12 - A.mkv", 1, 12, True),
        ("S01E12 - A.mkv", 1, 5, False),
        ("S01E12-S01E14 - A.1080p.x264.mkv", 1, 13, True),
        ("S01E12-S01E14 - A.1080p.x264.mkv", 1, 40, False),
        ("S01E12-S01E14 - A.mkv", 2, 13, False),
        ("S01E12E14.mkv", 1, 14, True),
        ("S01E12E14.mkv", 1, 13, False),
        ("S01E10-05.mkv", 1, 7, True),
        ("1x01-1x03.mkv", 1, 2, True),
        ("Season 1 Episode 1 & Episode 3.mkv", 1, 2, True),
        ("Featurette.mkv", 1, 1, False),
    ],
)
def test_a_name_nobody_reads_for_sure_may_hold_what_it_spans(name: str, season: int, episode: int, may: bool) -> None:
    """What a name holds for sure is believed; else every number between the lowest and the highest it writes."""
    assert may_hold_episodes(name, season, [episode]) is may


def test_what_follows_the_number_is_the_title() -> None:
    """The title of a companion is read after its episode, whatever comes before."""
    assert title_after_episode("Orbit S01E12 - Five") == " - Five"
    assert title_after_episode("1x12") == ""
    assert title_after_episode("poster") is None
