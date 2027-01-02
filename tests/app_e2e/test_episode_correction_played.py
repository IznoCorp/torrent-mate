"""Episodes given to another show from Maintenance, then taken back, played whole.

One episode goes to a show the library holds, another to a show it does not, whose folder is made; both are then
undone. The disk, the index, ``app.db`` and the screens are read after each step. A disk that is not there, a name
already taken and a second tap are played too. Real invented files under ``tmp_path``, stand-in providers, no torrent
client. Every title is invented.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Final
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.api.metadata._base import MediaDetails, SearchResult, SeasonInfo
from personalscraper.app import composition
from personalscraper.app.supervisor.model import Lane, Settlement
from personalscraper.app.supervisor.worker import act_body
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.scraper import tv_service_write
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.scraper.orchestrator import Scraper
from tests.app_e2e import conftest as lane
from tests.app_e2e.acts_world import HARBOUR, LANTERNS, TITLES, Screen, downloads_fixture, scanned, screen
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, Several, streaming
from tests.unit.app.library.world import catalogued

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Locator, Request

pytestmark = pytest.mark.app_e2e

__all__ = ["downloads_fixture"]

_SCREEN: Final = '[data-part="screen"]'
_QUEUE: Final = "/maintenance?topic=off-catalogue"
_FORM: Final = '[data-part="off-catalogue/form"]'
_ATLAS_ID: Final = "9300003"
_ATLAS: Final = "Salt Atlas"
_SHOWS: Final = "cat_tv_shows"
_HARBOUR_DIR: Final = f"{_SHOWS}/Quiet Harbour (2024)/Saison 01"
_LANTERNS_DIR: Final = f"{_SHOWS}/Paper Lanterns (2024)/Saison 01"
_ATLAS_DIR: Final = f"{_SHOWS}/{_ATLAS} (2024)"

#: The two files that wait, and what each becomes.
_LAMP: Final = "Quiet Harbour - S01E12 - Lamp"
_ROPE: Final = "Quiet Harbour - S01E13 - Rope"
_LAMP_NEW: Final = "S01E03 - S1E3"
_ROPE_NEW: Final = "S01E01 - Brine"

_NFO: Final = (
    "<episodedetails><title>Rope</title><season>1</season><episode>13</episode><plot>Invented.</plot></episodedetails>"
)

_WIDTHS: Final = [("en", 390), ("fr", 1440)]

_WORDS: Final = {
    "en": {
        "another": "It is another episode",
        "new": f"{_ATLAS} (2024) · new",
        "folder": "folder",
        "done": "Renamed: “{name}.mkv”.",
        "back": "Put back: “{name}.mkv”.",
        "empty": "No episode to check",
        "two": "Quiet Harbour · 2 files",
        "one": "Quiet Harbour · 1 file",
        "undo": "Undo the correction",
        "close": "Close the correction",
        "off": "off-catalogue (2)",
        "harbour": ("Owned 2", "SEASON 1 2/4"),
        "lanterns": ("Owned 2", "SEASON 1 2/6"),
        "filed": ("Owned 3", "SEASON 1 3/6"),
        "atlas": ("Owned 1",),
        "disk": "Its disk is not connected.",
        "no_seasons": "The seasons of this show cannot be read",
        "taken": "already bears one of these names",
        "episode_held": "The library already has a file for this episode",
        "no_folder": "That show's folder cannot be made",
        "noundo": "Undoing is not possible for now.",
        "blocked": "Undoing is blocked.",
    },
    "fr": {
        "another": "C'est un autre épisode",  # french-ok: the rendered button
        "new": f"{_ATLAS} (2024) · nouvelle",  # french-ok: the rendered option
        "folder": "dossier",  # french-ok: the rendered preview
        "done": "Renommé : « {name}.mkv ».",  # french-ok: the rendered notice
        "back": "Remis en place : « {name}.mkv ».",  # french-ok: the rendered notice
        "empty": "Aucun épisode à vérifier",  # french-ok: the rendered queue
        "two": "Quiet Harbour · 2 fichiers",  # french-ok: the rendered queue
        "one": "Quiet Harbour · 1 fichier",  # french-ok: the rendered queue
        "undo": "Annuler la correction",  # french-ok: the rendered button
        "close": "Clore la correction",  # french-ok: the rendered button
        "off": "hors catalogue (2)",  # french-ok: the rendered sheet
        "harbour": ("Possédés 2", "SAISON 1 2/4"),  # french-ok: the rendered sheet
        "lanterns": ("Possédés 2", "SAISON 1 2/6"),  # french-ok: the rendered sheet
        "filed": ("Possédés 3", "SAISON 1 3/6"),  # french-ok: the rendered sheet
        "atlas": ("Possédés 1",),  # french-ok: the rendered sheet
        "disk": "Son disque n'est pas branché.",  # french-ok: the rendered reason
        "no_seasons": "Les saisons de cette série ne peuvent pas être lues",  # french-ok: the rendered hint
        "taken": "porte déjà",  # french-ok: the rendered reason
        "episode_held": "La médiathèque a déjà un fichier pour cet épisode",  # french-ok: the rendered reason
        "no_folder": "Le dossier de cette série ne peut pas être créé",  # french-ok: the rendered reason
        "noundo": "L'annulation n'est pas possible pour le moment.",  # french-ok: the rendered reason
        "blocked": "L'annulation est bloquée.",  # french-ok: the rendered reason
    },
}


class _Library:
    """Two held shows on one disk of the lane, two of whose episodes the catalogue does not know."""

    def __init__(self, play: Several, root: Path, mounts: set[Path]) -> None:
        """Write the catalogues, the files and the index.

        Args:
            play: The stores.
            root: The disk's media root.
            mounts: The mount points the server reads, which a test takes the disk out of.
        """
        self.play, self.root, self.mounts = play, root, mounts
        with closing(CatalogueStore(Path(play.config.acquire.db_path))) as catalogue:
            for show, count in ((HARBOUR, 4), (LANTERNS, 6)):
                catalogued(catalogue, "tvdb", str(show.tvdb_id), {1: [date(2024, 1, 1)] * count})
        held = {HARBOUR: {1: "Arrival", 2: "Fog", 12: "Lamp", 13: "Rope"}, LANTERNS: {1: "First", 2: "Second"}}
        with play.library() as index:
            index.conn.execute("UPDATE disk SET label = 'drive_a' WHERE id = 1")
            index.mount(1, root)
            for show, files in held.items():
                title = TITLES[show]
                folder = root / _SHOWS / f"{title} (2024)"
                (folder / "Saison 01").mkdir(parents=True)
                item = index.item(title, kind="show", year=2024, tvdb=str(show.tvdb_id))
                index.attribute(item, "dispatch_path", str(folder))
                for number, name in files.items():
                    index.episodes(item, 1, [number], folder=f"{_SHOWS}/{title} (2024)/Saison 01")
                    [file_id] = index.conn.execute("SELECT MAX(id) FROM media_file").fetchone()
                    stem = f"{title} - S01E{number:02d} - {name}"
                    index.conn.execute("UPDATE media_file SET filename = ? WHERE id = ?", (f"{stem}.mkv", file_id))
                    video = folder / "Saison 01" / f"{stem}.mkv"
                    video.write_bytes(b"x")
                    # THE INDEX SAYS ONE BYTE AT THE FIRST INSTANT: a file that says otherwise is another file.
                    os.utime(video, ns=(1, 1))
                    (folder / "Saison 01" / f"{stem}.fr.srt").write_text("subtitle")
        (root / _HARBOUR_DIR / f"{_ROPE}.nfo").write_text(_NFO)
        scanned(play)

    def disk(self) -> dict[str, bytes]:
        """Every file of the disk, below its root, with what it holds.

        Returns:
            Them.
        """
        return {str(one.relative_to(self.root)): one.read_bytes() for one in self.root.rglob("*") if one.is_file()}

    def indexed(self) -> dict[str, tuple[str, int]]:
        """Where the index says each video is.

        Returns:
            Its show and its number, by its name.
        """
        with self.play.library() as index:
            rows = index.conn.execute(
                "SELECT f.filename, i.title, e.number FROM media_file f JOIN media_release r ON r.id = f.release_id"
                " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id"
                " JOIN media_item i ON i.id = s.item_id WHERE f.deleted_at IS NULL"
            ).fetchall()
        return {name: (title, number) for name, title, number in rows}

    def titles(self) -> set[str]:
        """The media the index holds.

        Returns:
            Their titles.
        """
        with self.play.library() as index:
            return {row[0] for row in index.conn.execute("SELECT title FROM media_item")}

    def corrections(self) -> int:
        """How many corrections ``app.db`` holds.

        Returns:
            Them.
        """
        with closing(sqlite3.connect(self.play.config.app_db_path)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM episode_correction").fetchone()[0])

    def unplug(self) -> None:
        """Take the disk away: its folder stays, on the system root."""
        self.mounts.discard(self.root.parent.resolve())

    def plug(self) -> None:
        """Bring the disk back."""
        self.mounts.add(self.root.parent.resolve())


def _providers(monkeypatch: pytest.MonkeyPatch) -> list[lane.OfflineProviders]:
    """Teach the providers « Salt Atlas », a show the library does not hold: its search, its sheet, its episodes.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The providers the server builds, which a test takes the show out of.
    """
    built: list[lane.OfflineProviders] = []
    details = {
        "name": _ATLAS,
        "id": 99,
        "external_ids": {"tvdb_id": int(_ATLAS_ID)},
        "first_air_date": "2024-03-01",
        "genres": [{"name": "Drama"}],
        "seasons": [{"season_number": 1}],
    }
    monkeypatch.setattr(tv_service_write, "fetch_show_data", lambda *_a, **_k: (dict(details), 99))
    monkeypatch.setattr(Scraper, "_apply_external_ids", lambda *_a: None)

    def images(_self: object, _data: object, folder: Path, _patterns: object, **_kwargs: object) -> list[Path]:
        """Stand for the download: one poster."""
        (folder / "poster.jpg").write_bytes(b"poster")
        return [folder / "poster.jpg"]

    monkeypatch.setattr(ArtworkDownloader, "download_tvshow_artwork", images)
    listed = [
        SimpleNamespace(season_number=1, episode_number=number, air_date="2024-03-01", title=title)
        for number, title in enumerate(("Brine", "Shoal", "Tide"), start=1)
    ]
    registry = MagicMock()
    registry.get.return_value = SimpleNamespace(get_every_episode=lambda *_a: listed)
    monkeypatch.setattr(composition, "_build_library_registry", lambda *_a, **_k: registry)

    def found(_self: object, title: str, year: int | None = None) -> list[SearchResult]:
        """Answer « Salt Atlas » to its own name."""
        if "salt" not in title.lower():
            return []
        return [SearchResult(provider="tvdb", provider_id=_ATLAS_ID, title=_ATLAS, year=2024, media_type="tv")]

    monkeypatch.setattr(lane.SearchableClient, "search_series", found)

    def every(_self: object, series_id: str | int, _seasons: object) -> list[SimpleNamespace]:
        """List the episodes of « Salt Atlas »."""
        return listed if str(series_id) == _ATLAS_ID else []

    monkeypatch.setattr(lane.SearchableClient, "get_every_episode", every, raising=False)
    known = lane.OfflineProviders.__init__

    def knowing(self: lane.OfflineProviders) -> None:
        """Build the lane's providers, and teach them the show."""
        known(self)
        self._clients["tvdb"].shows[_ATLAS_ID] = MediaDetails(
            provider="tvdb",
            provider_id=_ATLAS_ID,
            title=_ATLAS,
            year=2024,
            overview="Invented.",
            external_ids={},
            seasons=[SeasonInfo(season_number=1)],
        )
        built.append(self)

    monkeypatch.setattr(lane.OfflineProviders, "__init__", knowing)
    return built


@pytest.fixture
def disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_config: Config, downloads: Downloads
) -> Iterator[tuple[Path, set[Path], list[lane.OfflineProviders]]]:
    """One disk's media root, mounted, configured for the shows, and the providers of the play.

    Yields:
        The root, the mount points the server reads, and the server's providers.
    """
    root = tmp_path / "Disk1" / "medias"
    root.mkdir(parents=True)
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    test_config.disks[0].path = root
    monkeypatch.setattr(test_config.thresholds, "min_free_space_disk_gb", 0)
    # With no client a show folder is judged by the seeding records alone, which say nothing is owed.
    monkeypatch.setattr(test_config.torrent, "active", "")
    yield root, mounts, _providers(monkeypatch)


@pytest.fixture
def world(
    disk: tuple[Path, set[Path], list[lane.OfflineProviders]],
    downloads: Downloads,
    app_server: AppServer,
    test_config: Config,
) -> _Library:
    """The stores, the files and the index.

    Returns:
        Them.
    """
    play = streaming(test_config, downloads)
    play.member()
    return _Library(play, *disk[:2])


def _turn(world: _Library) -> list[int]:
    """Give every act that waits its turn its turn, as the supervisor and its worker do.

    A copy between two disks, and a folder to make or to take back, are never done while a request is held open.

    Args:
        world: The stores.

    Returns:
        Each act's exit code.
    """
    codes = []
    with world.play.app() as app:
        for request in app.runs.queued(Lane.ACTS):
            request.admit(os.getpid(), time.time())
            app.runs.save(request)
            code = act_body()(world.play.config, Settings(_env_file=None), request, app)  # type: ignore[call-arg]
            ended = app.runs.get(request.uid)
            assert ended is not None
            ended.settle(Settlement.SUCCESS if code == 0 else Settlement.ERROR, time.time())
            app.runs.save(ended)
            codes.append(code)
    return codes


def _waiting(world: _Library) -> int:
    """How many acts wait their turn."""
    with world.play.app() as app:
        return len(app.runs.queued(Lane.ACTS))


def _row(view: Screen, name: str) -> Locator:
    """The queue's row of a file, or of a correction."""
    return view.page.locator('[data-part="off-catalogue/file"]', has_text=f"{name}.mkv")


def _correction(view: Screen, name: str) -> Locator:
    """The row of the correction that made a file bear a name."""
    return view.page.locator('[data-part="off-catalogue/correction"]', has_text=f"{name}.mkv")


def _say(view: Screen, lang: str, name: str, *, show: str, number: str) -> Locator:
    """Fill the form of a file: which show, its first season and an episode.

    Args:
        view: The queue.
        lang: The page's language.
        name: The file's name.
        show: The other show, as the list writes it.
        number: The episode.

    Returns:
        The form.
    """
    _row(view, name).get_by_role("button", name=_WORDS[lang]["another"]).click()
    form = view.page.locator(_FORM)
    form.locator('input[type="search"]').fill(show.split()[0])
    form.locator("select").nth(0).select_option(label=show)
    form.locator("select").nth(1).select_option("1")
    form.locator('input[inputmode="numeric"]').fill(number)
    return form


def _sheet(view: Screen, ref_id: object, *texts: str, gone: tuple[str, ...] = ()) -> None:
    """Open a show's sheet and wait for what it says."""
    view.go(f"/media/tvdb/{ref_id}?kind=show")
    view.until(*texts, part=_SCREEN, gone=gone)


def _said_waiting(view: Screen, *texts: str) -> None:
    """Wait for the page to draw the one act that waits its turn, where it was asked."""
    view.until(*texts, part='[data-part="queued-acts"]')
    assert view.page.locator('[data-part="queued-acts/act"][data-act-state="queued"]').count() == 1


def _fits(view: Screen) -> None:
    """Check that the page is no wider than the screen."""
    assert view.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize(("lang", "width"), _WIDTHS)
def test_given_to_a_held_show_and_to_a_new_one_then_both_taken_back(
    world: _Library, app_server: AppServer, browser: Browser, lang: str, width: int
) -> None:
    """The disk, the index, the queue and the three sheets agree after each of the four acts."""
    words, before, indexed = _WORDS[lang], world.disk(), world.indexed()
    titles = world.titles()

    with screen(browser, app_server, world.play, "given", lang, width) as view:
        _sheet(view, HARBOUR.tvdb_id, *words["harbour"], words["off"])
        _sheet(view, LANTERNS.tvdb_id, *words["lanterns"])

        # To a show the library holds.
        view.go(_QUEUE)
        view.until(words["two"], f"{_LAMP}.mkv", f"{_ROPE}.mkv")
        form = _say(view, lang, _LAMP, show="Paper Lanterns (2024)", number="3")
        view.until(f"→ {_LAMP_NEW}.mkv", f"→ {_LAMP_NEW}.fr.srt")
        assert world.disk() == before
        _fits(view)
        view.keep("preview-held")
        form.locator('button[type="submit"]').click()
        view.until(words["done"].format(name=_LAMP_NEW), words["one"], f"{_LAMP}.mkv")

        # To a show it does not: the folder is made.
        form = _say(view, lang, _ROPE, show=words["new"], number="1")
        view.until(f"→ {_ROPE_NEW}.mkv", f"→ {_ROPE_NEW}.nfo", words["folder"], _ATLAS_DIR)
        assert not (world.root / _ATLAS_DIR).exists()
        _fits(view)
        view.keep("preview-new")
        form.locator('button[type="submit"]').click()
        _said_waiting(view, _ATLAS)
        view.page.locator('[data-part="queued-acts"]').scroll_into_view_if_needed()
        view.keep("new-queued")
        assert _waiting(world) == 1
        assert _turn(world) == [0]
        view.go(_QUEUE)
        view.until(words["empty"], f"{_ROPE}.mkv")
        _fits(view)
        view.keep("both-done")

        after = world.disk()
        moved = {
            f"{_HARBOUR_DIR}/{_LAMP}.mkv": f"{_LANTERNS_DIR}/{_LAMP_NEW}.mkv",
            f"{_HARBOUR_DIR}/{_LAMP}.fr.srt": f"{_LANTERNS_DIR}/{_LAMP_NEW}.fr.srt",
            f"{_HARBOUR_DIR}/{_ROPE}.mkv": f"{_ATLAS_DIR}/Saison 01/{_ROPE_NEW}.mkv",
            f"{_HARBOUR_DIR}/{_ROPE}.fr.srt": f"{_ATLAS_DIR}/Saison 01/{_ROPE_NEW}.fr.srt",
        }
        for old, new in moved.items():
            assert after[new] == before[old]
        assert b"<episode>1</episode>" in after[f"{_ATLAS_DIR}/Saison 01/{_ROPE_NEW}.nfo"]
        written = ("tvshow.nfo", "poster.jpg", ".plexmatch", f"Saison 01/{_ROPE_NEW}.nfo")
        made = {f"{_ATLAS_DIR}/{name}" for name in written}
        assert set(after) == (set(before) - set(moved) - {f"{_HARBOUR_DIR}/{_ROPE}.nfo"}) | set(moved.values()) | made
        assert world.indexed()[f"{_LAMP_NEW}.mkv"] == ("Paper Lanterns", 3)
        assert world.indexed()[f"{_ROPE_NEW}.mkv"] == (_ATLAS, 1)
        assert not {f"{_LAMP}.mkv", f"{_ROPE}.mkv"} & set(world.indexed())
        assert world.corrections() == 2

        _sheet(view, HARBOUR.tvdb_id, *words["harbour"], gone=("(2)",))
        _sheet(view, LANTERNS.tvdb_id, *words["filed"])
        _sheet(view, _ATLAS_ID, _ATLAS, *words["atlas"])
        _fits(view)
        view.keep("atlas-sheet")

        # Both taken back, the held one first.
        view.go(_QUEUE)
        _correction(view, _LAMP_NEW).get_by_role("button", name=words["undo"]).click()
        view.until(words["back"].format(name=_LAMP), words["one"])
        # The second row has come where the first was tapped: a tap there counts once it has been seen. Brought into
        # view by hand, never by the click, whose own scroll no finger made.
        second = _correction(view, _ROPE_NEW).get_by_role("button", name=words["undo"])
        second.scroll_into_view_if_needed()
        view.page.wait_for_timeout(1500)
        second.click()
        _said_waiting(view, _ATLAS)
        view.page.locator('[data-part="queued-acts"]').scroll_into_view_if_needed()
        view.keep("undo-new-queued")
        assert _waiting(world) == 1
        assert _turn(world) == [0]
        view.go(_QUEUE)
        view.until(words["two"])
        view.page.wait_for_function("!document.querySelector('[data-part=\"off-catalogue/correction\"]')")
        _fits(view)
        view.keep("both-undone")

        assert world.disk() == before
        assert not (world.root / _ATLAS_DIR).exists()
        assert world.indexed() == indexed
        assert world.titles() == titles
        assert world.corrections() == 0

        _sheet(view, HARBOUR.tvdb_id, *words["harbour"], words["off"])
        _sheet(view, LANTERNS.tvdb_id, *words["lanterns"])
        _sheet(view, _ATLAS_ID, _ATLAS, gone=words["atlas"])
        view.keep("atlas-undone")


@pytest.mark.parametrize(("lang", "width"), _WIDTHS)
def test_a_disk_that_is_not_there(
    world: _Library, app_server: AppServer, browser: Browser, lang: str, width: int
) -> None:
    """Nothing is renamed nor put back while the disk is away, and the screen says so; it all goes once it is back."""
    words, before = _WORDS[lang], world.disk()

    with screen(browser, app_server, world.play, "disk-away", lang, width) as view:
        view.go(_QUEUE)
        view.until(words["two"])
        form = _say(view, lang, _LAMP, show="Paper Lanterns (2024)", number="3")
        view.until(f"→ {_LAMP_NEW}.mkv")
        world.unplug()
        # Shown before the disk left: the tap is refused.
        form.locator('button[type="submit"]').click()
        view.until(words["disk"])
        view.keep("tap-refused")
        assert world.disk() == before
        assert world.corrections() == 0

        world.plug()
        view.go(_QUEUE)
        _say(view, lang, _LAMP, show="Paper Lanterns (2024)", number="3")
        view.until(f"→ {_LAMP_NEW}.mkv")
        view.page.locator(f'{_FORM} button[type="submit"]').click()
        view.until(words["done"].format(name=_LAMP_NEW))
        done = world.disk()

        world.unplug()
        view.go(_QUEUE)
        view.until(words["noundo"], words["disk"])
        assert _correction(view, _LAMP_NEW).get_by_role("button", name=words["undo"]).is_disabled()
        assert view.page.get_by_role("button", name=words["close"]).count() == 0
        _fits(view)
        view.keep("no-undo")
        assert world.disk() == done

        world.plug()
        view.go(_QUEUE)
        _correction(view, _LAMP_NEW).get_by_role("button", name=words["undo"]).click()
        view.until(words["back"].format(name=_LAMP), words["two"])
        assert world.disk() == before


@pytest.mark.parametrize(("lang", "width"), _WIDTHS)
def test_a_name_already_taken(world: _Library, app_server: AppServer, browser: Browser, lang: str, width: int) -> None:
    """A name somebody bears is never overwritten, at the preview, at the tap, and at the undo."""
    words = _WORDS[lang]
    stranger = world.root / _LANTERNS_DIR / f"{_LAMP_NEW}.fr.srt"

    with screen(browser, app_server, world.play, "name-taken", lang, width) as view:
        view.go(_QUEUE)
        view.until(words["two"])

        # A folder of the new show's name, which the library does not know.
        (world.root / _ATLAS_DIR).mkdir()
        _say(view, lang, _ROPE, show=words["new"], number="1")
        view.until(words["no_folder"])
        view.keep("folder-taken")
        assert view.page.locator(f'{_FORM} button[type="submit"]').is_disabled()
        (world.root / _ATLAS_DIR).rmdir()

        # Born between the preview and the tap.
        view.go(_QUEUE)
        form = _say(view, lang, _LAMP, show="Paper Lanterns (2024)", number="3")
        view.until(f"→ {_LAMP_NEW}.mkv")
        stranger.write_text("somebody else's")
        before = world.disk()
        form.locator('button[type="submit"]').click()
        view.until(words["taken"])
        _fits(view)
        view.keep("taken")
        assert form.locator('button[type="submit"]').is_disabled()
        assert world.disk() == before
        assert world.corrections() == 0

        # Freed, the act goes; the old name then taken, the undo is closed and the correction may be.
        stranger.unlink()
        view.go(_QUEUE)
        _say(view, lang, _LAMP, show="Paper Lanterns (2024)", number="3")
        view.until(f"→ {_LAMP_NEW}.mkv")
        view.page.locator(f'{_FORM} button[type="submit"]').click()
        view.until(words["done"].format(name=_LAMP_NEW))
        (world.root / _HARBOUR_DIR / f"{_LAMP}.fr.srt").write_text("somebody else's")
        taken = world.disk()
        view.go(_QUEUE)
        view.until(words["blocked"], words["taken"])
        assert _correction(view, _LAMP_NEW).get_by_role("button", name=words["undo"]).is_disabled()
        _fits(view)
        view.keep("undo-blocked")
        assert world.disk() == taken

        (world.root / _HARBOUR_DIR / f"{_LAMP}.fr.srt").unlink()
        view.go(_QUEUE)
        _correction(view, _LAMP_NEW).get_by_role("button", name=words["undo"]).click()
        view.until(words["back"].format(name=_LAMP), words["two"])


@pytest.mark.parametrize(("lang", "width"), _WIDTHS)
def test_a_second_tap(world: _Library, app_server: AppServer, browser: Browser, lang: str, width: int) -> None:
    """One act leaves for two taps; a page left behind that taps again changes nothing and says so."""
    words, before = _WORDS[lang], world.disk()

    with screen(browser, app_server, world.play, "second-tap", lang, width) as view:
        posts: list[Request] = []
        view.page.on("request", lambda sent: posts.append(sent) if sent.method == "POST" else None)

        def sent(act: str) -> list[Request]:
            """The requests this page sent for an act."""
            return [one for one in posts if one.url.endswith(act)]

        def again(request: Request, *, anew: bool = True) -> int:
            """Send a request a second time and say what is answered.

            Args:
                request: What the page sent.
                anew: Whether under a key of its own, as another tap; else under the same, as a resend.

            Returns:
                The status.
            """
            headers = {name: value for name, value in request.headers.items() if name != "content-length"}
            if anew:
                headers["idempotency-key"] = f"late-{uuid4()}"
            return view.page.request.post(request.url, data=request.post_data, headers=headers).status

        view.go(_QUEUE)
        view.until(words["two"])
        late = Screen(view.page.context.new_page(), view.origin, f"{view.name}-late")
        late.go(_QUEUE)
        late.until(words["two"])
        _say(late, lang, _ROPE, show=words["new"], number="1")
        late.until(f"→ {_ROPE_NEW}.mkv")

        _say(view, lang, _ROPE, show=words["new"], number="1")
        view.until(f"→ {_ROPE_NEW}.mkv")
        view.page.locator(f'{_FORM} button[type="submit"]').evaluate("node => { node.click(); node.click(); }")
        view.page.wait_for_timeout(1500)
        assert len(sent("/correct")) == 1
        assert _waiting(world) == 1
        # The other page asks the same act while it waits: it joins it.
        late.page.locator(f'{_FORM} button[type="submit"]').click()
        late.page.wait_for_timeout(1500)
        late.keep("while-queued")
        assert _waiting(world) == 1
        assert _turn(world) == [0]
        assert world.corrections() == 1
        done = world.disk()

        # The same request sent once more gets the answer it had; the same ask sent anew finds no file waiting.
        assert again(sent("/correct")[0], anew=False) == 200
        assert again(sent("/correct")[0]) == 404
        assert _waiting(world) == 0
        assert world.disk() == done
        assert world.corrections() == 1

        view.go(_QUEUE)
        _correction(view, _ROPE_NEW).get_by_role("button", name=words["undo"]).evaluate(
            "node => { node.click(); node.click(); }"
        )
        view.page.wait_for_timeout(1500)
        assert len(sent("/undo")) == 1
        assert _waiting(world) == 1
        assert _turn(world) == [0]
        view.go(_QUEUE)
        view.until(words["two"])
        assert world.disk() == before
        assert world.corrections() == 0
        assert not (world.root / _ATLAS_DIR).exists()

        # The same undo asked anew: there is no such correction.
        assert again(sent("/undo")[0]) == 404
        assert _waiting(world) == 0
        assert world.disk() == before
        late.page.close()


@pytest.mark.parametrize(("lang", "width"), _WIDTHS)
def test_a_show_whose_seasons_cannot_be_read(
    disk: tuple[Path, set[Path], list[lane.OfflineProviders]],
    world: _Library,
    app_server: AppServer,
    browser: Browser,
    lang: str,
    width: int,
) -> None:
    """A show chosen whose provider then says nothing of it: the form says so, never an empty list with no word."""
    words, before = _WORDS[lang], world.disk()

    with screen(browser, app_server, world.play, "no-seasons", lang, width) as view:
        view.go(_QUEUE)
        view.until(words["two"])
        for providers in disk[2]:
            providers.get("tvdb").shows.pop(_ATLAS_ID)
        _row(view, _ROPE).get_by_role("button", name=words["another"]).click()
        form = view.page.locator(_FORM)
        form.locator('input[type="search"]').fill("Salt")
        form.locator("select").nth(0).select_option(label=words["new"])
        view.until(words["no_seasons"], part=_FORM)
        view.page.get_by_text(words["no_seasons"]).scroll_into_view_if_needed()
        _fits(view)
        view.keep("said")
        assert form.locator('button[type="submit"]').is_disabled()
        assert world.disk() == before
