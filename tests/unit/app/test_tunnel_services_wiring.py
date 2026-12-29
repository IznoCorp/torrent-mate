"""The composition root hands the card reads the staging's directories (row 529, review r1).

``CardReads`` reads a card's kind and series-ness from the directory its folder was opened in once the folder
has left the disk. ``test_card_reads.py`` builds the reads by hand with those directories, so it proves the
read and not the link: a composition that stops passing them restores « Film » on the sheet of a gone-folder
release with every unit test green. This builds the services the way the application does and reads the reads.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from personalscraper.app.composition import _build_tunnel_services
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.read_model import Acquisition
from personalscraper.app.tunnels.remarks import keep_remarks
from personalscraper.conf.models.config import Config
from personalscraper.reports.reasons import StepReason, StepReasonCode


def _config() -> Config:
    """Build a configuration whose staging has a film, a show and an ingest directory.

    Returns:
        The validated configuration.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": "/tmp/torrents",
                "staging_dir": "/tmp/staging",
                "data_dir": "/tmp/.data",
            },
            "disks": [{"id": "disk_a", "path": "/tmp/disk_a", "categories": ["movies"]}],
            "staging_dirs": [
                {"id": 1, "name": "movies", "file_type": "movie"},
                {"id": 2, "name": "tvshows", "file_type": "tvshow"},
                {"id": 97, "name": "temp", "file_type": None, "role": "ingest"},
            ],
        }
    )


def test_the_card_reads_get_the_staging_directories_by_kind() -> None:
    """The reads the services open know which directories file films and which file shows."""
    services = _build_tunnel_services(_config(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), None)

    reads = services.cards()

    assert reads._lost is not None and reads._lost._corrected is not None  # type: ignore[attr-defined]
    gone_from_shows = Tunnel(
        id=TunnelId("t-show"), created_at=1, updated_at=1, staging_path="/tmp/staging/002-TVSHOWS/Nothing.Named"
    )
    gone_from_films = Tunnel(
        id=TunnelId("t-film"), created_at=1, updated_at=1, staging_path="/tmp/staging/001-MOVIES/Nothing.Named"
    )
    assert reads._directory_of(gone_from_shows.staging_path) in reads._show_dirs
    assert reads._kind_left(gone_from_films) is TunnelKind.MOVIE
    assert reads._kind_left(gone_from_shows) is None


def test_the_card_reads_name_a_failed_correction_by_its_folder_s_sheet(tmp_path: Path) -> None:
    """A show's folder that took the chosen show's name is named by the show its sheet still is."""
    services = _build_tunnel_services(_config(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), None)
    folder = tmp_path / "Maid (2021)"
    folder.mkdir()
    (folder / "tvshow.nfo").write_text(
        '<tvshow><title>The Virtues</title><uniqueid type="tvdb">357616</uniqueid></tvshow>', encoding="utf-8"
    )
    correction = Tunnel(
        id=TunnelId("t-show"),
        created_at=1,
        updated_at=1,
        staging_path=str(folder),
        filed_path=str(folder),
        media_key="tvdb:357616",
    )
    correction.advance(Rung.SCRAPE, 2)

    assert services.cards()._kept_title(correction) == "The Virtues"


def test_the_card_reads_name_a_medium_identified_otherwise_by_its_staged_sheet(tmp_path: Path) -> None:
    """Asked « Autumn Quarry », identified as « Harbour Lights »: the staged folder's own sheet names and draws it."""
    folder = tmp_path / "001-MOVIES" / "Harbour Lights (2020)"
    folder.mkdir(parents=True)
    poster = "https://image.tmdb.org/t/p/original/harbour.jpg"
    (folder / "Harbour Lights.nfo").write_text(
        "<movie><title>Harbour Lights, the film</title><uniqueid type='tmdb'>7000002</uniqueid>"
        f"<thumb aspect='banner'>https://image.tmdb.org/b.jpg</thumb><thumb aspect='poster'>{poster}</thumb></movie>",
        encoding="utf-8",
    )
    services = _build_tunnel_services(_config(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), None)
    reads = services.cards()
    reads._acquisitions = MagicMock()
    reads._acquisitions.acquisition.return_value = Acquisition(
        wanted_id=1,
        title="Autumn Quarry",
        kind=TunnelKind.MOVIE,
        status="grabbed",
        enqueued_at=1,
        media_key="tmdb:7000001",
        poster="https://image.tmdb.org/t/p/original/autumn.jpg",
    )
    tunnel = Tunnel(
        id=TunnelId("t-other"),
        created_at=1,
        updated_at=1,
        wanted_id=1,
        media_key="tmdb:7000002",
        staging_path=str(folder),
        rung=Rung.DISPATCH,
    )

    card = reads._tunnel_card(tunnel)

    assert (card.title, card.poster, card.media_key) == ("Harbour Lights, the film", poster, "tmdb:7000002")
    assert card.asked_for == "Autumn Quarry"


def test_the_card_reads_get_what_a_scrape_left(tmp_path: Path) -> None:
    """What the scrape kept for a journey under the data directory is what its card is given."""
    config = _config()
    config.paths.data_dir = tmp_path
    services = _build_tunnel_services(config, MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), None)
    left = StepReason(StepReasonCode.SCRAPE_SUBTITLE_LEFT, {"files": ["Subs/eng.srt"]})
    keep_remarks(tmp_path, TunnelId("t-film"), "Copper Meridian (1950)", [left])

    reads = services.cards()

    named = StepReason(left.code, {"name": "Copper Meridian (1950)", "files": ["Subs/eng.srt"]})
    assert reads._remarks is not None and reads._remarks(TunnelId("t-film")) == (named,)
    assert reads._remarks(TunnelId("t-other")) == ()
