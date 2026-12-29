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
from personalscraper.app.tunnels.blocks import RungRefused
from personalscraper.app.tunnels.kernels import _media_key
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.steps import _step_error_details
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

#: The film it is corrected to, as TMDB numbers it.
_MAGNOLIA = 334

#: The film it is corrected to once the first is refused.
_FARGO = 275


@dataclass(frozen=True)
class _Filed:
    """The seeded film, filed under an identity a person chose.

    Attributes:
        config: The server's configuration.
        staged: The staging folder its decision was settled on.
        library: Its library folder.
        decision_id: Its decision, settled.
    """

    config: Config
    staged: Path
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

    def journeys(self) -> list[str]:
        """List the tunnels that filed or correct it.

        Returns:
            Their ids.
        """
        store = AppStore(self.config.app_db_path)
        try:
            return [str(one.id) for one in store.tunnels.filed_into(str(self.library))]
        finally:
            store.close()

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
    (library / "Heat.nfo").write_text(
        '<movie><title>Heat</title><uniqueid type="tmdb" default="true">949</uniqueid></movie>', encoding="utf-8"
    )
    writer = DecisionWriter(test_config.app_db_path)
    decision_id = writer.upsert(staged, "movie", "Heat", 1995, "mid_band", "[]", "run-1")
    assert decision_id is not None
    assert writer.resolve(decision_id, "tmdb", 949)
    tunnel = Tunnel(
        id=TunnelId("filed-heat"),
        created_at=1000,
        updated_at=1000,
        info_hash="b" * 40,
        media_key=_media_key("movie", library),  # as the scrape writes it,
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
    return _Filed(test_config, staged, library, decision_id)


def _correct_from_the_sheet(server: AppServer, page: Page, filed: _Filed) -> list[str]:
    """Open the film's sheet and tap « Corriger »: the candidates screen opens, no way out of it but leaving.

    Args:
        server: The server.
        page: The page.
        filed: The film.

    Returns:
        The path of every write the page sends from the tap on, filled as they leave.
    """
    page.goto(server.origin + "/media/tmdb/949")
    writes: list[str] = []
    page.on("request", lambda request: writes.append(request.url) if request.method != "GET" else None)
    page.locator("[data-decision-correct]").click()
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').wait_for()
    assert unquote(page.url).endswith(f"/resolution/{filed.staged}")
    # « Laisser tel quel » says the folder waits aside on the machine, false of a film of the library.
    assert page.locator("[data-leave]").count() == 0
    return writes


def _nothing_changed(server: AppServer, page: Page, filed: _Filed, writes: list[str]) -> None:
    """Check that the film stays filed as it was: its verdict, its journey, no card, « Corriger » on its sheet.

    Args:
        server: The server.
        page: The page, or another one of the same session.
        filed: The film.
        writes: What the page sent since « Corriger ».
    """
    assert [one for one in writes if "/decisions/" in one and not one.endswith("/search")] == []
    status, choice, folder = filed.decision()
    assert (status, choice["provider_id"], folder) == ("resolved", 949, str(filed.staged))
    assert filed.journeys() == ["filed-heat"]
    page.goto(server.origin + "/acquisition?tab=todo")
    page.locator('[data-tab="todo"], [role="tab"]').first.wait_for()
    waiting = page.evaluate("async () => (await (await fetch('/api/v1/decisions/')).json()).pending")
    assert waiting == []
    assert page.locator("[data-resolution]").count() == 0
    page.goto(server.origin + "/media/tmdb/949")
    page.locator("[data-decision-correct]").wait_for()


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


@pytest.mark.parametrize("way_out", ["back", "elsewhere", "closed", "reloaded"])
def test_a_correction_opened_and_left_changes_nothing(
    app_server: AppServer, signed_in_page: Page, filed: _Filed, way_out: str
) -> None:
    """« Corriger » opened, then left by each way out: the film stays filed, its act on its sheet, no card.

    The replay of 2026-12-28 left it in « À traiter » as a film the scrape could not name, its sheet's act gone.
    """
    page = signed_in_page
    writes = _correct_from_the_sheet(app_server, page, filed)

    if way_out == "back":
        page.go_back()
    elif way_out == "elsewhere":
        page.goto(app_server.origin + "/media")
    elif way_out == "closed":
        page = page.context.new_page()
        signed_in_page.close()
    else:
        page.reload()
        page.locator("[data-resolve]").first.wait_for(state="detached")

    _nothing_changed(app_server, page, filed, writes)


def test_a_filed_film_is_corrected_by_hand_from_its_sheet(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """Sheet, « Corriger », a search by hand: the association reaches the decision of the filed film."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)

    page.locator("[data-manual]").click()
    page.get_by_text("Magnolia", exact=True).click()
    with page.expect_response(lambda response: response.url.endswith("/resolve")) as resolved:
        page.locator("[data-add]").click()

    assert resolved.value.status == 200
    page.get_by_text("identified").first.wait_for()
    _magnolia_is_asked(filed, "search_override")


def test_a_filed_film_is_corrected_by_hand_from_what_waits(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« À traiter », « Résoudre », a search by hand: the association reaches the decision of the filed film."""
    page = signed_in_page
    page.goto(app_server.origin + "/acquisition?tab=todo")
    # The version before re-opened it as the screen opened: its card stands until the watch cycle gives it back.
    reopened = page.evaluate(
        "async (path) => (await fetch(path, {method: 'POST'})).status", f"/api/v1/decisions/{filed.decision_id}/reopen"
    )
    assert reopened == 200
    page.reload()

    page.locator("[data-resolution]").first.click()
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').wait_for()
    page.locator("[data-manual]").click()
    page.get_by_text("Magnolia", exact=True).click()
    with page.expect_response(lambda response: response.url.endswith("/resolve")) as resolved:
        page.locator("[data-add]").click()

    assert resolved.value.status == 200
    page.get_by_text("identified").first.wait_for()
    _magnolia_is_asked(filed, "search_override")


def _refuse_its_scrape(filed: _Filed) -> None:
    """Stop the correction as its scrape does where another library folder bears the name it gives.

    Args:
        filed: The film.
    """
    refusal = RungRefused(
        "scrape failed: another library folder is named 'Magnolia (1999)'",
        code=RunErrorCode.LIBRARY_FOLDER_TAKEN,
        params={"folder": "Magnolia (1999)"},
        step_reason=StepReason(StepReasonCode.SCRAPE_LIBRARY_FOLDER_TAKEN, {"folder": "Magnolia (1999)"}),
    )
    tunnel, _asked = filed.correction()
    store = AppStore(filed.config.app_db_path)
    try:
        for request in store.runs.open_for_tunnel(tunnel.id):
            request.abandon(1400.0)
            store.runs.save(request)
        tunnel.advance(Rung.SCRAPE, tunnel.updated_at + 1)
        tunnel.block(BlockReason.STEP_ERROR, _step_error_details(refusal), tunnel.updated_at + 1)
        store.tunnels.save(tunnel)
    finally:
        store.close()


def test_a_correction_refused_for_a_name_taken_says_so_and_stays_on_the_film_it_left(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """The card names the folder in the way; the film's own sheet corrects again, the other film's opens nothing."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    with page.expect_response(lambda response: response.url.endswith("/resolve")):
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    _refuse_its_scrape(filed)

    page.goto(app_server.origin + "/acquisition?tab=todo")
    page.get_by_text("Another library folder is already named “Magnolia (1999)”").first.wait_for()

    page.goto(app_server.origin + "/media/tmdb/949?kind=movie")
    page.locator(f'[data-decision-correct="{filed.decision_id}"]').wait_for()
    with page.expect_response(lambda response: response.url.endswith("/decisions/")):
        page.goto(app_server.origin + f"/media/tmdb/{_MAGNOLIA}?kind=movie")
    page.get_by_role("heading", name="Magnolia").first.wait_for()
    assert page.locator("[data-decision-correct]").count() == 0


def test_a_film_whose_correction_was_refused_is_corrected_again_from_its_own_sheet(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """Refused, back to the sheet, « Corriger » again: another choice is taken, on the film's own library folder."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    with page.expect_response(lambda response: response.url.endswith("/resolve")):
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    refused, _asked = filed.correction()
    _refuse_its_scrape(filed)

    page.goto(app_server.origin + "/media/tmdb/949")
    page.locator('[data-decision-part="not-applied"]').wait_for()
    page.locator(f'[data-decision-correct="{filed.decision_id}"]').click()
    candidate = page.locator(f'[data-resolve][data-provider-id="{_FARGO}"]')
    candidate.wait_for()
    assert unquote(page.url).endswith(f"/resolution/{filed.library}")
    with page.expect_response(lambda response: response.url.endswith("/resolve")) as resolved:
        candidate.click()

    assert resolved.value.status == 200
    status, choice, folder = filed.decision()
    assert (status, choice["provider_id"], folder) == ("resolved", _FARGO, str(filed.library))
    store = AppStore(filed.config.app_db_path)
    try:
        [again] = [
            one
            for one in store.tunnels.filed_into(str(filed.library))
            if one.id not in (TunnelId("filed-heat"), refused.id)
        ]
        asked = [request.tunnel_job for request in store.runs.open_for_tunnel(again.id)]
        first = store.tunnels.get(refused.id)
    finally:
        store.close()
    assert (again.state, again.rung, again.media_key) == (TunnelState.QUEUED, Rung.SCRAPE, "tmdb:949")
    assert asked == [TunnelJob(TunnelAction.RESUME, again.id)]
    assert first is not None and first.state is TunnelState.DONE


def test_choose_stands_at_the_right_edge_of_a_candidate_with_no_synopsis(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """On a wide window too: the card's content was as wide as its words, « Choisir » in the middle of the card."""
    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    _correct_from_the_sheet(app_server, page, filed)
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').wait_for()

    gaps = page.locator('[data-part="card/pick"]').evaluate_all(
        "picks => picks.map(pick => pick.closest('.card').getBoundingClientRect().right"
        " - pick.getBoundingClientRect().right)"
    )

    assert len(gaps) == 3
    assert all(gap < 24 for gap in gaps), gaps
