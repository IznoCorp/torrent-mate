"""The ``owed-retry`` job over the real services: one pass, its figures on the row, nothing without an index."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.api.plex import PlexSection
from personalscraper.app.jobs import owed_retry
from personalscraper.app.library.plex_gone import PlexGone
from personalscraper.app.owed import kinds
from personalscraper.app.owed.episode_images import EpisodeImages
from personalscraper.app.owed.model import Attempt, Outcome, OwedMedium
from personalscraper.app.owed.work import OwedContext
from personalscraper.app.tunnels.filed_index import settle_owed
from personalscraper.app.tunnels.model import Rung, RungEntry, RungState, Tunnel, TunnelId, TunnelState
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import ItemId
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from personalscraper.indexer.outbox._publish import publish_event
from tests._images import jpeg
from tests.unit.app.owed.conftest import DAY, Library, library  # noqa: F401 — the fixture


def test_a_pass_obtains_what_a_film_misses_and_counts_it(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The trailer kind is a fake one: no test reaches a provider nor YouTube."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)
    bus, row = EventBus(), MagicMock()

    result = owed_retry.run(
        library.config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=bus,
        row=row,
        step_boundary=lambda *_args, **_kwargs: nullcontext(
            SimpleNamespace(provider_registry=MagicMock(), event_bus=bus)
        ),
        clock=lambda: library.now,
        sleep=lambda _seconds: None,
    )

    assert (folder / "Solaris-trailer.mp4").exists()
    assert (result.code, result.counts) == (0, {"found": 1, "tried": 1, "obtained": 1, "still_owed": 0})
    row.record_counts.assert_called_once_with(result.counts)


def test_a_rescrape_the_pass_asks_is_no_person_s(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Maintenance journal said « depuis l'interface » of a repair nobody had asked: its trigger was the web's."""

    class _Asks:
        """An owed work that asks one rescrape and does nothing else."""

        def __init__(self, *, context: OwedContext, **_given: object) -> None:
            self.context = context

        def run(self) -> dict[str, int]:
            """Ask."""
            self.context.ask_rescrape(ItemId(42))
            return {"obtained": 0}

    monkeypatch.setattr("personalscraper.app.owed.work.OwedWork", _Asks)

    _pass(library)

    with closing(sqlite3.connect(library.config.app_db_path)) as conn:
        assert conn.execute("SELECT kind, trigger FROM run_request").fetchall() == [("rescrape", "system")]


def test_an_instance_without_an_index_has_nothing_to_do(test_config: Config) -> None:
    """Before the first scan of the library."""
    result = owed_retry.run(
        test_config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
        row=None,
    )

    assert (result.code, result.counts) == (0, {})


def _pass(library: Library, bus: EventBus | None = None) -> dict[str, int]:  # noqa: F811 — the fixture
    """One pass of the job.

    Args:
        library: The library.
        bus: Hears what it emits.

    Returns:
        Its figures.
    """
    bus = bus or EventBus()
    return owed_retry.run(
        library.config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=bus,
        row=None,
        step_boundary=lambda *_args, **_kwargs: nullcontext(
            SimpleNamespace(provider_registry=MagicMock(), event_bus=bus)
        ),
        clock=lambda: library.now,
        sleep=lambda _seconds: None,
    ).counts


def _journey(library: Library, folder: Path, state: TunnelState = TunnelState.DONE) -> None:  # noqa: F811 — idem
    """A journey that filed its film without the trailer.

    Args:
        library: The library.
        folder: Where.
        state: How it stands.
    """
    library.store.tunnels.save(
        Tunnel(
            id=TunnelId(folder.name),
            created_at=1,
            updated_at=5,
            filed_path=str(folder),
            rung=Rung.PLEX,
            state=state,
            rungs=[
                RungEntry(Rung.TRAILERS, RungState.RUNNING, 1, 2),
                RungEntry(Rung.DISPATCH, RungState.DONE, 2, 3),
            ],
        )
    )


def _without(library: Library, folder: Path) -> bool:  # noqa: F811 — idem
    """Whether the film's journey still says its trailer is to come."""
    tunnel = library.store.tunnels.get(TunnelId(folder.name))
    assert tunnel is not None
    assert [stay.left_at for stay in tunnel.rungs] == [2, 3]
    return tunnel.without_trailer


def test_a_trailer_that_comes_closes_its_line_of_the_journey(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The journey said « bande-annonce : en attente » for good; one still without it goes on saying so."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    _item, came = library.movie("Solaris", "593", age=30 * DAY)
    _other, still = library.movie("Stalker", "1398", age=30 * DAY)
    library.answers["Stalker"] = Attempt(Outcome.NOTHING)
    _journey(library, came)
    _journey(library, still)

    _pass(library)

    assert (_without(library, came), _without(library, still)) == (False, True)


def test_a_trailer_a_person_put_there_closes_it_too_and_an_open_journey_keeps_its_own(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing was owed: the daily look reads the folder. A journey opened again writes its own stays."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    folders = [library.movie(title, tmdb)[1] for title, tmdb in (("Solaris", "593"), ("Stalker", "1398"))]
    for folder in folders:
        (folder / f"{folder.name}-trailer.mp4").write_bytes(b"trailer")
    _journey(library, folders[0])
    _journey(library, folders[1], TunnelState.QUEUED)

    _pass(library)

    assert [_without(library, folder) for folder in folders] == [False, True]


def _with_plex(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
    *,
    answers: bool = True,
) -> None:
    """Give the pass a Plex server, which nothing reaches.

    Args:
        library: The library.
        monkeypatch: Pytest's patcher.
        answers: Whether it lists its sections.
    """
    sections = [PlexSection("1", "Films", [str(library.root)])] if answers else []
    monkeypatch.setattr("personalscraper.api.plex.PlexClient.sections", lambda _self: sections)
    server = Settings(_env_file=None, plex_url="http://plex.test", plex_token="token")  # type: ignore[call-arg]
    monkeypatch.setattr("personalscraper.conf.plex_scope.library_settings", lambda _config, _settings: server)


def test_a_pass_tells_plex_again_what_left_the_disks(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deletion Plex kept is told again by the job, and its figures are the run's."""
    monkeypatch.setattr(kinds, "KINDS", ())
    _with_plex(library, monkeypatch)
    passes: list[tuple[object, object]] = []

    def run(self: PlexGone, started: float) -> dict[str, int]:
        """Note the pass, and when it began."""
        assert started == library.now
        passes.append((self.store is not None, self.config))
        return {"plex_told_again": 1, "plex_still_lists": 2}

    monkeypatch.setattr(PlexGone, "run", run)

    counts = _pass(library)

    assert passes == [(True, library.config)]
    assert (counts["plex_told_again"], counts["plex_still_lists"]) == (1, 2)


def test_a_pass_has_plex_read_what_it_put_in_place(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A trailer or a poster obtained by the retry shows in Plex: it scans no image of an item it knows."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    _with_plex(library, monkeypatch)
    monkeypatch.setattr(PlexGone, "run", lambda _self, _started: {})
    told: list[Path] = []
    monkeypatch.setattr("personalscraper.api.plex.PlexClient.changed", lambda _self, folder: told.append(folder))
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)

    _pass(library)

    assert told == [folder]


def test_an_accented_film_s_poster_is_named_once_plex_answers(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job names it, tells Plex and counts it; a Plex that is away leaves it to a later hour."""
    monkeypatch.setattr(kinds, "KINDS", ())
    monkeypatch.setattr(PlexGone, "run", lambda _self, _started: {})
    told: list[Path] = []
    monkeypatch.setattr("personalscraper.api.plex.PlexClient.changed", lambda _self, one: not told.append(one))
    _item, folder = library.movie("Caf\u00e9", "593", age=30 * DAY)
    (folder / "Caf\u00e9-poster.jpg").write_bytes(jpeg())

    _with_plex(library, monkeypatch, answers=False)
    assert "posters_for_plex" not in _pass(library)
    assert (list(folder.glob("poster.jpg")), told) == ([], [])

    _with_plex(library, monkeypatch)
    assert _pass(library)["posters_for_plex"] == 1
    assert (folder / "poster.jpg").read_bytes() == jpeg()
    assert told == [folder]


def test_the_images_of_the_episodes_are_given_where_there_is_a_plex(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job hands the shows of the library over, and its figures are the run's; without a Plex nothing is asked."""
    monkeypatch.setattr(kinds, "KINDS", ())
    monkeypatch.setattr(PlexGone, "run", lambda _self, _started: {})
    library.index.episodes(library.index.item("Show", kind="show", tvdb="1"), 1, [1])
    seen: list[str] = []

    def run(_self: EpisodeImages, shows: Iterable[IndexItem], *_others: object) -> dict[str, int]:
        """Note the shows."""
        seen.extend(item.title for item in shows)
        return {"episode_images_for_plex": 3}

    monkeypatch.setattr(EpisodeImages, "run", run)
    assert "episode_images_for_plex" not in _pass(library)

    _with_plex(library, monkeypatch)
    assert _pass(library)["episode_images_for_plex"] == 3
    assert seen == ["Show"]


def test_a_poster_obtained_is_in_the_index_when_the_pages_are_told(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list draws the folder's poster once the index knows of it, which took the supervisor's next hour, unsaid.

    A pass that obtains nothing tells nobody.
    """
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)
    index_db = library.config.indexer.db_path
    assert index_db is not None

    def obtain(_context: object, medium: OwedMedium) -> Attempt:
        """Put the poster in the folder, as the images' kind does: the index is told beside it."""
        (medium.folder / "Solaris-trailer.mp4").write_bytes(b"trailer")
        disk, rel_path = library.index.conn.execute(
            "SELECT p.disk_id, p.rel_path FROM path p WHERE p.rel_path LIKE '%Solaris'"
        ).fetchone()
        payload = {"rel_path": f"{rel_path}/Solaris-poster.jpg", "kind": "poster"}
        publish_event(disk, op="artwork_write", payload=payload, db_path=index_db, source="scraper")
        return Attempt(Outcome.OBTAINED)

    monkeypatch.setattr(kinds, "KINDS", (library.kind(obtain=obtain),))
    bus, shown = EventBus(), list[bool]()

    def read(_event: LibraryEpisodesCorrected) -> None:
        """Read the list as the open page does."""
        with LibraryIndex(index_db).reader() as reader:
            shown.extend(item.has_local_poster for item in reader.live_items())

    bus.subscribe(LibraryEpisodesCorrected, read)

    _pass(library, bus)
    assert shown == [True]
    _pass(library, bus)

    assert shown == [True]
    assert (folder / "Solaris-trailer.mp4").exists()


def test_the_images_obtained_are_in_the_index_at_the_supervisor_s_next_cycle(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forty-eight images of a show's episodes waited for the weekly scan: no row of the outbox names one.

    A try that brought some and is not over has them known too; one that brought nothing owes nothing.
    """
    for module in ("app.tunnels.filed_index", "dispatch.post_maintenance"):
        monkeypatch.setattr(f"personalscraper.{module}.is_mounted", lambda _path: True)
    media = [library.movie(title, tmdb, age=30 * DAY) for title, tmdb in (("Solaris", "593"), ("Stalker", "1398"))]
    folders = [folder for _item, folder in media]
    disk = library.config.disks[0].model_copy(update={"path": library.root})
    library.config = library.config.model_copy(update={"disks": [disk]})
    with library.index.conn:
        library.index.conn.execute("UPDATE disk SET label = ?", (disk.id,))
        library.index.conn.executemany(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
            [(item, str(folder)) for item, folder in media],
        )

    def obtain(_context: object, medium: OwedMedium) -> Attempt:
        """Bring an image for the first, nothing for the second."""
        if medium.folder == folders[1]:
            return Attempt(Outcome.NOTHING)
        (medium.folder / "S01E01 - One-thumb.jpg").write_bytes(jpeg())
        return Attempt(Outcome.MORE, came=True)

    monkeypatch.setattr(kinds, "KINDS", (library.kind(obtain=obtain),))

    def held() -> list[str]:
        """The images the index counts."""
        rows = library.index.conn.execute("SELECT filename FROM media_file WHERE filename LIKE '%.jpg'")
        return [name for (name,) in rows]

    _pass(library)
    assert held() == []

    assert settle_owed(library.config, event_bus=EventBus(), registry=None, reconcile=None) == 1

    assert held() == ["S01E01 - One-thumb.jpg"]
