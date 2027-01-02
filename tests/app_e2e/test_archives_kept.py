"""A journey archives stop: its card names them and says why, and « Rerun » in its panel extracts them again."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import RungBlocked
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.steps import TunnelRunContext, run_tunnel
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from tests._real_archives import E02, damaged_at, rar3
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

_VIDEO = "Harbour.1999.1080p.WEB-GRP.mkv"
_WHOLE = rar3([(_VIDEO, E02)])


@pytest.fixture
def store(app_server: AppServer, test_config: Config) -> Iterator[AppStore]:
    """The running server's ``app.db``."""
    with closing(AppStore(test_config.app_db_path)) as opened:
        yield opened


def _run(store: AppStore, config: Config) -> None:
    """Run the journey as the supervisor does, with the real clean; the scrape, next, has no room."""

    def held(_tunnel: Tunnel, _medium: Path | None) -> Path | None:
        """Stop the journey once it is past its clean."""
        raise RungBlocked(BlockReason.LIBRARY_FULL, {}, "held")

    kernels = EngineKernels(
        config=config,
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
        registry=None,  # type: ignore[arg-type]
        torrent_client=None,
        acquire=None,
        destruction=AppDestructionJournal(config.app_db_path),
        filings=store.tunnels,
    )
    context = TunnelRunContext(
        tunnels=store.tunnels,
        kernels={Rung.CLEAN: kernels.clean, Rung.SCRAPE: held},
        data_dir=config.paths.data_dir,
        event_bus=EventBus(),
        writer_running=lambda: False,
    )
    run_tunnel(TunnelId("a"), context)


def test_an_archive_that_could_not_be_read_is_named_and_extracted_on_a_relaunch(
    app_server: AppServer, signed_in_page: Page, test_config: Config, store: AppStore
) -> None:
    """The archive is damaged: the card names it and says so. A good copy put in its place, one tap brings the film out.

    Card, tap, server, clean and archives are the real ones; only the steps after the clean are left out.
    """
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Harbour (1999)"
    folder.mkdir(parents=True)
    (folder / "film.rar").write_bytes(damaged_at(_WHOLE, _VIDEO))
    tunnel = Tunnel(id=TunnelId("a"), created_at=900, updated_at=900, info_hash="ab" * 20)
    tunnel.release_name, tunnel.rung, tunnel.staging_path = "Harbour.1999.1080p.WEB-GRP", Rung.CLEAN, str(folder)
    store.tunnels.save(tunnel)
    _run(store, test_config)

    page = signed_in_page
    page.goto(app_server.origin + "/acquisition")
    page.get_by_role("tab", name=re.compile("^To handle")).or_(
        page.get_by_role("button", name=re.compile("^To handle"))
    ).click()
    page.get_by_text(re.compile("film\\.rar: archive not extracted.*could not be read in full")).first.wait_for()
    (folder / "film.rar").write_bytes(_WHOLE)
    # « Rerun » leads the card's panel.
    page.locator('[data-part="card/body"]').click()
    page.get_by_role("button", name="Rerun").first.wait_for()
    page.wait_for_timeout(700)
    with page.expect_response(lambda response: response.request.method == "POST") as answer:
        page.get_by_role("button", name="Rerun").first.click()
    assert answer.value.ok, answer.value.text()

    _run(store, test_config)

    assert {one.name: one.read_bytes() for one in folder.iterdir()} == {_VIDEO: E02}
    after = store.tunnels.get(TunnelId("a"))
    assert after is not None and after.rung is Rung.SCRAPE
