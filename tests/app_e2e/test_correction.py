"""« Corriger » a film already filed: from its sheet and from « À traiter », the choice reaches the server.

The replay of 2026-12-28 found both ends broken where the mocks were green (D2): the server moves the decision
of a filed medium to its library folder and names no staged medium for it, so the screen opened on a folder
nothing waited on, and every choice was refused by the client itself, no request leaving.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

import pytest

from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import TunnelAction, TunnelJob
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelState
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

#: The film it is corrected to, as TMDB numbers it.
_MAGNOLIA = 334


@dataclass(frozen=True)
class _Filed:
    """The seeded film, filed under an identity a person chose.

    Attributes:
        config: The server's configuration.
        library: Its library folder.
        decision_id: Its decision, settled.
    """

    config: Config
    library: Path
    decision_id: int

    def decision(self) -> tuple[str, dict[str, object], str]:
        """Read its decision.

        Returns:
            Its status, its choice and its folder.
        """
        with closing(sqlite3.connect(self.config.app_db_path)) as conn:
            status, resolution, folder = conn.execute(
                "SELECT status, resolution_json, staging_path FROM scrape_decision WHERE id = ?", (self.decision_id,)
            ).fetchone()
        return status, json.loads(resolution), folder

    def correction(self) -> tuple[Tunnel, list[TunnelJob]]:
        """Read the tunnel that corrects it.

        Returns:
            The tunnel and what is asked of it.
        """
        store = AppStore(self.config.app_db_path)
        try:
            [tunnel] = [one for one in store.tunnels.filed_into(str(self.library)) if one.id != TunnelId("filed-heat")]
            return tunnel, [request.tunnel_job for request in store.runs.open_for_tunnel(tunnel.id)]
        finally:
            store.close()


@pytest.fixture
def filed(app_server: AppServer, test_config: Config, tmp_path: Path) -> _Filed:
    """File the seeded film: its tunnel done in its library folder, its decision settled by a person.

    Args:
        app_server: The running server, whose databases are written beside it.
        test_config: Its configuration.
        tmp_path: The test's directory.

    Returns:
        The film.
    """
    staged = test_config.paths.staging_dir / "001-MOVIES" / "Heat (1995)"
    library = tmp_path / "disk" / "films" / "Heat (1995)"
    library.mkdir(parents=True)
    (library / "Heat (1995).mkv").write_bytes(b"x")
    writer = DecisionWriter(test_config.app_db_path)
    decision_id = writer.upsert(staged, "movie", "Heat", 1995, "mid_band", "[]", "run-1")
    assert decision_id is not None
    assert writer.resolve(decision_id, "tmdb", 949)
    tunnel = Tunnel(
        id=TunnelId("filed-heat"),
        created_at=1000,
        updated_at=1000,
        info_hash="b" * 40,
        media_key="movie:tmdb:949",
        release_name="Heat.1995.1080p",
        staging_path=str(staged),
    )
    tunnel.advance(Rung.DISPATCH, 1100)
    tunnel.filing_complete(str(library), 1150)
    tunnel.advance(Rung.PLEX, 1200)
    tunnel.done(1300)
    store = AppStore(test_config.app_db_path)
    try:
        store.tunnels.save(tunnel)
    finally:
        store.close()
    return _Filed(test_config, library, decision_id)


def _correct_from_the_sheet(server: AppServer, page: Page, filed: _Filed) -> None:
    """Open the film's sheet and tap « Corriger »: the candidates screen opens on its library folder.

    Args:
        server: The server.
        page: The page.
        filed: The film.
    """
    page.goto(server.origin + "/media/tmdb/949")
    with page.expect_response(lambda response: response.url.endswith("/reopen")) as reopened:
        page.locator("[data-decision-correct]").click()
    assert reopened.value.json()["folder"] == str(filed.library)
    page.locator(f'[data-key="resolution:{filed.library}"]').wait_for()
    assert unquote(page.url).endswith(f"/resolution/{filed.library}")


def _magnolia_is_asked(filed: _Filed, via: str) -> None:
    """Check that the server took the choice: the decision settled with it, the correction sent to its scrape.

    Args:
        filed: The film.
        via: How the medium was reached.
    """
    status, choice, folder = filed.decision()
    assert (status, folder) == ("resolved", str(filed.library))
    assert choice == {"provider": "tmdb", "provider_id": _MAGNOLIA, "via": via, "title": "Magnolia"}
    tunnel, asked = filed.correction()
    assert (tunnel.state, tunnel.rung) == (TunnelState.QUEUED, Rung.SCRAPE)
    assert asked == [TunnelJob(TunnelAction.RESUME, tunnel.id)]


def test_a_filed_film_is_corrected_with_a_candidate_from_its_sheet(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """Sheet, « Corriger », a candidate chosen: the resolve leaves once the undo has passed, and is taken."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)

    candidate = page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]')
    candidate.wait_for()
    with page.expect_response(lambda response: response.url.endswith("/resolve")) as resolved:
        candidate.click()

    assert resolved.value.status == 200
    page.get_by_text("identified").first.wait_for()
    _magnolia_is_asked(filed, "pick")


def test_a_filed_film_is_corrected_by_hand_from_what_waits(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« À traiter », « Résoudre », a search by hand: the association reaches the decision of the filed film."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    page.goto(app_server.origin + "/acquisition?tab=todo")

    page.locator("[data-resolution]").first.click()
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').wait_for()
    page.locator("[data-manual]").click()
    result = (
        page.locator("[data-add]")
        .filter(has_text="Magnolia")
        .or_(page.locator("[data-part='card']").filter(has_text="Magnolia").locator("[data-add]"))
    )
    result.first.wait_for()
    with page.expect_response(lambda response: response.url.endswith("/resolve")) as resolved:
        result.first.click()

    assert resolved.value.status == 200
    page.get_by_text("identified").first.wait_for()
    _magnolia_is_asked(filed, "search_override")
