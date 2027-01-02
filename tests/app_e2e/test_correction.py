"""« Corriger » a film already filed: from its sheet and from « À traiter », the choice reaches the server.

The replay of 2026-12-28 found both ends broken where the mocks were green (D2): the server moves the decision
of a filed medium to its library folder and names no staged medium for it, so the screen opened on a folder
nothing waited on, and every choice was refused by the client itself, no request leaving.

A medium the library holds is corrected by what its sheet names, on its library folders, whatever was decided of it:
the files are read first, so its folder is on a disk that is there, and the choice gives back what was shown of them.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.supervisor.worker import request_run_row
from personalscraper.app.tunnels.blocks import RungRefused
from personalscraper.app.tunnels.kernels import _media_key
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.app.tunnels.steps import _step_error_details
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.sqlite import _fs_probe
from personalscraper.indexer.scanner._modes._item_stage import note_unidentified
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from collections.abc import Callable

    from playwright.sync_api import Page, Request, Response, Route

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

#: Where the files are read, and where the choice made on them is sent.
_IDENTITY = "/api/v1/library/identity"

#: « Corriger » on the seeded film's own sheet.
_CORRECT = '[data-library-correct="movie:tmdb:949"]'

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


def _chosen(sent: Request) -> bool:
    """Say whether a request is a choice made for a medium of the library.

    Args:
        sent: The request.

    Returns:
        Whether it is; the read of its files bears the same address.
    """
    return sent.method == "POST" and sent.url.endswith(_IDENTITY)


def _choice_answered(response: Response) -> bool:
    """Say whether a response answers a choice.

    Args:
        response: The response.

    Returns:
        Whether it does.
    """
    return _chosen(response.request)


@pytest.fixture
def filed(app_server: AppServer, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Filed:
    """File the seeded film: its tunnel done in its library folder, its decision settled by a person.

    Args:
        app_server: The running server, whose databases are written beside it.
        test_config: Its configuration.
        monkeypatch: The test's monkeypatch.

    Returns:
        The film.
    """
    test_config.pipeline.tunnels.enabled = True
    staged = test_config.paths.staging_dir / "001-MOVIES" / "Heat (1995)"
    disk = test_config.disks[0].path
    library = disk / test_config.category("movies").folder_name / "Heat (1995)"
    library.mkdir(parents=True)
    (library / "Heat (1995).mkv").write_bytes(b"x")
    (library / "Heat.nfo").write_text(
        '<movie><title>Heat</title><uniqueid type="tmdb" default="true">949</uniqueid></movie>', encoding="utf-8"
    )
    # ON A LIBRARY DISK THAT IS THERE, where the index says it is: the temporary directory is no volume of its own.
    probed = _fs_probe._is_mount_root
    monkeypatch.setattr(_fs_probe, "_is_mount_root", lambda path: path == str(disk) or probed(path))
    assert test_config.indexer.db_path is not None
    with closing(sqlite3.connect(test_config.indexer.db_path)) as index, index:
        index.execute("UPDATE disk SET mount_path = ? WHERE id = 1", (str(disk),))
        index.execute("UPDATE path SET rel_path = ? WHERE rel_path = 'films/X'", (str(library.relative_to(disk)),))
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
        kind=TunnelKind.MOVIE,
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
        # THE SUPERVISOR IS THERE, and nothing works: a choice's scrape starts at once.
        assert store.lease.claim(os.getpid(), "lane", time.time(), 600.0, lambda _pid: True) is not None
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
    page.locator(_CORRECT).click()
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').wait_for()
    assert unquote(page.url).endswith(f"/resolution/{filed.library}")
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
    assert [
        one for one in writes if ("/decisions/" in one and not one.endswith("/search")) or one.endswith(_IDENTITY)
    ] == []
    status, choice, folder = filed.decision()
    assert (status, choice["provider_id"], folder) == ("resolved", 949, str(filed.staged))
    assert filed.journeys() == ["filed-heat"]
    page.goto(server.origin + "/acquisition?tab=todo")
    page.locator('[data-tab="todo"], [role="tab"]').first.wait_for()
    waiting = page.evaluate("async () => (await (await fetch('/api/v1/decisions/')).json()).pending")
    assert waiting == []
    assert page.locator("[data-resolution]").count() == 0
    page.goto(server.origin + "/media/tmdb/949")
    page.locator(_CORRECT).wait_for()


def _magnolia_is_asked(filed: _Filed, via: str) -> None:
    """Check that the server took the choice: the decision settled with it, the correction sent to its scrape.

    Args:
        filed: The film.
        via: How the medium was reached.
    """
    status, choice, folder = filed.decision()
    assert (status, folder) == ("resolved", str(filed.library))
    # THE FILES THE SCREEN NAMED go with the choice: nothing proves the application wrote that sheet.
    former = choice.pop("former")
    assert isinstance(former, dict) and former["files"] == ["Heat.nfo"]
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
    with page.expect_response(_choice_answered) as resolved:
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


def _search_by_hand(page: Page) -> None:
    """Tap « Chercher manuellement » as a finger does, and wait for the search: the arbitration names the same film.

    Half under the bottom bar, it is scrolled by the click itself, to where « Corriger » was tapped: a tap on what has
    just come under the last one is refused.

    Args:
        page: The page, on the arbitration.
    """
    button = page.locator("[data-manual]")
    button.evaluate("(one) => one.scrollIntoView({ block: 'center' })")
    page.wait_for_timeout(1100)  # past CHAIN_MILLISECONDS (`lib/tap-guard.ts`)
    button.click()
    page.locator('[data-part="add/notice"]').wait_for()


def test_a_filed_film_is_corrected_by_hand_from_its_sheet(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """Sheet, « Corriger », a search by hand: the association reaches the decision of the filed film."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)

    _search_by_hand(page)
    page.get_by_text("Magnolia", exact=True).click()
    with page.expect_response(_choice_answered) as resolved:
        page.locator("[data-add]").click()

    assert resolved.value.status == 200
    page.get_by_text("identified").first.wait_for()
    _magnolia_is_asked(filed, "search_override")


def test_a_correction_by_hand_refused_leaves_the_reader_on_his_search(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """The refusal found him on the library's list, his search lost, to start again from the sheet."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    refusal = {"code": "library.folders_changed", "title": "Conflict", "status": 409, "detail": "changed", "params": {}}
    page.route(
        f"**{_IDENTITY}",
        lambda route: route.fulfill(status=409, json=refusal) if _chosen(route.request) else route.continue_(),
    )

    _search_by_hand(page)
    page.get_by_text("Magnolia", exact=True).click()
    searched = page.url
    page.locator("[data-add]").click()

    page.locator("#toastmsg", has_text="changed since they were shown").wait_for()
    page.locator("[data-add]").wait_for(state="hidden")
    page.wait_for_timeout(500)
    assert page.url == searched and "/add" in searched
    assert page.get_by_text("Magnolia", exact=True).first.is_visible()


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

    page.locator('[data-part="card/body"]').first.click()
    page.locator("[data-resolution]").first.wait_for()
    page.wait_for_timeout(700)
    page.locator("[data-resolution]").first.click()
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').wait_for()
    _search_by_hand(page)
    page.get_by_text("Magnolia", exact=True).click()
    with page.expect_response(_choice_answered) as resolved:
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
    with page.expect_response(_choice_answered):
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    _refuse_its_scrape(filed)

    page.goto(app_server.origin + "/acquisition?tab=todo")
    page.get_by_text("Another library folder is already named “Magnolia (1999)”").first.wait_for()

    page.goto(app_server.origin + "/media/tmdb/949?kind=movie")
    page.locator(_CORRECT).wait_for()
    with page.expect_response(lambda response: response.url.endswith("/decisions/")):
        page.goto(app_server.origin + f"/media/tmdb/{_MAGNOLIA}?kind=movie")
    page.get_by_role("heading", name="Magnolia").first.wait_for()
    assert page.locator('[data-part="decision/correct"]').count() == 0


def test_a_film_whose_correction_was_refused_is_corrected_again_from_its_own_sheet(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """Refused, back to the sheet, « Corriger » again: another choice is taken, on the film's own library folder."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    with page.expect_response(_choice_answered):
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    refused, _asked = filed.correction()
    _refuse_its_scrape(filed)

    page.goto(app_server.origin + "/media/tmdb/949")
    page.locator('[data-decision-part="not-applied"]').wait_for()
    page.locator(_CORRECT).click()
    candidate = page.locator(f'[data-resolve][data-provider-id="{_FARGO}"]')
    candidate.wait_for()
    assert unquote(page.url).endswith(f"/resolution/{filed.library}")
    with page.expect_response(_choice_answered) as resolved:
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


#: Within how long a choice whose page is gone, or hidden, is taken: under the seconds its « Undo » stands.
_TAKEN_WITHIN_S = 5.0

#: Reads what the application's own outbox keeps on the device.
_KEPT = """() => new Promise((done, failed) => {
  const opening = indexedDB.open("tm-outbox", 1);
  opening.onupgradeneeded = () => opening.result.createObjectStore("waiting", { keyPath: "key" });
  opening.onerror = () => failed(opening.error);
  opening.onsuccess = () => {
    const all = opening.result.transaction("waiting").objectStore("waiting").getAll();
    all.onsuccess = () => { opening.result.close(); done(all.result.length); };
  };
})"""

#: How long a control that has just appeared under the finger ignores a tap, and a margin.
_TAP_HEARD_AFTER_MS = 700

#: Says to the page that it is hidden, as a phone does when another application comes to the front.
_HIDE = """() => {
  Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}"""


def _until(reached: Callable[[], bool], within: float = _TAKEN_WITHIN_S) -> bool:
    """Wait for the server to come to something.

    Args:
        reached: Whether it has.
        within: How long it is given, in seconds.

    Returns:
        Whether it did in time.
    """
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if reached():
            return True
        time.sleep(0.1)
    return reached()


def _choose_magnolia(server: AppServer, page: Page, filed: _Filed) -> None:
    """Correct the film from its sheet, and read the choice said taken, its undo offered.

    Args:
        server: The server.
        page: The page.
        filed: The film.
    """
    _correct_from_the_sheet(server, page, filed)
    page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    page.locator("#toastundo").wait_for()


@pytest.mark.parametrize("way_out", ["reloaded", "elsewhere", "closed", "background", "offline"])
def test_a_choice_said_taken_reaches_the_server_whatever_becomes_of_the_page(
    app_server: AppServer, signed_in_page: Page, filed: _Filed, way_out: str
) -> None:
    """The choice waits out its « Undo »; the page gone or hidden meanwhile, it is sent all the same, once."""
    page = signed_in_page
    context = page.context
    _choose_magnolia(app_server, page, filed)

    if way_out == "reloaded":
        page.reload()
    elif way_out == "elsewhere":
        page.goto(app_server.origin + "/media")
    elif way_out == "background":
        page.evaluate(_HIDE)
    else:
        context.set_offline(way_out == "offline")
        page.close()
        context.set_offline(False)
        page = context.new_page()
        page.goto(app_server.origin + "/acquisition?tab=todo")

    assert _until(lambda: filed.decision()[1]["provider_id"] == _MAGNOLIA)
    # What a page left behind is asked again by the next one as it starts, and applied once.
    assert _until(lambda: page.evaluate(_KEPT) == 0)
    _magnolia_is_asked(filed, "pick")


def test_a_choice_undone_is_never_sent_whatever_becomes_of_the_page(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« Undo » tapped, then the page hidden and loaded again: the choice stays undone, nothing is kept of it."""
    page = signed_in_page
    _choose_magnolia(app_server, page, filed)
    writes: list[str] = []
    page.context.on("request", lambda request: writes.append(request.url) if _chosen(request) else None)

    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator("#toastundo").click()
    page.get_by_text("Choice undone").wait_for()
    page.evaluate(_HIDE)
    page.reload()
    page.locator('[role="tab"], nav').first.wait_for()

    assert page.evaluate(_KEPT) == 0
    assert writes == []
    assert filed.decision()[1]["provider_id"] == 949


#: Writes down, from here on, every sentence of the page that speaks of an ended session, however briefly it stood.
_HEAR_EXPIRY = """() => {
  window.heard = [];
  const ended = /session (has )?expired|no longer valid|session has ended|sign in again/i;
  const look = () => {
    for (const part of ["shell/connection-notice", "shell/connection-mark", "login/reason", "read-error"])
      for (const node of document.querySelectorAll(`[data-part="${part}"]`))
        if (!node.hidden && ended.test(node.textContent)) window.heard.push(node.textContent);
    const said = document.querySelector("#toastmsg")?.textContent ?? "";
    if (ended.test(said)) window.heard.push(said);
  };
  new MutationObserver(look).observe(document.body,
    { subtree: true, childList: true, characterData: true, attributes: true });
}"""


@pytest.mark.parametrize("viewport", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
@pytest.mark.parametrize("chosen", [True, False], ids=["after-a-choice", "alone"])
def test_a_sign_out_asked_for_is_never_said_an_expired_session(
    app_server: AppServer, signed_in_page: Page, filed: _Filed, chosen: bool, viewport: tuple[int, int]
) -> None:
    """The choice leaves with the sign-out, its reads refused behind it: the sign-in page gives no reason."""
    page = signed_in_page
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    if chosen:
        _choose_magnolia(app_server, page, filed)
        page.locator('[data-part="screen/back"]').click()
    else:
        page.goto(app_server.origin + "/media")
    page.evaluate(_HEAR_EXPIRY)
    # The reads a choice refreshes are answered once the session is over, as over a slow network.
    held: list[Route] = []
    over: list[bool] = []

    def answer(route: Route) -> None:
        """Hold a read until the sign-in page is up."""
        if route.request.method == "GET" and not over:
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/v1/**", answer)

    # BY THE KEYBOARD, which is never refused: a tap is while the panel slides in, and one lost to a late slide reads as
    # a sign-out that never ends.
    page.locator('[data-part="avatar"]').press("Enter")
    page.locator('[role="dialog"] [data-signout]').press("Enter")
    page.locator('[data-part="login"]').wait_for()
    over.append(True)
    for route in held:
        route.continue_()
    page.wait_for_timeout(1_000)

    assert page.evaluate("window.heard") == []
    assert page.locator('[data-part="login/reason"]:visible').count() == 0
    if chosen:
        _magnolia_is_asked(filed, "pick")


@pytest.mark.parametrize("noticed_by", ["a-read-in-flight", "the-next-tap"])
def test_a_session_that_ended_by_itself_is_said_so(
    app_server: AppServer, signed_in_page: Page, noticed_by: str
) -> None:
    """The session gone from the server while the page is open: the sign-in page comes up, and says why."""
    page = signed_in_page
    held: list[Route] = []
    over: list[bool] = []

    def answer(route: Route) -> None:
        """Hold the page's first reads, but the account's, until the session is over."""
        if noticed_by == "a-read-in-flight" and not over and "/auth/" not in route.request.url:
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/v1/**", answer)
    page.goto(app_server.origin + "/media")
    page.locator('[data-page="discover"]:visible').wait_for()
    if noticed_by == "the-next-tap":
        page.wait_for_load_state("networkidle")

    page.context.clear_cookies()
    over.append(True)
    for route in held:
        route.continue_()
    if noticed_by == "the-next-tap":
        # In the page, at once: a read of its own may bring the sign-in page up first, and take the button with it.
        page.evaluate("document.querySelector('[data-page=\"discover\"]')?.click()")

    page.locator('[data-part="login/reason"]:visible').wait_for()
    assert "expired" in page.locator('[data-part="login/reason"]').inner_text()
    assert bool(held) == (noticed_by == "a-read-in-flight")


def _sign_out(page: Page) -> None:
    """Sign out from the avatar's panel."""
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator('[data-part="avatar"]').click()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    page.locator('[role="dialog"] [data-signout]').click()
    page.locator('[data-part="login"]').wait_for()


def test_a_sign_out_asked_for_in_one_tab_ends_the_others_with_no_reason(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """The browser signs out: the other tab lands on the sign-in page at once, its own choice sent first."""
    page = signed_in_page
    other = page.context.new_page()
    page.goto(app_server.origin + "/media")
    _choose_magnolia(app_server, other, filed)
    other.evaluate(_HEAR_EXPIRY)

    _sign_out(page)

    other.locator('[data-part="login"]').wait_for(timeout=2_000)
    other.wait_for_timeout(2_000)
    assert other.evaluate("window.heard") == []
    assert other.locator('[data-part="login/reason"]:visible').count() == 0
    _magnolia_is_asked(filed, "pick")


def test_a_session_ended_from_elsewhere_is_said_so_in_every_tab(app_server: AppServer, signed_in_page: Page) -> None:
    """No tab of this browser asked for it: each says that its session is over."""
    page = signed_in_page
    tabs = [page, page.context.new_page()]
    for tab in tabs:
        tab.goto(app_server.origin + "/media")
        tab.locator('[data-page="discover"]:visible').wait_for()
        tab.wait_for_load_state("networkidle")

    assert page.request.post(app_server.origin + "/api/v1/auth/logout").ok

    for tab in tabs:
        tab.evaluate("document.querySelector('[data-page=\"discover\"]')?.click()")
        tab.locator('[data-part="login/reason"]:visible').wait_for()
        assert "expired" in tab.locator('[data-part="login/reason"]').inner_text()


def test_a_correction_stopped_past_its_new_sheet_leads_to_the_sheet_of_the_film_held_now(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« Voir la fiche » opened the former film: the card and its panel lead to the one the library holds."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    with page.expect_response(_choice_answered):
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    _refuse_its_scrape(filed)
    # As the scrape leaves the folder: its own sheet names the film chosen, a former file still beside it.
    (filed.library / "Heat.nfo").write_text(
        f'<movie><title>Magnolia</title><uniqueid type="tmdb" default="true">{_MAGNOLIA}</uniqueid></movie>',
        encoding="utf-8",
    )
    # AND AS IT TELLS THE INDEX, whose number the sheet's « Corriger » bears.
    assert filed.config.indexer.db_path is not None
    with closing(sqlite3.connect(filed.config.indexer.db_path)) as index, index:
        index.execute(
            "UPDATE media_item SET title = 'Magnolia', external_ids_json = ? WHERE title = 'Heat'",
            (json.dumps({"tmdb": {"series_id": str(_MAGNOLIA), "episode_id": None}}),),
        )
    tunnel, _asked = filed.correction()

    page.goto(app_server.origin + "/acquisition?tab=todo")
    page.locator(f'[data-mediasheet][data-provider-id="{_MAGNOLIA}"]').first.wait_for()
    assert page.locator('[data-mediasheet][data-provider-id="949"]').count() == 0

    page.goto(app_server.origin + f"/acquisition?tab=todo&panel=journey:{tunnel.id}")
    link = page.locator(f'button[data-mediasheet][data-provider-id="{_MAGNOLIA}"]', has_text=re.compile("sheet", re.I))
    link.wait_for()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    link.click()
    page.wait_for_url(f"**/media/tmdb/{_MAGNOLIA}*")
    page.locator(f'[data-library-correct="movie:tmdb:{_MAGNOLIA}"]').click()
    page.wait_for_url("**/resolution/**")
    assert unquote(page.url).endswith(f"/resolution/{filed.library}")


#: Writes down each « Corriger » the page draws, from its first instant on.
_HEAR_CORRECT = """() => {
  window.offered = [];
  new MutationObserver(() => {
    for (const act of document.querySelectorAll('[data-part="decision/correct"]')) window.offered.push(act.outerHTML);
  }).observe(document, { subtree: true, childList: true, attributes: true });
}"""


def test_correct_is_never_offered_then_taken_away_while_the_sheet_loads(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """The film chosen is not the library's yet: « Corriger » stood on its sheet for the time of a read, then left."""
    page = signed_in_page
    _correct_from_the_sheet(app_server, page, filed)
    with page.expect_response(_choice_answered):
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()
    tunnel, _asked = filed.correction()
    # As the scrape leaves the folder, the index not told yet: the card leads to a film the library does not hold.
    _refuse_its_scrape(filed)
    (filed.library / "Heat.nfo").write_text(
        f'<movie><title>Magnolia</title><uniqueid type="tmdb" default="true">{_MAGNOLIA}</uniqueid></movie>',
        encoding="utf-8",
    )
    # The sheet's own read takes its time, as over a slow network: held until the act awaited was seen, never a delay.
    # HELD BEFORE THE PANEL OPENS: the sheet is read ahead from there, and one read already leaves nothing to await.
    held: list[Route] = []
    page.route(f"**/api/v1/media/tmdb/{_MAGNOLIA}?*", held.append)
    page.goto(app_server.origin + f"/acquisition?tab=todo&panel=journey:{tunnel.id}")
    link = page.locator(f'button[data-mediasheet][data-provider-id="{_MAGNOLIA}"]', has_text=re.compile("sheet", re.I))
    link.wait_for()
    page.evaluate(_HEAR_CORRECT)
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    link.click()
    page.wait_for_url(f"**/media/tmdb/{_MAGNOLIA}*")
    # Laid out with the sheet, not before it: the act awaited is in the page, not yet in view.
    page.locator('[data-part="decision/correct-awaited"]').wait_for(state="attached")
    for route in held:
        route.continue_()
    page.unroute(f"**/api/v1/media/tmdb/{_MAGNOLIA}?*")
    page.locator('[data-part="decision/correct-awaited"]').wait_for(state="detached")
    page.locator('[data-part="decision"]').wait_for()

    assert page.evaluate("window.offered") == []


def test_the_sheet_says_what_it_could_not_read_and_reads_it_again(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """The decisions, the follows and the queue refused once: none is said to be empty, and each comes back at a tap.

    Args:
        app_server: The v1 server.
        signed_in_page: The operator's page.
        filed: The film filed, its decision settled.
    """
    page = signed_in_page
    down = json.dumps({"status": 500, "title": "x", "detail": "x", "code": "internal", "params": {}})

    asked: list[str] = []

    def refused(route: Route) -> None:
        """Answer as a server that failed.

        Args:
            route: What was asked.
        """
        asked.append(route.request.url.split("/api/v1")[1])
        route.fulfill(status=500, content_type="application/problem+json", body=down)

    beside = ("**/api/v1/decisions/", "**/api/v1/acquisition/followed*", "**/api/v1/acquisition/to-handle*")
    for address in beside:
        page.route(address, refused)
    page.goto(app_server.origin + "/media/tmdb/949?kind=movie")

    unread = page.locator('[data-part="decision/unread"]')
    unread.wait_for()
    assert page.locator('[data-part="decision/none"], [data-part="decision"]').count() == 0
    unread.locator(_CORRECT).wait_for()
    assert page.locator('[data-part="surface-error"]').count() == 2, "the decisions', and one for the two others"

    # THE MENU'S BADGES READ THE QUEUE AFTER THE PAGE, once more where it was refused: they have asked too.
    for _ in range(50):
        if asked.count("/acquisition/to-handle") > 1:
            break
        page.wait_for_timeout(100)
    assert asked.count("/acquisition/to-handle") == 2
    for address in beside:
        page.unroute(address)
    unread.locator('[data-part="surface-error/retry"]').click()
    page.locator('[data-part="decision"]').wait_for()
    # ASKED AGAIN AND NOT ANSWERED YET, they are no more « none » than before the tap.
    held: list[Route] = []
    for address in beside[1:]:
        page.route(address, held.append)
    page.locator('[data-part="surface-error/retry"]').click()
    page.locator('[data-part="surface-error/again"]').wait_for()
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    assert page.locator("[data-replacefilm]").count() == 0, "a replacement may be under way"
    assert len(held) == len(beside[1:])
    for route in held:
        route.continue_()
    page.wait_for_function("() => document.querySelector('[data-part=\"surface-error\"]') === null")
    page.locator("[data-replacefilm]").wait_for()
    assert page.locator(_CORRECT).count() == 1


def test_what_a_rescrape_came_to_is_said_after_the_page_is_loaded_again(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« Re-scraper les métadonnées », a reload: its end was never said. It is, once, with its cause."""
    page = signed_in_page
    page.goto(app_server.origin + "/media/tmdb/949")
    page.wait_for_timeout(_TAP_HEARD_AFTER_MS)
    with page.expect_response(lambda response: response.url.split("?")[0].endswith("/rescrape")) as asked:
        page.locator("[data-rescrape]").first.click()
    uid = asked.value.json()["runUid"]
    # The run ends as the worker ends it, the page closed on it meanwhile.
    page.goto("about:blank")
    with request_run_row(uid)(filed.config, "library-rescrape-item") as recorder:
        assert recorder is not None
        why = StepReason(
            StepReasonCode.SCRAPE_NFO_FAILED, {"name": "Heat", "errorClass": "PermissionError", "cause": "denied"}
        )
        recorder.record_counts({"fixed": 0, "skipped": 0, "errors": 1}, reasons=[why])

    page.goto(app_server.origin + "/media/tmdb/949")
    page.get_by_text("The refresh of “Heat” failed: ").first.wait_for()
    [kept] = json.loads(page.evaluate("() => localStorage.getItem('tm-asked-plex-checks')")).values()
    assert kept["told"], "it is owed no more"


def _a_run_writes(filed: _Filed) -> None:
    """Have a pipeline run at work, as one that writes the library.

    Args:
        filed: The film, for its server's configuration.
    """
    store = AppStore(filed.config.app_db_path)
    try:
        run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("another"), time.time())
        run.admit(os.getpid(), time.time())
        store.runs.insert(run)
    finally:
        store.close()


def test_a_correction_asked_behind_a_run_is_said_waiting_and_shown_on_the_film_s_page(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« Le scrape reprend » was said of a choice a run held back, and no page showed it waiting."""
    page = signed_in_page
    _a_run_writes(filed)
    _correct_from_the_sheet(app_server, page, filed)

    with page.expect_response(_choice_answered) as resolved:
        page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]').click()

    assert resolved.value.json()["queued"] is True
    page.locator("#toastmsg", has_text="Queued: identification of “Heat").wait_for()
    page.goto(app_server.origin + "/media/tmdb/949?kind=movie")
    page.locator('#view [data-part="queued-acts"]', has_text="Identification").wait_for()
    _magnolia_is_asked(filed, "pick")


def test_a_correction_screen_loaded_again_stays_on_a_film_no_decision_names(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """Reloaded, it said « Aucun média identifié » and offered « Ce n'est pas un média » over a film of the library."""
    page = signed_in_page
    with closing(sqlite3.connect(filed.config.app_db_path)) as conn, conn:
        conn.execute("DELETE FROM scrape_decision")
    _correct_from_the_sheet(app_server, page, filed)

    page.reload()

    candidate = page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]')
    candidate.wait_for()
    page.get_by_text("Heat.nfo").first.wait_for()
    assert page.locator("[data-not-media], [data-leave]").count() == 0
    with page.expect_response(_choice_answered) as resolved:
        candidate.click()
    assert resolved.value.status == 200
    page.get_by_text("identified").first.wait_for()
    tunnel, asked = filed.correction()
    assert (tunnel.rung, asked) == (Rung.SCRAPE, [TunnelJob(TunnelAction.RESUME, tunnel.id)])


def test_a_folder_the_scan_could_not_index_is_identified_from_the_library(
    app_server: AppServer, signed_in_page: Page, filed: _Filed
) -> None:
    """« Sans identité » lists what the scan saw and could not index; « Identifier » goes to its scrape."""
    page = signed_in_page
    nameless = filed.library.with_name("Home Video (2018)")
    nameless.mkdir()
    (nameless / "Home Video (2018).mkv").write_bytes(b"x")
    assert filed.config.indexer.db_path is not None
    with closing(sqlite3.connect(filed.config.indexer.db_path)) as index, index:
        note_unidentified(index, nameless, filed.config.disks[0].id, "movie", "no_id", 1000)
    page.goto(app_server.origin + "/media")

    page.locator('[data-part="library/unidentified"]').get_by_text("Home Video").first.wait_for(state="attached")
    page.locator('[data-part="library/unidentified"] summary').click()
    page.locator(f'[data-panel="unidentified:{nameless}"]').click()
    page.locator(f'[data-library-identify="{nameless}"]').click()
    candidate = page.locator(f'[data-resolve][data-provider-id="{_MAGNOLIA}"]')
    candidate.wait_for()
    with page.expect_response(_choice_answered) as resolved:
        candidate.click()

    assert (resolved.value.status, resolved.value.json()["queued"]) == (200, False)
    store = AppStore(filed.config.app_db_path)
    try:
        [journey] = store.tunnels.filed_into(str(nameless))
        asked = [request.tunnel_job for request in store.runs.open_for_tunnel(journey.id)]
    finally:
        store.close()
    assert (journey.rung, asked) == (Rung.SCRAPE, [TunnelJob(TunnelAction.RESUME, journey.id)])
