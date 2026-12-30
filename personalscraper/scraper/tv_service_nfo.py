"""Episode NFO generation mixin for the TV scrape flow.

Extracted from :mod:`personalscraper.scraper.tv_service` in Phase 27.2 to bring
the parent module below the 800 non-blank LOC soft ceiling
(``scripts/check-module-size.py``).

Contains the episode-NFO generation methods previously on
:class:`TvServiceMixin`: NFO write, xref augmentation of existing NFOs,
and episode thumbnail download. Behaviour is unchanged — verbatim move.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from personalscraper.logger import get_logger
from personalscraper.nfo_utils import episode_nfo_usable_or_unreadable, read_episode_nfo_roots
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from personalscraper.scraper.episode_manager import RELEASED_AS, episode_file_stem, titled_with_part
from personalscraper.scraper.nfo_generator import NFOGenerator
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.naming_patterns import NamingPatterns
    from personalscraper.scraper.artwork import ArtworkDownloader

log = get_logger("scraper")


def _episode_nfo_failed(season: int, episode: int, error: Exception) -> StepReason:
    """Give the code of an episode NFO that could not be written.

    Args:
        season: Season number.
        episode: Episode number (a season pack's first).
        error: What the write raised; only its class is kept.

    Returns:
        The reason.
    """
    return StepReason(
        StepReasonCode.SCRAPE_EPISODE_NFO_FAILED,
        {
            "part": MissingPart.EPISODE_NFO.value,
            "season": season,
            "episode": episode,
            "errorClass": type(error).__name__,
        },
    )


def _existing_nfo_verdict(nfo_path: Path, season: int, episode: int, reasons: list[StepReason]) -> bool | None:
    """Read an existing episode NFO's verdict: usable, unusable, or unreadable and kept (K-7).

    Unreadable is not unusable: an NFO the filesystem refuses to read may be a sheet written by hand,
    and the writer would replace it on a read it could not do. It is left as it is and reported.

    Args:
        nfo_path: The episode NFO's path.
        season: Season number.
        episode: Episode number (a season pack's first).
        reasons: Receives the unreadable NFO's code.

    Returns:
        ``True`` usable, ``False`` absent or unusable (to be written), ``None`` unreadable (left).
    """
    try:
        return episode_nfo_usable_or_unreadable(nfo_path)
    except OSError as exc:
        log.warning("episode_nfo_unreadable_kept", nfo=nfo_path.name, error=str(exc))
        reasons.append(
            StepReason(
                StepReasonCode.SCRAPE_EPISODE_NFO_UNREADABLE,
                {"season": season, "episode": episode, "errorClass": type(exc).__name__},
            )
        )
        return None


class TvServiceNfoMixin:
    """Episode NFO generation and thumbnail download methods.

    Extracted from :class:`TvServiceMixin` to keep the parent module
    under the 800-LOC soft ceiling. Composed into :class:`Scraper`
    alongside the other mixins via multiple inheritance.
    """

    patterns: NamingPatterns
    dry_run: bool
    _nfo: NFOGenerator
    _artwork: ArtworkDownloader
    _written: WrittenFiles

    def _augment_episode_nfo_with_xref(self, nfo_path: Path, info: dict[str, Any]) -> None:
        """Append missing xref ``<uniqueid>`` rows to an existing episode NFO.

        Thin delegate to
        :func:`personalscraper.scraper._xref.augment_episode_nfo_with_xref`.
        """
        from personalscraper.scraper._xref import augment_episode_nfo_with_xref  # noqa: PLC0415

        with self._written.rewriting(nfo_path):
            augment_episode_nfo_with_xref(nfo_path, info, dry_run=self.dry_run)

    def _download_episode_thumb(
        self,
        address: str,
        thumb_path: Path,
        video: Path,
        season: int,
        episode: int,
        reasons: list[StepReason],
    ) -> None:
        """Put an episode's image in place: its provider's, else one of the video.

        Args:
            address: Where the provider gives it; empty when it has none.
            thumb_path: Its place.
            video: The episode's file.
            season: Season number.
            episode: Episode number (a season pack's first).
            reasons: Receives why it is missing, or is the video's.
        """
        if not self.dry_run:
            reasons.extend(self._artwork.download_episode_image(address, thumb_path, video, season, episode)[1])

    def _generate_episode_nfos(
        self,
        matched: dict[Path, dict[str, Any]],
        show_dir: Path,
        show_data: dict[str, Any],
        reasons: list[StepReason] | None = None,
    ) -> list[str]:
        """Generate NFO files and download episode thumbnails.

        For each matched episode, creates an NFO file with metadata and
        downloads the TMDB still image as a thumbnail file. Episodes with
        conformant existing NFOs only get xref upgrade and thumbnail recovery (if missing).

        Args:
            matched: Dict from match_episode_files().
            show_dir: Path to the TV show directory.
            show_data: Full TMDB show details.
            reasons: Receives the code of each warning, in order.

        Returns:
            List of warning strings for any episode NFO write failures.
        """
        warnings: list[str] = []
        reasons = [] if reasons is None else reasons
        show_title = show_data.get("name", "")
        mpaa = NFOGenerator._extract_fr_rating(show_data, tv=True)
        networks = show_data.get("networks", [])
        studio = networks[0].get("name", "") if networks else ""

        for video_path, info in matched.items():
            season = info["season"]
            episode = info["episode"]
            api_title = info["api_title"]
            still_path = info.get("still_path", "")

            # Fallback entries (no provider record — synthetic "Episode N" title)
            # skip NFO/thumb generation: the file lands as "SxxExx - Episode N.mkv"
            # under its Saison XX/ dir so verify/dispatch don't block, but we refuse
            # to fabricate episode metadata.
            if info.get("fallback"):
                continue

            # Season packs, and any file covering several episodes (a double), get the
            # multi-episode NFO named to the SxxE01-Eyy range, the name its video has.
            if info.get("is_season_pack") or info.get("episode_end") not in (None, episode):
                pack_reasons: list[StepReason] = []
                warnings.extend(
                    self._generate_season_pack_nfo(
                        video_path, info, show_dir, show_title, mpaa, studio, reasons=pack_reasons
                    )
                )
                reasons.extend(pack_reasons)
                continue

            season_dir_name = self.patterns.format("season_dir", Season=season)
            new_stem = episode_file_stem(self.patterns, season, episode, titled_with_part(info))
            nfo_path = show_dir / season_dir_name / f"{new_stem}.nfo"
            thumb_name = self.patterns.format(
                "episode_thumb",
                Season=season,
                Episode=episode,
                EpisodeTitle=titled_with_part(info),
            )
            thumb_path = show_dir / season_dir_name / thumb_name

            # A non-conformant NFO (empty, unparseable, foreign root) is rewritten like an
            # absent one: skipping it would leave the episode without usable metadata. One that cannot
            # be read is left as it is (K-7).
            verdict = _existing_nfo_verdict(nfo_path, season, episode, reasons)
            if verdict is None:
                continue
            if verdict:
                # Phase 5.4 : upgrade-in-place. An NFO already on disk
                # may have been written by an earlier scrape that did
                # not yet have the xref IDs available — append the
                # ``<uniqueid type=xref>`` rows now without touching
                # the existing canonical (and never overwriting an
                # already-present xref value).
                #
                # The upgrade parses a single root: a multi-episode NFO (several roots) is
                # kept as it is, since attributing one episode's ids to it would be wrong.
                if len(read_episode_nfo_roots(nfo_path)) > 1:
                    log.debug("episode_nfo_xref_upgrade_skipped_multi_root", nfo=nfo_path.name)
                else:
                    self._augment_episode_nfo_with_xref(nfo_path, info)
                # Still download thumbnail if NFO exists but thumb doesn't
                filed_video = show_dir / season_dir_name / f"{new_stem}{video_path.suffix}"
                self._download_episode_thumb(still_path, thumb_path, filed_video, season, episode, reasons)
                continue

            # Propagate per-episode provider IDs originated by
            # ``_build_episode_map`` and surfaced via
            # ``match_episode_files`` (DEV #2 root cause). Empty values are
            # mapped to ``""`` so the NFO generator's own
            # "omit on blank" logic keeps producing well-formed XML when
            # an upstream provider had nothing to surface.
            episode_data = {
                "name": api_title,
                "showtitle": show_title,
                "id": info.get("tmdb_episode_id", ""),
                "tvdb_id": info.get("tvdb_episode_id", ""),
                "imdb_id": info.get("imdb_episode_id", ""),
                "season_number": season,
                "episode_number": episode,
                "overview": info.get("overview", ""),
                "air_date": info.get("air_date", ""),
                "mpaa": mpaa,
                "studio": studio,
                "crew": [],
                "still_path": still_path,
                RELEASED_AS: info.get(RELEASED_AS, ""),
            }

            # Stream info from the renamed video
            renamed_video = show_dir / season_dir_name / f"{new_stem}{video_path.suffix}"
            stream_info = None
            if renamed_video.exists():
                from personalscraper.scraper import scraper as scraper_api  # noqa: PLC0415

                stream_info = scraper_api.extract_stream_info(renamed_video)

            try:
                xml = self._nfo.generate_episode_nfo(episode_data, stream_info)
                if not self.dry_run:
                    nfo_path.parent.mkdir(parents=True, exist_ok=True)
                    self._nfo.write_nfo(xml, nfo_path)
            except Exception as e:
                log.warning("episode_nfo_failed", season=season, episode=episode, error=str(e), exc_info=True)
                warnings.append(f"episode_nfo_failed: season={season} episode={episode} reason={e}")
                reasons.append(_episode_nfo_failed(season, episode, e))

            # Download episode thumbnail
            self._download_episode_thumb(still_path, thumb_path, renamed_video, season, episode, reasons)

        return warnings

    def _generate_season_pack_nfo(
        self,
        video_path: Path,
        info: dict[str, Any],
        show_dir: Path,
        show_title: str,
        mpaa: str,
        studio: str,
        reasons: list[StepReason] | None = None,
    ) -> list[str]:
        """Write a single valid ``<episodedetails>`` NFO for a whole-season file.

        The ``SxxE01-Eyy`` RANGE is carried by the filename (Kodi and Plex read
        the span from there); the NFO holds one well-formed ``<episodedetails>``
        with the season-representative metadata and the canonical ``<uniqueid>``.
        A single root is used deliberately: a multi-``<episodedetails>`` file has
        several XML roots and is unparseable by the strict verify/augment readers
        (``ElementTree``), which would block dispatch. Idempotent: skips when a
        conformant NFO already exists.

        Args:
            video_path: The season-pack video file (pre-rename path).
            info: The season-pack match dict (carries the first episode's ids).
            show_dir: TV show root directory.
            show_title: Series title for the NFO ``showtitle``.
            mpaa: Content rating string.
            studio: Studio/network name.
            reasons: Receives the code of each warning, in order.

        Returns:
            Warning strings for any NFO write failure (empty on success).
        """
        warnings: list[str] = []
        reasons = [] if reasons is None else reasons
        season = info["season"]
        ep_start = info["episode"]
        ep_end = info["episode_end"]
        api_title = info["api_title"]
        season_dir_name = self.patterns.format("season_dir", Season=season)
        new_stem = episode_file_stem(self.patterns, season, ep_start, titled_with_part(info), ep_end)
        nfo_path = show_dir / season_dir_name / f"{new_stem}.nfo"
        if _existing_nfo_verdict(nfo_path, season, ep_start, reasons) is not False:
            return warnings

        renamed_video = show_dir / season_dir_name / f"{new_stem}{video_path.suffix}"
        stream_info = None
        if renamed_video.exists():
            from personalscraper.scraper import scraper as scraper_api  # noqa: PLC0415

            stream_info = scraper_api.extract_stream_info(renamed_video)

        episode_data = {
            "name": api_title,
            "showtitle": show_title,
            "id": info.get("tmdb_episode_id", ""),
            "tvdb_id": info.get("tvdb_episode_id", ""),
            "imdb_id": info.get("imdb_episode_id", ""),
            "season_number": season,
            "episode_number": ep_start,
            "overview": info.get("overview", ""),
            "air_date": info.get("air_date", ""),
            "mpaa": mpaa,
            "studio": studio,
            "crew": [],
            "still_path": info.get("still_path", ""),
            RELEASED_AS: info.get(RELEASED_AS, ""),
        }
        try:
            xml = self._nfo.generate_episode_nfo(episode_data, stream_info)
            if not self.dry_run:
                nfo_path.parent.mkdir(parents=True, exist_ok=True)
                self._nfo.write_nfo(xml, nfo_path)
        except Exception as e:  # fail-soft
            log.warning("episode_nfo_failed", season=season, episode=ep_start, error=str(e), exc_info=True)
            warnings.append(f"episode_nfo_failed: season={season} episode={ep_start} reason={e}")
            reasons.append(_episode_nfo_failed(season, ep_start, e))

        thumb_name = self.patterns.format(
            "episode_thumb_range",
            Season=season,
            EpisodeStart=ep_start,
            EpisodeEnd=ep_end,
            EpisodeTitle=api_title,
        )
        thumb_path = show_dir / season_dir_name / thumb_name
        self._download_episode_thumb(info.get("still_path", ""), thumb_path, renamed_video, season, ep_start, reasons)
        return warnings
