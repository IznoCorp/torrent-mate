"""A release named « FRENCH » is judged on the tracks its files hold, before it is filed.

The files are real ones, read by the application's own readers: their tracks are what the verdict is made of.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.domain import SeedObligation, WantedItem, WantedKind
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import AudioVerdict, BlockReason, Tunnel, TunnelState
from personalscraper.app.tunnels.real_audio import (
    AudioAnswer,
    answer_details,
    awaits_audio,
    may_look_again,
    read_videos,
)
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.reports.reasons import StepReasonCode
from tests._follows import follow_of
from tests._tiny_matroska import Track, write_matroska
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged, run, store

__all__ = ["config", "disk", "run", "store"]

type Run = Callable[..., TunnelRunOutcome]

_SHOW = MediaRef(tvdb_id=403245)
_ENGLISH = [Track("eng")]
_BOTH = [Track("eng"), Track("fre")]
_VF, _SUBTITLED, _ORIGINAL = (frozenset({one}) for one in ("VF", "VOSTFR", "VO"))
_ONE, _TWO = "Saison 01/S01E01 - Pilot.mkv", "Saison 01/S01E02 - Two.mkv"


# --------------------------------------------------------------------------- the verdict, read from real files


@pytest.mark.parametrize(
    ("audio", "subtitles", "accepted", "verdict"),
    [
        pytest.param(_BOTH, [], _VF, AudioVerdict.PRESENT, id="french-among-others"),
        pytest.param([Track("fr-CA")], [], _VF, AudioVerdict.PRESENT, id="french-of-a-region"),
        pytest.param([Track("und", "VFF")], [], _VF, AudioVerdict.PRESENT, id="untagged-titled-french"),
        pytest.param(_ENGLISH, [], _VF, AudioVerdict.ABSENT, id="english-alone"),
        pytest.param(_ENGLISH, [Track("fre")], _VF, AudioVerdict.ABSENT, id="subtitles-are-no-french-audio"),
        pytest.param([Track("und")], [], _VF, AudioVerdict.UNKNOWN, id="undetermined"),
        pytest.param([Track(None)], [], _VF, AudioVerdict.UNKNOWN, id="no-language-written"),
        pytest.param([Track("eng"), Track(None)], [], _VF, AudioVerdict.UNKNOWN, id="one-track-says-nothing"),
        pytest.param([Track("eng", "French")], [], _VF, AudioVerdict.UNKNOWN, id="its-title-contradicts-its-tag"),
        pytest.param([], [], _VF, AudioVerdict.UNKNOWN, id="no-audio-track"),
        pytest.param(_ENGLISH, [Track("fre")], _SUBTITLED, AudioVerdict.PRESENT, id="subtitled"),
        pytest.param(_ENGLISH, [], _SUBTITLED, AudioVerdict.UNKNOWN, id="subtitles-may-be-burned-in"),
        pytest.param(_ENGLISH, [], _ORIGINAL, AudioVerdict.PRESENT, id="any-audio-is-accepted"),
    ],
)
def test_a_file_is_judged_on_its_tracks(
    tmp_path: Path, audio: list[Track], subtitles: list[Track], accepted: frozenset[str], verdict: AudioVerdict
) -> None:
    """Certain where every track says its language; unknown, never wrong, in any doubt."""
    write_matroska(tmp_path / "film.mkv", audio, subtitles)

    [read] = read_videos(tmp_path, [Path("film.mkv")], accepted)

    assert read.verdict is verdict


def test_a_file_nothing_reads_is_unknown(tmp_path: Path) -> None:
    """A file cut short or of a format no reader knows holds nothing back."""
    (tmp_path / "film.mkv").write_bytes(b"\x00" * 2048)

    [read] = read_videos(tmp_path, [Path("film.mkv")], _VF)

    assert (read.verdict, read.languages) == (AudioVerdict.UNKNOWN, ())


def test_a_french_subtitle_beside_the_video_answers_a_subtitled_request(tmp_path: Path) -> None:
    """A subtitle file counts as one inside the video does."""
    write_matroska(tmp_path / "film.mkv", _ENGLISH)
    (tmp_path / "film.fr.srt").write_text("1")

    [read] = read_videos(tmp_path, [Path("film.mkv")], _SUBTITLED)

    assert read.verdict is AudioVerdict.PRESENT


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg to encode")
@pytest.mark.parametrize(
    ("name", "language", "verdict"),
    [
        ("film.mp4", "eng", AudioVerdict.ABSENT),
        ("film.mp4", "fre", AudioVerdict.PRESENT),
        ("film.mp4", None, AudioVerdict.UNKNOWN),
        ("film.mkv", "eng", AudioVerdict.ABSENT),
    ],
)
def test_a_file_an_encoder_wrote_is_judged_the_same(
    tmp_path: Path, name: str, language: str | None, verdict: AudioVerdict
) -> None:
    """The same verdicts over files of the containers met, one second long."""
    tag = [] if language is None else ["-metadata:s:a:0", f"language={language}"]
    sources = ["-f", "lavfi", "-i", "color=black:s=64x64:r=5", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono"]
    out = ["-t", "1", "-c:v", "mpeg4", "-c:a", "aac", *tag, str(tmp_path / name)]
    subprocess.run(["ffmpeg", "-loglevel", "error", *sources, *out], check=True, timeout=60)

    [read] = read_videos(tmp_path, [Path(name)], _VF)

    assert read.verdict is verdict


# --------------------------------------------------------------------------- the journeys


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An acquisition store.

    Args:
        tmp_path: The test's directory.

    Yields:
        It.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _grabbed(
    acquire: ConcreteAcquireStore, info_hash: str, kind: WantedKind = "episode", episode: int | None = 2
) -> int:
    """A request whose release was grabbed, with what it owes its tracker.

    Args:
        acquire: The store.
        info_hash: The release.
        kind: The request's kind.
        episode: Its episode, if any.

    Returns:
        The request's id.
    """
    season = None if kind == "movie" else 1
    wanted = acquire.wanted.add(
        WantedItem(
            media_ref=_SHOW,
            kind=kind,
            status="searching",
            enqueued_at=1,
            followed_id=follow_of(acquire, _SHOW, kind),
            season=season,
            episode=episode,
        )
    )
    acquire.wanted.set_carried_grabbed_hash(wanted, info_hash)
    acquire.wanted.set_status(wanted, "grabbed")
    acquire.seed.add(
        SeedObligation(info_hash=info_hash, source_tracker="c411", min_seed_time_s=60, min_ratio=0.0, added_at=7)
    )
    return wanted


def _answer(store: AppStore, name: str, answer: AudioAnswer) -> None:
    """Answer a journey as the service does.

    Args:
        store: The store.
        name: The journey.
        answer: The answer.
    """
    tunnel = _read(store, name)
    assert awaits_audio(tunnel)
    tunnel.block_details = {**tunnel.block_details, **answer_details(answer)}
    tunnel.resume(2000)
    store.tunnels.save(tunnel)


def _asked(tunnel: Tunnel) -> dict[str, object]:
    """The facts of the question a journey stops on.

    Args:
        tunnel: The journey.

    Returns:
        Them.
    """
    reason = step_reason_kept(tunnel.block_details)
    assert tunnel.block_reason is BlockReason.STEP_ERROR
    assert reason is not None and reason.code is StepReasonCode.VERIFY_AUDIO_MISSING
    return dict(reason.params)


@pytest.fixture
def lone(config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore) -> Path:
    """One episode grabbed as « FRENCH » that holds English alone, in its staged show.

    Args:
        config: The config.
        disk: The library's disk.
        store: The store.
        acquire: The acquisition store.

    Returns:
        The show's folder.
    """
    show = _staged(config)
    write_matroska(show / _ONE, _ENGLISH)
    wanted = _grabbed(acquire, "a" * 40, episode=1)
    store.tunnels.save(_journey("a", "Drift.S01E01.FRENCH.1080p.WEB-GRP", show, wanted_id=wanted))
    return show


def test_a_release_without_the_audio_asked_stops_and_asks(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """Nothing is filed, nothing is searched: the question says what was asked, and what the file holds.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: A release that certainly lacks the audio its request accepts stops with a question.
    """
    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.BLOCKED

    stopped = _read(store, "a")
    assert _asked(stopped) == {
        "name": lone.name,
        "release": "Drift.S01E01.FRENCH.1080p.WEB-GRP",
        "accepted": ["VF"],
        "found": ["en"],
        "episodes": ["S01E01"],
    }
    assert may_look_again(stopped)
    assert (lone / _ONE).exists() and stopped.filed_path is None
    [wanted] = [acquire.wanted.get(stopped.wanted_id or 0)]
    assert wanted is not None and (wanted.status, wanted.tried_hashes) == ("grabbed", ())


def test_a_file_kept_as_it_is_is_filed(store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path) -> None:
    """« Keep »: the file goes on to the library, and the journey still says what it holds."""
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("a", lobe)
    _answer(store, "a", AudioAnswer.KEEP)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    filed = _read(store, "a")
    assert filed.filed_path is not None and (Path(filed.filed_path) / _ONE).exists()
    assert filed.tracks_read is not None and filed.tracks_read.audio is AudioVerdict.ABSENT


def test_another_release_asked_for_sets_the_files_aside_and_keeps_what_is_owed(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """« Look for another »: the request waits on a search without this release, the files are in the quarantine.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: Another release asked for leaves the torrent and its obligation alone.
    """
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("a", lobe)
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    ended = _read(store, "a")
    assert (ended.state, ended.filed_path) == (TunnelState.DONE, None)
    assert not lone.exists()
    [entry] = (config.paths.staging_dir / "_quarantine").iterdir()
    assert (entry / _ONE).exists()
    wanted = acquire.wanted.get(ended.wanted_id or 0)
    assert wanted is not None and (wanted.status, wanted.grabbed_hash) == ("pending", None)
    assert wanted.tried_hashes == ("a" * 40,)
    # The torrent still owes its seeding: nothing of it was written or closed.
    assert acquire.seed.find_active_by_hash("a" * 40) is not None


def test_a_closed_request_offers_no_other_release(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """The choice is not offered where it could do nothing; asked all the same, nothing is set aside."""
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("a", lobe)
    _answer(store, "a", AudioAnswer.REPLACE)
    acquire.wanted.set_status(_read(store, "a").wanted_id or 0, "abandoned")

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED

    assert _asked(_read(store, "a"))["request"] == "closed"
    assert not may_look_again(_read(store, "a")) and (lone / _ONE).exists()


@pytest.mark.parametrize("audio", [[Track("und")], [Track(None)]], ids=["undetermined", "unwritten"])
def test_a_file_that_says_no_language_is_filed_and_said(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path, audio: list[Track]
) -> None:
    """Unknown is never wrong: it goes on, and the journey says it is not known.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: A file that names no language is filed, and said.
    """
    write_matroska(lone / _ONE, audio)

    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.DONE

    said = _read(store, "a").tracks_read
    assert said is not None and (said.audio, said.found, said.worth_saying) == (AudioVerdict.UNKNOWN, (), True)


def test_a_release_with_the_audio_asked_says_nothing(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """The usual case: filed as before."""
    write_matroska(lone / _ONE, _BOTH)

    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.DONE

    said = _read(store, "a").tracks_read
    assert said is not None and (said.audio, said.worth_saying) == (AudioVerdict.PRESENT, False)


def test_a_medium_added_by_hand_is_said_and_never_held_back(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """A person chose it: no question, and the card says what it holds.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: A medium added by hand is never held back for its audio.
    """
    by_hand = _read(store, "a")
    by_hand.wanted_id = None
    store.tunnels.save(by_hand)

    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.DONE

    said = _read(store, "a").tracks_read
    assert said is not None and said.audio is AudioVerdict.ABSENT


def test_the_profile_of_the_follow_says_what_is_accepted(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """A follow that takes French subtitles is not stopped: they may be burned in the image."""
    wanted = acquire.wanted.get(_read(store, "a").wanted_id or 0)
    assert wanted is not None
    assert acquire.follow.set_subtitles_accepted(wanted.followed_id, True)

    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.DONE


@pytest.mark.parametrize(
    ("size", "said"),
    [((1280, 720), ("1080p", "720p")), ((1920, 800), (None, None)), ((1440, 1080), (None, None))],
    ids=["lower", "cropped", "four-thirds"],
)
def test_a_resolution_lower_than_announced_is_said_and_holds_nothing_back(
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Run,
    lone: Path,
    size: tuple[int, int],
    said: tuple[str | None, str | None],
) -> None:
    """The name says 1080p: a smaller frame is said, a cropped one is no smaller."""
    write_matroska(lone / _ONE, _BOTH, size=size)

    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.DONE

    read = _read(store, "a").tracks_read
    assert read is not None and (read.announced_resolution, read.real_resolution) == said


# --------------------------------------------------------------------------- the episodes of one show


@pytest.fixture
def shared(config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore) -> Path:
    """Two episodes of one show, each its own release: the second holds English alone.

    Args:
        config: The config.
        disk: The library's disk.
        store: The store.
        acquire: The acquisition store.

    Returns:
        The show's folder.
    """
    show = _staged(config, _TWO)
    write_matroska(show / _ONE, _BOTH)
    write_matroska(show / _TWO, _ENGLISH)
    (show / "Saison 01/S01E02 - Two.en.srt").write_text("1")
    for name, episode in (("a", 1), ("b", 2)):
        wanted = _grabbed(acquire, name * 40, episode=episode)
        release = f"Drift.S01E0{episode}.FRENCH.1080p.WEB-GRP"
        store.tunnels.save(_journey(name, release, show, wanted_id=wanted, carried=((1, episode),)))
    return show


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_a_wrong_episode_holds_no_other_back(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, shared: Path, order: str
) -> None:
    """Whichever climbs first, the good episode is filed alone and the other asks its question, its files with it."""
    lobe = SimpleNamespace(store=acquire, delete_authority=None)

    outcomes = {name: run(name, lobe) for name in order}

    assert outcomes == {"a": TunnelRunOutcome.DONE, "b": TunnelRunOutcome.BLOCKED}
    filed = _read(store, "a").filed_path
    assert filed is not None
    assert [one.name for one in Path(filed).rglob("*.mkv")] == ["S01E01 - Pilot.mkv"]
    assert _asked(_read(store, "b"))["episodes"] == ["S01E02"]
    assert sorted(one.suffix for one in shared.rglob("S01E02*")) == [".mkv", ".nfo", ".srt"]


@pytest.mark.parametrize("answer", list(AudioAnswer))
def test_the_episode_left_is_answered_after_the_others_were_filed(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, run: Run, shared: Path, answer: AudioAnswer
) -> None:
    """Kept, it joins the others in the library; replaced, it is set aside and asked again."""
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    for name in "ab":
        run(name, lobe)
    _answer(store, "b", answer)

    assert run("b", lobe) is TunnelRunOutcome.DONE

    filed = Path(_read(store, "a").filed_path or "")
    kept = answer is AudioAnswer.KEEP
    assert (filed / _TWO).exists() is kept and (filed / _ONE).exists()
    assert (filed / "Saison 01/S01E02 - Two.en.srt").exists() is kept
    assert not list(shared.rglob("*.mkv"))
    aside = list((config.paths.staging_dir / "_quarantine").rglob("*.mkv"))
    assert bool(aside) is not kept


def test_one_episode_set_aside_leaves_the_others_of_its_folder(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, run: Run, shared: Path
) -> None:
    """Answered before the other is filed, its own files alone leave the show."""
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    acquire.provenance.upsert_grab("b" * 40, followed_id=None, media_ref=_SHOW, kind="episode", grabbed_at=7)
    acquire.provenance.set_ingest("b" * 40, ingest_path=str(shared), ingested_at=8)
    run("b", lobe)
    _answer(store, "b", AudioAnswer.REPLACE)

    assert run("b", lobe) is TunnelRunOutcome.DONE

    assert (shared / _ONE).exists() and not list(shared.rglob("S01E02*"))
    [entry] = (config.paths.staging_dir / "_quarantine").iterdir()
    assert (entry / _TWO).exists() and (entry / "Saison 01/S01E02 - Two.en.srt").exists()
    row = acquire.provenance.by_hash("b" * 40)
    assert row is not None and row.current_path is None
    assert run("a", lobe) is TunnelRunOutcome.DONE


def _pack(config: Config, store: AppStore, acquire: ConcreteAcquireStore) -> Path:
    """A season grabbed whole, of three episodes, the second in English alone.

    Args:
        config: The config.
        store: The store.
        acquire: The acquisition store.

    Returns:
        The show's folder.
    """
    show = _staged(config, _TWO, "Saison 01/S01E03 - Three.mkv")
    for file, audio in ((_ONE, _BOTH), (_TWO, _ENGLISH), ("Saison 01/S01E03 - Three.mkv", _BOTH)):
        write_matroska(show / file, audio)
    wanted = _grabbed(acquire, "p" * 40, "season", None)
    carried = ((1, 1), (1, 2), (1, 3))
    store.tunnels.save(_journey("p", "Drift.S01.FRENCH.1080p.WEB-GRP", show, wanted_id=wanted, carried=carried))
    return show


def test_a_season_waits_whole_and_names_its_wrong_episode(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run
) -> None:
    """One release is one question: it says which episode, and the season waits for the answer."""
    _pack(config, store, acquire)

    assert run("p", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.BLOCKED

    assert _asked(_read(store, "p"))["episodes"] == ["S01E02"]


def test_only_the_wrong_episode_of_a_season_is_asked_again(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run
) -> None:
    """The others are filed; the one set aside is asked by itself, without this release.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: Of a season held in one release, only the wrong episodes are asked again.
    """
    _pack(config, store, acquire)
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("p", lobe)
    _answer(store, "p", AudioAnswer.REPLACE)

    assert run("p", lobe) is TunnelRunOutcome.DONE

    filed = Path(_read(store, "p").filed_path or "")
    assert sorted(one.name[:6] for one in filed.rglob("*.mkv")) == ["S01E01", "S01E03"]
    season = acquire.wanted.get(_read(store, "p").wanted_id or 0)
    assert season is not None and season.status == "fallback_episodes"
    asked = [one for one in acquire.wanted.list_pending() if one.kind == "episode"]
    assert [(one.season, one.episode) for one in asked] == [(1, 2)]
    assert acquire.wanted.list_tried_hashes(asked[0].id or 0) == ("p" * 40,)
