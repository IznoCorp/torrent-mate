"""A medium deleted after one of its NFO files was corrected outside the application.

The index still holds the folder under the identifier it had when it was read. A folder whose NFO now names another
title is kept and said, before the confirmation and after it; where it is the only one, nothing is offered but to close.
The titles, the folders and the token are invented, and every file stands under the test's own temporary directory.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.app import composition
from personalscraper.conf.models.config import Config
from personalscraper.indexer.destructive_journal import INTENT_PREFIX, list_recent
from personalscraper.indexer.events import LibraryItemsDeleted
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.panel_world import screen
from tests.app_e2e.several_world import Downloads, streaming
from tests.unit.app.library.plex_fakes import FakePlex

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

_TWO: Final = "Quiet Harbour"
_OTHER: Final = "Quiet Harbour [UNCUT]"
_LONE: Final = "Paper Lanterns"
_KEPT_WHY: Final = "because its NFO file names another title"


@pytest.fixture
def plex(test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakePlex:
    """Give the server a media root it may delete under, and a Plex that records what it is asked.

    Args:
        test_config: The configuration the server is built on.
        tmp_path: The test's directory.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The Plex, its one section the media root.
    """
    root = tmp_path / "Disk1" / "medias"
    root.mkdir(parents=True)
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    fake = FakePlex({str(root): "1"})
    monkeypatch.setattr(composition, "PlexClient", lambda *_: fake)
    monkeypatch.setenv("PLEX_TOKEN", "invented-token")
    return fake


def _folder(root: Path, name: str, identifier: str) -> Path:
    """Write a film's folder, its NFO naming an identifier."""
    folder = root / "films" / name
    folder.mkdir(parents=True)
    (folder / "movie.mkv").write_bytes(b"x")
    (folder / f"{name}.nfo").write_text(f'<movie><uniqueid type="tmdb">{identifier}</uniqueid></movie>')
    return folder


def test_a_corrected_folder_is_kept_and_said_by_every_screen(
    plex: FakePlex, app_server: AppServer, browser: Browser, test_config: Config, tmp_path: Path
) -> None:
    """Of two folders the corrected one stays; a lone corrected folder is not offered to deletion."""
    root = tmp_path / "Disk1" / "medias"
    play = streaming(test_config, Downloads())
    with play.library() as index:
        index.conn.execute("UPDATE disk SET mount_path = ? WHERE id = 1", (str(root),))
        two = index.item(_TWO, tmdb="5", year=2020)
        index.movie_file(two, f"films/{_TWO}")
        index.movie_file(two, f"films/{_OTHER}")
        index.movie_file(index.item(_LONE, tmdb="11", year=2019), f"films/{_LONE}")
    # Corrected outside the application, after the index read them: 77 and 12 where it holds 5 and 11.
    gone, stays, lone = _folder(root, _TWO, "5"), _folder(root, _OTHER, "77"), _folder(root, _LONE, "12")

    with screen(browser, app_server, app_server.owner_session, "delete-corrected") as view:
        view.go("/media/tmdb/5?kind=movie")
        view.tap("[data-del]")
        view.until(f"Delete “{_TWO}”?", _KEPT_WHY, f"films/{_OTHER}")
        view.keep("two-confirm")
        view.page.get_by_role("button", name="Delete", exact=True).last.click()
        view.until(f"“{_TWO}” deleted.", "Deleted, except what belongs to another title", f"films/{_OTHER}")
        view.keep("two-deleted")
        # Without a reload, once the event reaches the page: this lane's server publishes to no stream.
        play.tell(LibraryItemsDeleted(media_count=1))
        view.until("All3", "3 shown out of 3", gone=("held by several folders",))
        view.go("/media")
        view.until(_LONE, "3 shown out of 3", gone=(_TWO, "held by several folders"))
        view.keep("two-library")

        view.go("/media/tmdb/11?kind=movie")
        view.tap("[data-del]")
        view.until(f"“{_LONE}” would be kept", "Its folder holds another title, according to its NFO file")
        view.keep("lone-kept")
        assert view.page.get_by_role("button", name="Delete", exact=True).count() == 0
        view.page.get_by_role("button", name="Close", exact=True).last.click()
        view.go("/media")
        view.until(_LONE, "3 shown out of 3")

    assert not gone.exists()
    assert (stays / "movie.mkv").exists() and (lone / "movie.mkv").exists()
    # Plex was asked about the folder that went, and about no other.
    asked = {target for call, target in plex.calls if call == "refresh"}
    assert asked and all(_OTHER not in target and _LONE not in target for target in asked)
    assert test_config.indexer.db_path is not None
    with closing(sqlite3.connect(test_config.indexer.db_path)) as conn:
        titles = {row[0] for row in conn.execute("SELECT title FROM media_item")}
    assert _LONE in titles
    # The journal says the one folder that went.
    done = [row for row in list_recent(test_config.app_db_path) if not str(row["detail"]).startswith(INTENT_PREFIX)]
    assert [(row["op"], row["path"]) for row in done] == [("delete", str(gone))]
