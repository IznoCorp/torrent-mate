"""Two seasons of one show wait in one staged folder: an act on a card takes its own season, never the other's."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema

_CONTROL = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS})
_ACTS = pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")], ids=["abandon", "delete"])


class _Show:
    """A show whose seasons 4 and 5 each came with their own release, and each stopped before the filing.

    Attributes:
        folder: Its staged folder.
        media_id: Its id.
        services: The process's services.
    """

    def __init__(self, client: TestClient, config: Config) -> None:
        """Lay it.

        Args:
            client: The client whose services hold it.
            config: The configuration.
        """
        for one in config.staging_dirs:
            (config.paths.staging_dir / folder_name(one)).mkdir(parents=True, exist_ok=True)
        config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
        ensure_app_schema(config.app_db_path)
        entry = next(one for one in config.staging_dirs if one.file_type == "tvshow" and one.role is None)
        self.config = config
        self.client = client
        self.folder = config.paths.staging_dir / folder_name(entry) / "Owl (2020)"
        self.media_id = media_id_for(f"{folder_name(entry)}/Owl (2020)")
        self.services: AppServices = client.app.state.services  # type: ignore[attr-defined]
        for season in (4, 5):
            self._season(season)
        for name in ("tvshow.nfo", "poster.jpg"):
            (self.folder / name).write_bytes(b"x")

    def _season(self, season: int) -> None:
        """Lay a season, its journey stopped on a step.

        Args:
            season: Its number.
        """
        home = self.folder / f"Saison 0{season}"
        home.mkdir(parents=True)
        for episode in (1, 2):
            stem = f"S0{season}E0{episode} - Name"
            (home / f"{stem}.mkv").write_bytes(b"x" * (season * 10 + episode))
            for beside in (".fr.srt", ".nfo", "-thumb.jpg"):
                (home / f"{stem}{beside}").write_bytes(b"x")
        tunnel = Tunnel(
            id=TunnelId(f"season-{season}"),
            created_at=1000 + season,
            updated_at=1000,
            info_hash=str(season) * 40,
            release_name=f"Owl.S0{season}.1080p.WEB-GRP",
            staging_path=str(self.folder),
            brought_files=videos_brought(home),
        )
        tunnel.advance(Rung.VERIFY, 1100)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
        self.services.app_store.tunnels.save(tunnel)

    def files(self, below: Path | None = None) -> set[str]:
        """The files of a folder.

        Args:
            below: The folder; the show's by default.

        Returns:
            Their paths below it.
        """
        root = self.folder if below is None else below
        return {one.relative_to(root).as_posix() for one in root.rglob("*") if one.is_file()}

    def journey(self, season: int) -> Tunnel:
        """Read a season's journey.

        Args:
            season: Its number.

        Returns:
            It.
        """
        found = self.services.app_store.tunnels.get(TunnelId(f"season-{season}"))
        assert found is not None
        return found

    def shown(self, season: int | None = None) -> dict[str, Any]:
        """What the confirmation reads.

        Args:
            season: The season whose card is tapped; ``None`` as a page opened before the update asks.

        Returns:
            It.
        """
        params = {} if season is None else {"journeyId": f"season-{season}"}
        answer = self.client.get(f"/staging/media/{self.media_id}/copies", params=params)
        assert answer.status_code == 200, answer.text
        found: dict[str, Any] = answer.json()
        return found


@pytest.fixture
def show(v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Show:
    """The show, on a production instance."""
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    return _Show(v1_client(rights=_CONTROL), test_config)


@_ACTS
def test_a_page_opened_before_the_update_never_takes_the_neighbour(show: _Show, method: str, suffix: str) -> None:
    """It names no journey, and its confirmation listed the whole folder: refused, both seasons as they were."""
    held = show.files()

    answer = show.client.request(
        method, f"/staging/media/{show.media_id}{suffix}", json={"videos": show.shown()["videos"]}
    )

    left = show.files() if show.folder.is_dir() else set()
    assert left == held, (
        f"answered {answer.status_code}: {len(held - left)} files gone, season 5 is {show.journey(5).state}"
    )
    assert answer.status_code == 409
    assert [show.journey(one).state for one in (4, 5)] == [TunnelState.BLOCKED] * 2
