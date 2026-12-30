"""The journey of an episode the scrape did not place, beside those of episodes it placed, on one staged show.

The show verifies as soon as one episode is placed. The journey of one that is not placed is refused at its own
verification; the filing another journey makes leaves its files, its records and its card alone.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.arrivals import StagingTree
from personalscraper.app.tunnels.audio_check import AskSearch
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import BlockReason, FilingUnit, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import (
    CardReads,
    CardRequester,
    RequesterVia,
    staged_owners,
    staging_media_id,
)
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.staged_contents import left_by_filing
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.enforce.structure_validator import validate_structure
from personalscraper.episode_names import covered_episodes
from personalscraper.naming_patterns import release_key
from personalscraper.verify.unplaced import releases_left, unplaced_entries
from tests._destruction_journal import RecordingJournal
from tests.dispatch.test_filing_precedence import config, disk
from tests.fixtures.torrent_scope import SCOPE
from tests.unit.app.tunnels.test_service import _SYSTEM

if TYPE_CHECKING:
    from personalscraper.acquire.context import AcquireContext

__all__ = ["config", "disk"]

_KEY = "tvdb:403245"
_RAW_11 = "Drift.S01E11.1080p.WEB-GRP"
_RAW_58 = "Drift.S01E05E08.1080p.WEB-GRP"
_SEASON = "Saison 01"


def _journey(name: str, release: str, show: Path, *, chosen_at: int = 100, **fields: object) -> Tunnel:
    """A journey sorted into the show, waiting for its verification.

    Args:
        name: Its id.
        release: Its release's name.
        show: The staged show.
        chosen_at: When it was chosen.
        **fields: What differs.

    Returns:
        The journey.
    """
    tunnel = Tunnel(id=TunnelId(name), created_at=900, updated_at=900)
    tunnel.info_hash = name[0] * 40
    tunnel.media_key, tunnel.release_name, tunnel.chosen_at = _KEY, release, chosen_at
    tunnel.advance(Rung.ENFORCE, 950)
    tunnel.staging_path = str(show)
    tunnel.pass_rung(951)
    for key, value in fields.items():
        setattr(tunnel, key, value)
    return tunnel


def _staged(config: Config, *files: str) -> Path:
    """Stage a scraped show that verifies, with its first episode placed.

    Args:
        config: The config.
        *files: What else it holds, by path below it.

    Returns:
        Its folder.
    """
    show = config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text(
        "<tvshow><title>Drift</title><year>2020</year><genre>Drame</genre>"
        '<uniqueid type="tvdb" default="true">403245</uniqueid><uniqueid type="imdb">tt123</uniqueid></tvshow>'
    )
    for image in ("poster.jpg", "fanart.jpg"):
        (show / image).write_bytes(b"image")
    for file in ("Saison 01/S01E01 - Pilot.mkv", *files):
        path = show / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file.encode())
        if path.parent == season:
            path.with_suffix(".nfo").write_text(
                '<episodedetails><uniqueid type="tvdb" default="true">9001</uniqueid></episodedetails>'
            )
    return show


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An empty store.

    Args:
        tmp_path: The test's directory.

    Yields:
        It.
    """
    opened = AppStore(tmp_path / "app.db")
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def run(config: Config, store: AppStore, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], TunnelRunOutcome]:
    """Run a journey through the real verification and the real filing.

    Args:
        config: The config.
        store: The store.
        monkeypatch: The test's monkeypatch.

    Returns:
        What runs one by its id.
    """
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", lambda *_a, **_k: None
    )
    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", lambda *_a, **_k: None)
    clock = itertools.count(1000).__next__

    def one(name: str, acquire: object = None, ask_search: AskSearch | None = None) -> TunnelRunOutcome:
        """Run one journey.

        Args:
            name: Its id.
            acquire: The acquire lobe its filing records with, if any.
            ask_search: What asks the search of a release set aside, if anything does.

        Returns:
            How its run ended.
        """
        kernels = EngineKernels(
            config=config,
            settings=Settings(),
            event_bus=EventBus(),
            registry=MagicMock(),
            torrent_client=None,
            acquire=cast("AcquireContext | None", acquire),
            destruction=RecordingJournal(),
            filings=store.tunnels,
            ask_search=ask_search,
        )
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={Rung.VERIFY: kernels.verify, Rung.DISPATCH: kernels.dispatch},
            data_dir=config.paths.data_dir,
            event_bus=EventBus(),
            clock=clock,
            writer_running=lambda: False,
        )
        return run_tunnel(TunnelId(name), context)

    return one


def _read(store: AppStore, name: str) -> Tunnel:
    """Read a journey.

    Args:
        store: The store.
        name: Its id.

    Returns:
        It.
    """
    tunnel = store.tunnels.get(TunnelId(name))
    assert tunnel is not None
    return tunnel


@pytest.mark.parametrize("first", ["placed", "unplaced"])
def test_each_episode_is_judged_on_its_own_file(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome], first: str
) -> None:
    """Whichever climbs first: the placed episode is filed alone, the other stays blocked with its file and card."""
    raw = f"{_RAW_11}/{_RAW_11}.mkv"
    show = _staged(config, raw)
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    store.tunnels.save(_journey("b", _RAW_11, show, chosen_at=200))

    outcomes = {name: run(name) for name in (("a", "b") if first == "placed" else ("b", "a"))}

    assert outcomes == {"a": TunnelRunOutcome.DONE, "b": TunnelRunOutcome.BLOCKED}
    blocked = _read(store, "b")
    assert (blocked.rung, blocked.state) == (Rung.VERIFY, TunnelState.BLOCKED)
    assert "season_structure" in str(blocked.block_details)
    assert (show / raw).read_bytes() == raw.encode()
    filed = _read(store, "a").filed_path
    assert filed is not None
    assert sorted(one.name for one in Path(filed).rglob("*.mkv")) == ["S01E01 - Pilot.mkv"]
    assert store.tunnels.filed(FilingUnit(_KEY, 1, 11)) is None

    # « Relancer » asks the verification again: it answers as before, the journey never ends on a vanished folder.
    blocked.resume(2000)
    store.tunnels.save(blocked)
    assert run("b") is TunnelRunOutcome.BLOCKED
    assert (show / raw).exists()


def test_an_unplaced_episode_refused_after_the_show_was_renamed_is_still_followed(
    config: Config, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """Its verification renames the show, then refuses it: both journeys are on the new name, and the other files.

    Args:
        config: The config.
        store: The store.
        run: Runs a journey.
    """
    named = _staged(config, f"{_RAW_11}.mkv")
    show = named.rename(named.with_name("Drift"))
    store.tunnels.save(_journey("late", _RAW_11, show))
    store.tunnels.save(_journey("first", "Drift.S01E01.1080p.WEB-GRP", show))

    assert run("late") is TunnelRunOutcome.BLOCKED

    assert [_read(store, name).staging_path for name in ("late", "first")] == [str(named)] * 2
    assert run("first") is TunnelRunOutcome.DONE
    assert run("late") is TunnelRunOutcome.IDLE
    late = _read(store, "late")
    assert (late.state, late.rung) == (TunnelState.BLOCKED, Rung.VERIFY)
    assert (named / f"{_RAW_11}.mkv").is_file()


def test_a_double_episode_left_owns_none_of_those_filed(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """``S01E05E08``, chosen later, covers E06 and E07 too: they are recorded with the release that brought them."""
    raw = f"{_RAW_58}/{_RAW_58}.mkv"
    show = _staged(config, raw, "Saison 01/S01E06-E07 - Both.mkv")
    store.tunnels.save(_journey("a", "Drift.S01E06E07.1080p.WEB-GRP", show))
    store.tunnels.save(_journey("b", _RAW_58, show, chosen_at=200))

    assert run("b") is TunnelRunOutcome.BLOCKED
    assert run("a") is TunnelRunOutcome.DONE

    in_place = store.tunnels.filed(FilingUnit(_KEY, 1, 6))
    assert in_place is not None and in_place.tunnel_id == "a"
    assert (show / raw).exists()


def test_the_journeys_left_on_the_show_by_a_person_end_with_their_own_files_only(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """Of two left as they were: the one whose episode is filed ends done, the other keeps its file and its hold."""
    show = _staged(config, f"{_RAW_11}/{_RAW_11}.mkv", "Saison 01/S01E02 - Two.mkv")
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    for name, release in (("b", _RAW_11), ("c", "Drift.S01E02.1080p.WEB-GRP")):
        left = _journey(name, release, show)
        left.advance(Rung.SCRAPE, 952)
        left.block(BlockReason.IDENTITY_PENDING, {}, 953)
        left.done(960)
        assert left.holds_set_aside
        store.tunnels.save(left)

    assert run("a") is TunnelRunOutcome.DONE

    assert _read(store, "b").holds_set_aside
    assert _read(store, "c").state is TunnelState.DONE


def test_an_episode_a_later_choice_holds_is_answered_while_its_file_is_staged(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """The library holds a later E11: the raw one left in the staging is not closed as outranked by a filing."""
    from personalscraper.app.tunnels.model import FiledRelease

    show = _staged(config, f"{_RAW_11}/{_RAW_11}.mkv")
    store.tunnels.save(_journey("z", "Drift.S01E11.2160p", show / "elsewhere", chosen_at=500))
    store.tunnels.record_filed(FiledRelease(FilingUnit(_KEY, 1, 11), TunnelId("z"), None, "Later", 500, 510))
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    store.tunnels.save(_journey("b", _RAW_11, show))

    assert run("a") is TunnelRunOutcome.DONE
    assert run("b") is TunnelRunOutcome.BLOCKED


def test_a_pack_files_what_is_placed_and_the_rest_is_a_staged_folder_of_its_own(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """A season pack of which one episode is unknown: the others are filed, that one is still said by the staging."""
    show = _staged(config, "Saison 01/S01E02 - Two.mkv", "Drift.S01.1080p/Drift.S01E11.mkv")
    store.tunnels.save(_journey("a", "Drift.S01.1080p", show, carried=((1, 1), (1, 2), (1, 11))))

    assert run("a") is TunnelRunOutcome.DONE

    assert [folder.path for folder in StagingTree(config).staged_folders()] == [str(show)]
    assert not _read(store, "a").carries_staged_folder


def test_the_journeys_stopped_alike_share_one_staged_medium_and_one_answer(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """Two episodes left, the journey that filed opened last: both cards name the folder, « Relancer » sends both on."""
    raw_12 = "Drift.S01E12.1080p.WEB-GRP"
    show = _staged(config, f"{_RAW_11}/{_RAW_11}.mkv", f"{raw_12}/{raw_12}.mkv")
    store.tunnels.save(_journey("b", _RAW_11, show))
    store.tunnels.save(_journey("c", raw_12, show))
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show, created_at=940))
    assert [run("a"), run("b"), run("c")] == [
        TunnelRunOutcome.DONE,
        TunnelRunOutcome.BLOCKED,
        TunnelRunOutcome.BLOCKED,
    ]
    acquisitions = MagicMock()
    acquisitions.acquisition.return_value = acquisitions.grabbed_by.return_value = None
    acquisitions.acquisitions_in.return_value = ()
    root = config.paths.staging_dir
    reads = CardReads(
        tunnels=store.tunnels,
        acquisitions=acquisitions,
        downloads=MagicMock(),
        folders=StagingTree(config),
        owner=CardRequester(AccountId("owner"), "Owner", RequesterVia.QBITTORRENT),
        staging_root=root,
    )
    tunnels = store.tunnels.listed()
    folder = staging_media_id(str(show), PurePosixPath(root))
    owners = staged_owners(tunnels, {folder}, PurePosixPath(root))

    named = {str(one.id): reads._tunnel_card(one, owners=owners).media_id for one in tunnels}

    assert named == {"a": None, "b": folder, "c": folder}

    TunnelService(store=store, event_bus=EventBus()).requeue(_SYSTEM, TunnelId("b"))
    assert [_read(store, name).state for name in "bc"] == [TunnelState.QUEUED, TunnelState.QUEUED]


@pytest.mark.parametrize("raw", [f"{_RAW_11}.mkv", f"{_SEASON}/{_RAW_11}.mkv"], ids=["at-the-root", "in-its-season"])
def test_a_loose_episode_nothing_knows_holds_no_other_back(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome], raw: str
) -> None:
    """« Maid » (dev replay, 2026-12-28): its loose S01E14, moved raw into the season, had the whole show refused.

    The enforcement leaves it where it is; a folder where an earlier one moved it is sent on by « Relancer ».
    """
    beside = str(Path(raw).with_suffix(".fr.srt"))
    show = _staged(config, raw, beside)
    # A longer number that starts alike is another episode, and the pilot's own files are the pilot's.
    (show / _SEASON / "S01E01 - Pilot.fr.srt").write_bytes(b"pilot")
    for sheet in show.rglob("Drift*.nfo"):
        sheet.unlink()
    validate_structure(Settings(), config, bus=EventBus(), item=show)
    assert (show / raw).is_file()
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    store.tunnels.save(_journey("b", _RAW_11, show, chosen_at=200))

    assert run("a") is TunnelRunOutcome.DONE
    assert run("b") is TunnelRunOutcome.BLOCKED

    filed = _read(store, "a").filed_path
    assert filed is not None
    assert sorted(one.name for one in Path(filed).rglob("*") if one.suffix in {".mkv", ".srt"}) == [
        "S01E01 - Pilot.fr.srt",
        "S01E01 - Pilot.mkv",
    ]
    assert (show / raw).read_bytes() == raw.encode()
    assert (show / beside).is_file()
    assert "season_structure" in str(_read(store, "b").block_details)

    # A later episode of the show, placed beside it, is filed too.
    (show / _SEASON).mkdir(exist_ok=True)
    (show / _SEASON / "S01E02 - Two.mkv").write_bytes(b"two")
    store.tunnels.save(_journey("c", "Drift.S01E02.1080p.WEB-GRP", show, chosen_at=300))
    assert run("c") is TunnelRunOutcome.DONE
    assert (Path(filed) / _SEASON / "S01E02 - Two.mkv").is_file()
    assert (show / raw).is_file()


def test_a_season_that_holds_only_what_nothing_knows_makes_no_folder_in_the_library(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """Its folder stays whole in the staging: an empty season is no season of the library."""
    raw = "Saison 02/Drift.S02E09.1080p.WEB-GRP.mkv"
    show = _staged(config, raw)
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))

    assert run("a") is TunnelRunOutcome.DONE

    filed = _read(store, "a").filed_path
    assert filed is not None
    assert [one.name for one in Path(filed).iterdir() if one.is_dir()] == [_SEASON]
    assert (show / raw).is_file()


def test_a_raw_file_named_from_a_placed_one_stays_with_its_own_files(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome]
) -> None:
    """« S01E02.1080p.WEB.mkv » beside « S01E02.mkv », which the library accepts: each keeps its own subtitles."""
    raw = [f"{_SEASON}/S01E02.1080p.WEB{suffix}" for suffix in (".mkv", ".fr.srt")]
    placed = [f"{_SEASON}/S01E02{suffix}" for suffix in (".mkv", ".fr.srt")]
    show = _staged(config, *raw, *placed)
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))

    assert run("a") is TunnelRunOutcome.DONE

    filed = _read(store, "a").filed_path
    assert filed is not None
    assert [(Path(filed) / one).exists() for one in (*raw, *placed)] == [False, False, True, True]
    assert [(show / one).read_bytes() for one in raw] == [one.encode() for one in raw]
    assert not any((show / one).exists() for one in placed)


@pytest.mark.parametrize("number", ["S01E11", "S02E09"], ids=["beside-a-placed-one", "alone-in-its-season"])
def test_the_subtitles_an_earlier_enforcement_parted_from_their_video_stay_too(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome], number: str
) -> None:
    """The move took the video alone into the season: its subtitles, left at the show's root, are still its own."""
    name = f"Drift.{number}.1080p.WEB-GRP"
    show = _staged(config, f"{name}.mkv", f"{name}.fr.srt")
    sheet = show / "tvshow.nfo"
    said = sheet.read_text()
    sheet.unlink()  # a show not scraped yet is what the move still runs on
    validate_structure(Settings(), config, bus=EventBus(), item=show)
    sheet.write_text(said)
    moved = show / f"Saison {number[1:3]}" / f"{name}.mkv"
    assert moved.is_file()
    assert (show / f"{name}.fr.srt").is_file()
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))

    assert run("a") is TunnelRunOutcome.DONE

    filed = _read(store, "a").filed_path
    assert filed is not None
    assert not [one.name for one in Path(filed).rglob("Drift*")]
    assert moved.is_file()
    assert (show / f"{name}.fr.srt").is_file()


def test_a_raw_name_that_starts_as_a_placed_one_takes_none_of_its_files(config: Config) -> None:
    """« S01E1.mkv » beside « S01E10 - Ten.mkv » and its subtitles: only the raw one and its own stay."""
    show = _staged(
        config,
        *(f"{_SEASON}/{name}" for name in ("S01E1.mkv", "S01E1.srt", "S01E10 - Ten.mkv", "S01E10 - Ten.srt")),
    )

    assert unplaced_entries(show) == {Path(_SEASON, name) for name in ("S01E1.mkv", "S01E1.nfo", "S01E1.srt")}


@pytest.mark.parametrize(
    ("release", "carried", "beside", "left"),
    [
        pytest.param("Drift.S01E11.WEB", (), (), True, id="its-lone-episode-is-left"),
        pytest.param("Drift.S01E01.WEB", (), (), False, id="its-lone-episode-is-placed"),
        pytest.param("Drift.S01.WEB", ((1, 1), (1, 11)), (), False, id="a-pack-partly-placed"),
        pytest.param("Drift.S02.WEB", ((1, 11), (1, 12)), (), True, id="a-pack-wholly-left"),
        pytest.param("Drift", (), (), True, id="a-torrent-s-unknown-episodes-and-an-unclaimed-file"),
        pytest.param("Drift", (), ("Drift.S01E11.WEB",), False, id="unknown-episodes-every-file-left-claimed"),
    ],
)
def test_what_a_journey_brought_says_whether_it_is_left(
    config: Config, release: str, carried: tuple[tuple[int, int], ...], beside: tuple[str, ...], left: bool
) -> None:
    """The reading of one journey, by its release's name, else by what its sort read."""
    show = _staged(config, f"{_RAW_11}/{_RAW_11}.mkv")
    tunnel = _journey("a", release, show, carried=carried)
    others = [_journey(name, one, show) for name, one in zip("bc", beside, strict=False)]

    assert left_by_filing(tunnel, show, [tunnel, *others]) is left


@pytest.mark.parametrize("raw", [f"{_RAW_11}.mkv", f"{_SEASON}/{_RAW_11}.mkv"], ids=["at-the-root", "in-its-season"])
def test_a_folder_dropped_whole_in_the_show_s_place_files_the_episodes_known(
    config: Config, disk: Path, store: AppStore, run: Callable[[str], TunnelRunOutcome], raw: str
) -> None:
    """« Maid (2021) » dropped with E01 and E14 (dev replay, 2026-12-28): nothing was filed, « Relancer » failed again.

    Its journey bears the folder's name, which says no episode. What the filing leaves is a folder of its own, whose
    next journey is refused with its file in place, and files nothing raw.
    """
    show = _staged(config, raw, str(Path(raw).with_suffix(".fr.srt")))
    raw_sheet = (show / raw).with_suffix(".nfo")
    raw_sheet.unlink(missing_ok=True)
    dropped = _journey("a", show.name, show, info_hash=None)
    dropped.advance(Rung.VERIFY, 952)
    dropped.block(BlockReason.STEP_ERROR, {}, 953)
    dropped.resume(954)
    store.tunnels.save(dropped)

    assert run("a") is TunnelRunOutcome.DONE

    filed = _read(store, "a").filed_path
    assert filed is not None
    placed = [one.name for one in Path(filed).rglob("*") if one.suffix in {".mkv", ".srt"}]
    assert placed == ["S01E01 - Pilot.mkv"]
    assert (show / raw).read_bytes() == raw.encode()
    assert [folder.path for folder in StagingTree(config).staged_folders()] == [str(show)]
    assert store.tunnels.filed(FilingUnit(_KEY, 1, 11)) is None

    # The arrivals watch opens a journey for what is left; it asks for an act, as often as it is sent on.
    store.tunnels.save(_journey("b", show.name, show, info_hash=None, chosen_at=300))
    for _ in range(2):
        assert run("b") is TunnelRunOutcome.BLOCKED
        assert (show / raw).read_bytes() == raw.encode()
        left = _read(store, "b")
        assert left.rung is Rung.VERIFY
        left.resume(2000)
        store.tunnels.save(left)
    assert [one.name for one in Path(filed).rglob("*.mkv")] == ["S01E01 - Pilot.mkv"]


@pytest.mark.parametrize(
    ("beside", "left"),
    [
        pytest.param((), False, id="nobody-else-can-have-brought-it"),
        pytest.param(("Drift.S01E01.WEB",), True, id="the-placed-one-is-another-s"),
        pytest.param(("Drift.S01E02.WEB",), False, id="another-brought-something-else"),
        pytest.param(("Drift.Pack.WEB",), True, id="another-s-episodes-are-unknown-too"),
    ],
)
def test_a_dropped_folder_owns_the_placed_episode_no_other_can_have_brought(
    config: Config, beside: tuple[str, ...], left: bool
) -> None:
    """In doubt, whoever is beside it, the folder is not taken as filed."""
    show = _staged(config, f"{_RAW_11}/{_RAW_11}.mkv")
    dropped = _journey("a", show.name, show, info_hash=None)
    others = [_journey(name, one, show) for name, one in zip("bc", beside, strict=False)]

    assert left_by_filing(dropped, show, [dropped, *others]) is left


def test_a_torrent_left_whole_never_ends_on_the_episode_of_another(
    config: Config, disk: Path, store: AppStore, run: Callable[..., TunnelRunOutcome], tmp_path: Path
) -> None:
    """Its name and its sort say no episode, and its only video is unplaced: in doubt, nothing is recorded filed."""
    show = _staged(config, "Drift.Pack.WEB/drift-late.mkv")
    store.tunnels.save(_journey("a", "Drift.Other.WEB", show))
    store.tunnels.save(_journey("d", show.name, show, info_hash=None))
    acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        acquire.seed.add(
            SeedObligation(info_hash="a" * 40, source_tracker="c411", min_seed_time_s=60, min_ratio=0.0, added_at=7)
        )
        authority = DeleteAuthority(
            store=acquire, torrent_client=None, economy={}, scope=SCOPE, event_bus=EventBus(), entry_tracker=None
        )

        outcomes = [run(name, SimpleNamespace(store=acquire, delete_authority=authority)) for name in "ad"]

        owed = acquire.seed.find_active_by_hash("a" * 40)
        assert outcomes == [TunnelRunOutcome.BLOCKED, TunnelRunOutcome.BLOCKED]
        assert owed is not None and owed.dispatched_path is None
        assert _read(store, "a").filed_path is None
        assert (show / "Drift.Pack.WEB" / "drift-late.mkv").is_file()
        assert (show / _SEASON / "S01E01 - Pilot.mkv").is_file()
    finally:
        acquire.close()


_TAKEN = "Drift.S01E01.2160p.WEB-GRP"
_PACK = "Drift.S01.1080p.WEB-GRP"


@pytest.mark.parametrize(
    "unknown", [{}, {"chosen_at": None}, {"media_key": None}], ids=["dated", "undated", "medium-unknown"]
)
@pytest.mark.parametrize(
    ("release", "files", "stays"),
    [
        pytest.param(_RAW_11, (f"{_RAW_11}/{_RAW_11}.mkv", f"{_RAW_11}/{_RAW_11}.srt"), True, id="folder"),
        pytest.param(_RAW_11, (f"{_RAW_11}/drift.mkv",), True, id="folder-whose-video-says-nothing"),
        pytest.param(f"{_RAW_11}.mkv", (f"{_RAW_11}.mkv", f"{_RAW_11}.srt"), True, id="loose-video"),
        pytest.param(f"{_RAW_11}.mkv", (f"{_SEASON}/{_RAW_11}.mkv",), True, id="loose-video-in-its-season"),
        pytest.param(_RAW_11, (f"{_RAW_11}/CD1/{_RAW_11}.mkv",), True, id="folder-in-a-folder"),
        pytest.param(_PACK, (f"{_PACK}/Drift.S01E11.mkv", f"{_PACK}/Drift.S01E12.mkv"), True, id="pack-wholly-left"),
        pytest.param(
            _PACK, (f"{_PACK}/Drift.S01E01.mkv", f"{_PACK}/Drift.S01E11.mkv"), True, id="pack-left-its-pilot-name-taken"
        ),
        pytest.param(
            _PACK, (f"{_SEASON}/S01E02 - Two.mkv", f"{_PACK}/Drift.S01E11.mkv"), False, id="pack-partly-placed"
        ),
        pytest.param(_RAW_11, (f"{_SEASON}/S01E11 - Late.mkv", f"{_RAW_11}/{_RAW_11}.srt"), False, id="subtitles-only"),
        pytest.param(_TAKEN, (f"{_TAKEN}/{_TAKEN}.mkv",), True, id="episode-another-release-holds"),
    ],
)
def test_a_release_s_journey_its_provenance_and_its_obligation_follow_its_files(
    config: Config,
    disk: Path,
    store: AppStore,
    run: Callable[..., TunnelRunOutcome],
    tmp_path: Path,
    release: str,
    files: tuple[str, ...],
    stays: bool,
    unknown: dict[str, object],
) -> None:
    """Another journey files the show: what stayed in the staging stays recorded there, what left is recorded filed."""
    show = _staged(config, *files)
    carried = tuple(sorted({key for file in files for key in covered_episodes(Path(file).name, marked_only=True)}))
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show, **unknown))
    store.tunnels.save(_journey("b", release, show, chosen_at=200, carried=carried))
    acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        for name, brought in (("a", "Drift.S01E01.1080p.WEB-GRP"), ("b", release)):
            info_hash, arrived = name * 40, str(tmp_path / "in" / brought)
            acquire.provenance.upsert_grab(
                info_hash, followed_id=None, media_ref=MediaRef(tvdb_id=403245), kind="episode", grabbed_at=7
            )
            acquire.provenance.set_ingest(info_hash, ingest_path=arrived, ingested_at=8)
            acquire.provenance.move_path(arrived, str(show))
            acquire.seed.add(
                SeedObligation(
                    info_hash=info_hash, source_tracker="c411", min_seed_time_s=60, min_ratio=0.0, added_at=7
                )
            )
        authority = DeleteAuthority(
            store=acquire, torrent_client=None, economy={}, scope=SCOPE, event_bus=EventBus(), entry_tracker=None
        )

        outcomes = [run(name, SimpleNamespace(store=acquire, delete_authority=authority)) for name in "ab"]

        filed = _read(store, "a").filed_path
        row, owed = acquire.provenance.by_hash("b" * 40), acquire.seed.find_active_by_hash("b" * 40)
        assert row is not None and owed is not None
        assert (row.dispatch_path, owed.dispatched_path) == ((None, None) if stays else (filed, filed))
        # A filing nothing dates records no release filed: a sibling whose files it took finds no word of them.
        ends = [TunnelRunOutcome.DONE, TunnelRunOutcome.BLOCKED if stays else TunnelRunOutcome.DONE]
        assert outcomes[:1] == ends[:1] if unknown and not stays else outcomes == ends
        assert not stays or (show / files[0]).exists()
        pilot = store.tunnels.filed(FilingUnit(_KEY, 1, 1))
        assert unknown or (pilot is not None and pilot.tunnel_id == "a")
    finally:
        acquire.close()


def test_the_filing_closes_the_records_of_the_releases_it_takes_alone(tmp_path: Path) -> None:
    """The torrent of a release left in the staging keeps its open row, and its obligation takes no library path."""
    acquire = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    show, dest = tmp_path / "Drift (2020)", tmp_path / "library" / "Drift (2020)"
    try:
        for info_hash, name in (("aa", "Drift.S01E01.WEB"), ("bb", _RAW_11)):
            ref = MediaRef(tvdb_id=403245)
            acquire.provenance.upsert_grab(info_hash, followed_id=None, media_ref=ref, kind="episode", grabbed_at=7)
            acquire.provenance.set_ingest(info_hash, ingest_path=str(tmp_path / "in" / name), ingested_at=8)
            acquire.provenance.move_path(str(tmp_path / "in" / name), str(show))
        authority = DeleteAuthority(
            store=acquire, torrent_client=None, economy={}, scope=SCOPE, event_bus=EventBus(), entry_tracker=None
        )

        authority.record_dispatch(staging_source=show, dispatched_dest=dest, left=frozenset({release_key(_RAW_11)}))

        assert acquire.provenance.hashes_under(str(show)) == ["bb"]
        filed = acquire.provenance.by_hash("aa")
        assert filed is not None and filed.dispatch_path == str(dest)
    finally:
        acquire.close()


@pytest.mark.parametrize("file", [f"Derive/{_RAW_11}/01.mkv", f"Derive/{_RAW_11}.mkv"], ids=["folder", "single-file"])
def test_a_release_below_a_folder_named_by_a_title_is_left_under_its_own_name(config: Config, file: str) -> None:
    """A filing no journey makes knows a torrent by its release's name, which lies one level deeper after a join."""
    assert release_key(_RAW_11) in releases_left(_staged(config, file), {})
