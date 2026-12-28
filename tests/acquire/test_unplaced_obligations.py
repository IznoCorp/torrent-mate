"""An obligation whose torrent's filing is recorded nowhere holds the folder it may concern, and no other.

Unknown is never free, and never everything: the deletion permit refuses the library folder that what is known of the
torrent fits (its medium's ids, a title, a file still bearing its release's name), and lets the others go.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority, StrictDeletePermit
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW, FilingBreak
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_HASH = "c0de" * 10
_ECONOMIES = {
    "rivertrack": TrackerEconomyConfig.model_validate({"target_ratio": 1, "min_seed_time": "72h", "min_ratio": 1.0})
}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An acquisition store holding one obligation still owed, its path never written.

    Args:
        tmp_path: The test's directory.

    Yields:
        It.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    opened.seed.add(
        SeedObligation(
            info_hash=_HASH,
            source_tracker="rivertrack",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(time.time()),
        )
    )
    try:
        yield opened
    finally:
        opened.close()


def _authority(store: ConcreteAcquireStore) -> DeleteAuthority:
    """The pipeline's deletion authority over the store, with no download client.

    Args:
        store: The store.

    Returns:
        It.
    """
    return DeleteAuthority(
        store=store, torrent_client=None, economy=_ECONOMIES, scope=None, event_bus=EventBus(), entry_tracker=None
    )


def _lost(
    store: ConcreteAcquireStore, staged: Path, *, kind: str = "episode", ref: MediaRef | None = None, name: str = ""
) -> None:
    """Record its torrent in a staged folder that is no longer there.

    Args:
        store: The store.
        staged: The folder.
        kind: What the grab fetched.
        ref: Its medium.
        name: Its release's name.
    """
    ref = ref or MediaRef(tvdb_id=403245)
    store.provenance.upsert_grab(_HASH, followed_id=None, media_ref=ref, kind=kind, grabbed_at=7, release_name=name)
    store.provenance.set_ingest(_HASH, ingest_path=str(staged), ingested_at=8)


def _show(library: Path, name: str, tvdb: int | None = None, file: str = "S01E01 - Pilot.mkv") -> Path:
    """Lay a show in the library.

    Args:
        library: The library.
        name: Its folder.
        tvdb: Its id; ``None`` writes no sheet.
        file: Its one episode.

    Returns:
        Its folder.
    """
    show = library / name
    (show / "Saison 01").mkdir(parents=True)
    (show / "Saison 01" / file).write_bytes(b"video")
    (show / "Saison 01" / "S01E01 - Pilot.nfo").write_text("<episodedetails><title>Pilot</title></episodedetails>")
    if tvdb is not None:
        (show / "tvshow.nfo").write_text(
            f'<tvshow><title>x</title><uniqueid type="tvdb" default="true">{tvdb}</uniqueid></tvshow>'
        )
    return show


def _film(library: Path, name: str, tmdb: int | None = None) -> Path:
    """Lay a film in the library.

    Args:
        library: The library.
        name: Its folder.
        tmdb: Its id; ``None`` writes no sheet.

    Returns:
        Its folder.
    """
    film = library / name
    film.mkdir(parents=True)
    (film / f"{name}.mkv").write_bytes(b"video")
    if tmdb is not None:
        (film / f"{name}.nfo").write_text(
            f'<movie><title>x</title><uniqueid type="tmdb" default="true">{tmdb}</uniqueid></movie>'
        )
    return film


def test_the_folder_of_the_same_medium_is_kept_and_the_others_go(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """By its id, whatever each is titled: the veto says it does not know, never that a debt is known."""
    _lost(store, tmp_path / "staging" / "Drift")
    same, other = _show(tmp_path / "tv", "Dérive (2020)", 403245), _show(tmp_path / "tv", "Drift (2020)", 7)
    authority = _authority(store)

    held = authority.may_delete(same)

    assert held is not ALLOW and getattr(held, "filing_unknown", False)
    assert "not recorded" in str(held) and getattr(held, "owed_until", 0) is None
    assert authority.may_delete(same / "Saison 01") is not ALLOW
    assert authority.may_delete(same / "Saison 01" / "S01E01 - Pilot.mkv") is not ALLOW
    assert authority.may_delete(other) is ALLOW
    assert authority.may_delete(_show(tmp_path / "tv", "Silo (2023)")) is ALLOW


@pytest.mark.parametrize(
    ("release", "folder", "kept"),
    [
        ("Drift.S01E01.1080p.WEB-GRP", "Drift (2020)", True),
        ("Drift.2020.S01.MULTi.1080p.WEB-GRP", "Drift (2020)", True),
        ("Loups.garous.S03E04.VOF.1080p.WEB-GRP", "Loups garous (2024)", True),
        ("L.Institut.S02E07.MULTi.1080p.WEB-GRP", "L'Institut (2025)", True),
        ("Les.Cameras.Cachees.S01.VOF.1080p-GRP", "Les caméras cachées (2026)", True),
        ("Drift.Away.S01E01.1080p.WEB-GRP", "Drift (2020)", False),
        ("Silo.S01E01.1080p.WEB-GRP", "Drift (2020)", False),
    ],
)
def test_without_ids_the_title_decides(
    store: ConcreteAcquireStore, tmp_path: Path, release: str, folder: str, kept: bool
) -> None:
    """A release's name opens with the folder's title, and nothing of a longer title follows it."""
    _lost(store, tmp_path / "staging" / "x", name=release)

    decision = _authority(store).may_delete(_show(tmp_path / "tv", folder))

    assert (decision is not ALLOW) is kept


def test_a_file_still_bearing_the_release_s_name_is_enough(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The folder's title says nothing of it, its own file does."""
    _lost(store, tmp_path / "staging" / "x", name="Drift.S01E11.1080p.WEB-GRP")
    show = _show(tmp_path / "tv", "Dérive (2020)", file="Drift.S01E11.1080p.WEB-GRP.mkv")

    assert _authority(store).may_delete(show) is not ALLOW


@pytest.mark.parametrize(
    ("kind", "folder", "kept"),
    [("movie", "Drift (2020)", True), ("movie", "Drift (1998)", False), ("episode", "Drift (2020)", False)],
    ids=["the-film", "another-year-s", "a-show-s-torrent"],
)
def test_a_film_is_told_from_its_namesakes(
    store: ConcreteAcquireStore, tmp_path: Path, kind: str, folder: str, kept: bool
) -> None:
    """Another year is another film, and a show's torrent is in no film's folder."""
    _lost(store, tmp_path / "staging" / "x", kind=kind, name="Drift.2020.1080p.WEB-GRP")
    sheet = _film(tmp_path / "films", folder)
    (sheet / "movie.nfo").write_text("<movie><title>Drift</title></movie>")

    assert (_authority(store).may_delete(sheet) is not ALLOW) is kept


@pytest.mark.parametrize("where", ["staged", "never-ingested", "removed-by-hand", "met"])
def test_a_torrent_known_elsewhere_or_met_holds_nothing(
    store: ConcreteAcquireStore, tmp_path: Path, where: str
) -> None:
    """Still in the staging, not there yet, taken out of it by a person, or owing nothing any more."""
    staged = tmp_path / "staging" / "Drift"
    if where == "never-ingested":
        store.provenance.upsert_grab(
            _HASH, followed_id=None, media_ref=MediaRef(tvdb_id=403245), kind="episode", grabbed_at=7
        )
    else:
        _lost(store, staged)
    if where == "staged":
        staged.mkdir(parents=True)
    if where == "removed-by-hand":
        store.provenance.close_path(str(staged))
    if where == "met":
        standing = store.seed.find_active_by_hash(_HASH)
        assert standing is not None and standing.id is not None
        store.seed.release(standing.id, 9, "goneFromClient")

    show = _show(tmp_path / "tv", "Drift (2020)", 403245)
    assert _authority(store).may_delete(show) is ALLOW


def test_a_torrent_nothing_identifies_does_not_hold_the_library(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """No provenance, no acquisition: tied to no folder, it holds none, or every deletion would be refused."""
    show = _show(tmp_path / "tv", "Drift (2020)", 403245)

    assert _authority(store).may_delete(show) is ALLOW


def test_the_library_s_own_permit_and_the_filing_read_it_too(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The screens' deletion refuses it, and a filing over the folder waits when the client cannot be read."""
    _lost(store, tmp_path / "staging" / "Drift")
    show = _show(tmp_path / "tv", "Drift (2020)", 403245)

    screens = StrictDeletePermit(tmp_path / "acquire.db", economies=_ECONOMIES).may_delete(show)

    assert getattr(screens, "filing_unknown", False)
    assert _authority(store).filing_break(show) is FilingBreak.UNREADABLE


@pytest.mark.parametrize("content", [b"<tvshow><title>", b"", b"\x00\x01"], ids=["truncated", "empty", "binary"])
@pytest.mark.parametrize("title", ["Drift (2020)", "Silo (2023)"])
def test_a_folder_whose_sheet_cannot_be_read_is_refused_whatever_its_name(
    store: ConcreteAcquireStore, tmp_path: Path, content: bytes, title: str
) -> None:
    """An unreadable sheet is not one without ids: the folder may be the torrent's under another title."""
    _lost(store, tmp_path / "staging" / "Drift")
    show, film = _show(tmp_path / "tv", title), _film(tmp_path / "films", title)
    (show / "tvshow.nfo").write_bytes(content)
    (film / "movie.nfo").write_bytes(content)

    assert _authority(store).may_delete(show) is not ALLOW
    assert _authority(store).may_delete(show / "Saison 01") is not ALLOW
    assert _authority(store).may_delete(film) is not ALLOW


def test_an_unreadable_show_is_no_film_s_and_a_readable_sheet_beside_an_unreadable_one_speaks(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A tvshow.nfo is a show's whatever it holds; a film with one good sheet is known."""
    _lost(store, tmp_path / "staging" / "Drift", kind="movie", ref=MediaRef(tmdb_id=5))
    show = _show(tmp_path / "tv", "Drift (2020)")
    (show / "tvshow.nfo").write_bytes(b"")
    known = _film(tmp_path / "films", "Silo (2023)", tmdb=7)
    (known / "a.nfo").write_bytes(b"<movie>")

    assert _authority(store).may_delete(show) is ALLOW
    assert _authority(store).may_delete(known) is ALLOW


@pytest.mark.parametrize("named", [403245, 403999], ids=["grabbed-for", "corrected-to"])
def test_a_corrected_folder_s_torrent_holds_both_media(store: ConcreteAcquireStore, tmp_path: Path, named: int) -> None:
    """Its files may lie under either identity while its filing is not known: neither folder is free.

    Args:
        store: The store.
        tmp_path: The test's directory.
        named: The medium the library folder's sheet names.
    """
    staged = tmp_path / "staging" / "Drift"
    _lost(store, staged)
    store.provenance.set_scraped_ref(str(staged), MediaRef(tvdb_id=403999))
    folder = _show(tmp_path / "library", "Another Title (2020)", named)

    assert _authority(store).may_delete(folder) is not ALLOW


def test_a_corrected_folder_s_kind_is_not_its_grab_s(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Grabbed as a film and said to be a show: the show's folder is held, whatever the grab was."""
    staged = tmp_path / "staging" / "Drift"
    _lost(store, staged, kind="movie", ref=MediaRef(tmdb_id=5))
    store.provenance.set_scraped_ref(str(staged), MediaRef(tvdb_id=403999))

    assert _authority(store).may_delete(_show(tmp_path / "library", "Another (2020)", 403999)) is not ALLOW
