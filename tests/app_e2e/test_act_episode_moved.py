"""An episode the catalogue does not know, moved to another show from Maintenance, then the move undone.

Played on the built application over the real v1 server, on real invented files in the lane's library folders. The
files, the index and ``app.db`` are read beside what the queue, both shows' sheets and the undo say. Every title is
invented.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.conf.models.config import Config
from tests.app_e2e.acts_world import HARBOUR, LANTERNS, TITLES, Screen, downloads_fixture, scanned, screen
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, Several, streaming
from tests.unit.app.library.world import catalogued

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads_fixture"]

_SCREEN: Final = '[data-part="screen"]'
_QUEUE: Final = "/maintenance?topic=off-catalogue"
#: What each show holds: its number and the name the file bears.
_FILES: Final = {HARBOUR: {1: "Arrival", 2: "Fog", 12: "Lamp"}, LANTERNS: {1: "First", 2: "Second"}}
#: What each catalogue lists of the first season.
_LISTED: Final = {HARBOUR: 4, LANTERNS: 6}


class _Library:
    """The two shows on a mounted disk of the lane."""

    def __init__(self, play: Several, root: Path) -> None:
        """Write the catalogues, the files and the index."""
        self.play, self.root = play, root
        with closing(CatalogueStore(Path(play.config.acquire.db_path))) as catalogue:
            for show, count in _LISTED.items():
                catalogued(catalogue, "tvdb", str(show.tvdb_id), {1: [date(2024, 1, 1)] * count})
        with play.library() as index:
            index.mount(1, root)
            for show, files in _FILES.items():
                title = TITLES[show]
                folder = root / "series" / f"{title} (2024)"
                (folder / "Saison 01").mkdir(parents=True)
                item = index.item(title, kind="show", year=2024, tvdb=str(show.tvdb_id))
                index.attribute(item, "dispatch_path", str(folder))
                for number, name in files.items():
                    index.episodes(item, 1, [number], folder=f"series/{title} (2024)/Saison 01")
                    [file_id] = index.conn.execute("SELECT MAX(id) FROM media_file").fetchone()
                    stem = f"{title} - S01E{number:02d} - {name}"
                    index.conn.execute("UPDATE media_file SET filename = ? WHERE id = ?", (f"{stem}.mkv", file_id))
                    video = folder / "Saison 01" / f"{stem}.mkv"
                    video.write_bytes(b"x")
                    # THE INDEX SAYS ONE BYTE AT THE FIRST INSTANT: a file that says otherwise is another file.
                    os.utime(video, ns=(1, 1))
                    (folder / "Saison 01" / f"{stem}.fr.srt").write_text("subtitle")
        scanned(play)

    def names(self) -> set[str]:
        """Every file of the disk, by its show's folder and its name."""
        return {f"{one.parts[-3]}/{one.name}" for one in self.root.rglob("*") if one.is_file()}

    def indexed(self) -> dict[str, tuple[str, int]]:
        """Where the index says each video is: its show and its number, by its name."""
        with self.play.library() as index:
            rows = index.conn.execute(
                "SELECT f.filename, i.title, e.number FROM media_file f JOIN media_release r ON r.id = f.release_id"
                " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id"
                " JOIN media_item i ON i.id = s.item_id WHERE f.deleted_at IS NULL AND i.title IN (?, ?)",
                (TITLES[HARBOUR], TITLES[LANTERNS]),
            ).fetchall()
        return {name: (title, number) for name, title, number in rows}


@pytest.fixture
def mounted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """One disk's media root, which the server reads as mounted."""
    root = tmp_path / "Disk1" / "medias"
    root.mkdir(parents=True)
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    yield root


def _sheet(view: Screen, show: object, *texts: str, gone: tuple[str, ...] = ()) -> None:
    """Open a show's sheet and wait for what it says."""
    assert show in (HARBOUR, LANTERNS)
    view.go(f"/media/tvdb/{show.tvdb_id}?kind=show")  # type: ignore[attr-defined]
    view.until(*texts, part=_SCREEN, gone=gone)


def _corrections(config: Config) -> list[bool]:
    """Whether each correction ``app.db`` holds has ended."""
    with closing(sqlite3.connect(config.app_db_path)) as conn:
        return [row[0] is not None for row in conn.execute("SELECT done_at FROM episode_correction")]


@pytest.mark.parametrize(("lang", "width"), [("en", 390), ("fr", 1280)])
def test_an_episode_moved_to_another_show_and_put_back(
    downloads: Downloads,
    app_server: AppServer,
    browser: Browser,
    test_config: Config,
    mounted: Path,
    lang: str,
    width: int,
) -> None:
    """The files, the index, the queue and both sheets agree before, after the move and after its undo."""
    play = streaming(test_config, downloads)
    play.member()
    library = _Library(play, mounted)
    old = "Quiet Harbour - S01E12 - Lamp"
    new = "S01E03 - S1E3"
    before, indexed_before = library.names(), library.indexed()
    words = {
        "en": {
            "waiting": "Quiet Harbour · 1 file",
            "another": "It is another episode",
            "preview": "Becomes Paper Lanterns: S1E3",
            "done": f"Renamed: “{new}.mkv”.",
            "empty": "No episode to check",
            "row": f"Paper Lanterns · before: {old}.mkv",
            "undo": "Undo the correction",
            "back": f"Put back: “{old}.mkv”.",
            "off": "off-catalogue (1)",
            "owned": ("Owned 2", "SEASON 1 2/4"),
            "lanterns": ("Owned 2", "SEASON 1 2/6"),
            "filed": ("Owned 3", "SEASON 1 3/6"),
        },
        "fr": {
            "waiting": "Quiet Harbour · 1 fichier",  # french-ok: the rendered queue
            "another": "C'est un autre épisode",  # french-ok: the rendered button
            "preview": "Devient Paper Lanterns : S1E3",  # french-ok: the rendered preview
            "done": f"Renommé : « {new}.mkv ».",  # french-ok: the rendered notice
            "empty": "Aucun épisode à vérifier",  # french-ok: the rendered queue
            "row": f"Paper Lanterns · avant : {old}.mkv",  # french-ok: the rendered row
            "undo": "Annuler la correction",  # french-ok: the rendered button
            "back": f"Remis en place : « {old}.mkv ».",  # french-ok: the rendered notice
            "off": "hors catalogue (1)",  # french-ok: the rendered sheet
            "owned": ("Possédés 2", "SAISON 1 2/4"),  # french-ok: the rendered sheet
            "lanterns": ("Possédés 2", "SAISON 1 2/6"),  # french-ok: the rendered sheet
            "filed": ("Possédés 3", "SAISON 1 3/6"),  # french-ok: the rendered sheet
        },
    }[lang]

    with screen(browser, app_server, play, "episode-moved", lang, width) as view:
        _sheet(view, HARBOUR, *words["owned"], words["off"])
        view.keep("harbour-before", at=words["owned"][0].split()[0])
        _sheet(view, LANTERNS, *words["lanterns"])

        view.go(_QUEUE)
        view.until(words["waiting"], f"{old}.mkv")
        view.keep("queue-before")
        view.page.get_by_role("button", name=words["another"]).click()
        form = view.page.locator('[data-part="off-catalogue/form"]')
        form.locator('input[type="search"]').fill("Lanterns")
        form.locator("select").nth(0).select_option(label="Paper Lanterns (2024)")
        form.locator("select").nth(1).select_option("1")
        form.locator('input[inputmode="numeric"]').fill("3")
        view.until(words["preview"], f"{old}.mkv", f"→ {new}.mkv", f"→ {new}.fr.srt")
        view.keep("preview")
        assert library.names() == before
        form.locator('button[type="submit"]').click()
        view.until(words["done"], words["empty"], words["row"])
        view.keep("done")

        moved = {name for name in before if old not in name}
        assert library.names() == moved | {f"Paper Lanterns (2024)/{new}.mkv", f"Paper Lanterns (2024)/{new}.fr.srt"}
        assert library.indexed()[f"{new}.mkv"] == ("Paper Lanterns", 3)
        assert f"{old}.mkv" not in library.indexed()
        assert _corrections(test_config) == [True]

        _sheet(view, HARBOUR, *words["owned"], gone=(words["off"],))
        view.keep("harbour-after", at=words["owned"][0].split()[0])
        _sheet(view, LANTERNS, *words["filed"])
        view.keep("lanterns-after", at=words["owned"][0].split()[0])

        view.go(_QUEUE)
        view.page.get_by_role("button", name=words["undo"]).click()
        view.until(words["back"], words["waiting"], gone=(words["row"],))
        view.keep("undone")

        assert library.names() == before
        assert library.indexed() == indexed_before
        assert _corrections(test_config) == []
        _sheet(view, HARBOUR, *words["owned"], words["off"])
        view.keep("harbour-undone", at=words["owned"][0].split()[0])
        _sheet(view, LANTERNS, *words["lanterns"])
        view.keep("lanterns-undone", at=words["owned"][0].split()[0])
