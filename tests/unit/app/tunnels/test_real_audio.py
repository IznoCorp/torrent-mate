"""A release named « FRENCH » is judged on the tracks its files hold, before it is filed.

The files are real ones, read by the application's own readers: their tracks are what the verdict is made of.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.domain import SeedObligation, WantedItem, WantedKind
from personalscraper.acquire.publication_sheet import _french_subtitled
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.errors import AppConflict, RefusalCode
from personalscraper.app.library.copies import _sidecar
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels import real_audio
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import AudioVerdict, BlockReason, FilingUnit, Tunnel, TunnelState
from personalscraper.app.tunnels.real_audio import (
    AudioAnswer,
    SearchAsked,
    answer_details,
    awaits_audio,
    may_look_again,
    read_videos,
    search_asked,
    unplace,
)
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.reports.reasons import StepReasonCode
from tests._destruction_journal import RecordingJournal
from tests._follows import follow_of
from tests._tiny_matroska import Track, write_matroska
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged, run, store

__all__ = ["config", "disk", "run", "store"]

type Run = Callable[..., TunnelRunOutcome]

#: The account that answers.
_WHO = "account-a"
_SHOW = MediaRef(tvdb_id=403245)
_ENGLISH = [Track("eng")]
_BOTH = [Track("eng"), Track("fre")]
_VF, _SUBTITLED, _ORIGINAL = (frozenset({one}) for one in ("VF", "VOSTFR", "VO"))
_LATER = "Drift.S01E01.FRENCH.1080p.WEB-NEW"
_ONE, _TWO = "Saison 01/S01E01 - Pilot.mkv", "Saison 01/S01E02 - Two.mkv"


# --------------------------------------------------------------------------- the verdict, read from real files


@pytest.mark.parametrize(
    ("audio", "subtitles", "accepted", "verdict"),
    [
        pytest.param(_BOTH, [], _VF, AudioVerdict.PRESENT, id="french-among-others"),
        pytest.param([Track("fr-CA")], [], _VF, AudioVerdict.PRESENT, id="french-of-a-region"),
        pytest.param([Track("French")], [], _VF, AudioVerdict.PRESENT, id="french-in-full"),
        pytest.param([Track("unknown")], [], _VF, AudioVerdict.UNKNOWN, id="a-word-for-nothing"),
        pytest.param([Track("klingon")], [], _VF, AudioVerdict.ABSENT, id="an-unknown-word-is-never-french"),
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


@pytest.mark.parametrize(
    ("beside", "subtitled"),
    [
        ("film.vostfr.srt", True),
        ("film.vf.srt", True),
        ("film.VFF.srt", True),
        ("film.français.srt", True),  # french-ok: a file's own word
        ("film.fr-FR.ass", True),
        ("film.truefrench.srt", True),
        # The forced lines alone subtitle no dialogue, and an English file is no French one.
        ("film.fr.forced.srt", False),
        ("film.en.srt", False),
    ],
)
def test_the_name_of_a_subtitle_file_says_french_to_every_reader(tmp_path: Path, beside: str, subtitled: bool) -> None:
    """The journey, the duplicates and the publication read one list. Before, the journey did not know « vostfr »."""
    write_matroska(tmp_path / "film.mkv", _ENGLISH)
    (tmp_path / beside).write_text("1")
    tail = Path(beside).stem.removeprefix("film")

    [read] = read_videos(tmp_path, [Path("film.mkv")], _SUBTITLED)

    assert (read.verdict is AudioVerdict.PRESENT) is subtitled
    assert (_sidecar(tail, attached=True) == ("fr", False)) is subtitled
    assert bool(_french_subtitled("film", ["film.mkv"], [("film.mkv", 9), (beside, 1)])) is subtitled


def test_a_vostfr_subtitle_is_never_french_sound(tmp_path: Path) -> None:
    """« VOSTFR » says French subtitles: a request for French sound is still refused beside one."""
    write_matroska(tmp_path / "film.mkv", _ENGLISH)
    (tmp_path / "film.vostfr.srt").write_text("1")

    [read] = read_videos(tmp_path, [Path("film.mkv")], _VF)

    assert read.verdict is AudioVerdict.ABSENT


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
    acquire: ConcreteAcquireStore,
    info_hash: str,
    kind: WantedKind = "episode",
    episode: int | None = 2,
    of_season: int = 1,
) -> int:
    """A request whose release was grabbed, with what it owes its tracker.

    Args:
        acquire: The store.
        info_hash: The release.
        kind: The request's kind.
        episode: Its episode, if any.
        of_season: Its season, for a show.

    Returns:
        The request's id.
    """
    season = None if kind == "movie" else of_season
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
    tunnel.block_details = {**tunnel.block_details, **answer_details(answer, _WHO)}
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


@pytest.mark.parametrize("answer", [AudioAnswer.KEEP, AudioAnswer.REPLACE])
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


@pytest.mark.parametrize("cut_short", [False, True], ids=["whole", "cut-before-the-folder-went"])
@pytest.mark.parametrize("answer", [AudioAnswer.KEEP, AudioAnswer.REPLACE])
@pytest.mark.parametrize("order", ["ab", "ba"])
def test_a_wrong_season_holds_no_other_season_back(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
    order: str,
    answer: AudioAnswer,
    cut_short: bool,
) -> None:
    """Set apart whole, it leaves no empty season folder, for which the verification refused the sound one beside it."""
    second = "Saison 02/S02E01 - Three.mkv"
    show = _staged(config, second)
    write_matroska(show / _ONE, _BOTH)
    write_matroska(show / second, _ENGLISH)
    for name, season in (("a", 1), ("b", 2)):
        wanted = _grabbed(acquire, name * 40, episode=1, of_season=season)
        release = f"Drift.S0{season}E01.FRENCH.1080p.WEB-GRP"
        store.tunnels.save(_journey(name, release, show, wanted_id=wanted, carried=((season, 1),)))
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    if cut_short:
        # Its files went apart in an earlier pass, which stopped before the folder they left.
        with monkeypatch.context() as patched:
            patched.setattr(real_audio, "_drop_emptied", lambda *_: None)
            unplace(_read(store, "b"), show, [Path(second)])
        assert (show / "Saison 02").is_dir()

    outcomes = {name: run(name, lobe) for name in order}

    assert outcomes == {"a": TunnelRunOutcome.DONE, "b": TunnelRunOutcome.BLOCKED}
    filed = Path(_read(store, "a").filed_path or "")
    assert [one.name for one in filed.rglob("*.mkv")] == ["S01E01 - Pilot.mkv"]
    assert not (filed / "Saison 02").exists()
    assert _asked(_read(store, "b"))["episodes"] == ["S02E01"]
    assert len(list(show.rglob("S02E01*.mkv"))) == 1

    _answer(store, "b", answer)
    assert run("b", lobe) is TunnelRunOutcome.DONE
    assert (filed / second).exists() is (answer is AudioAnswer.KEEP) and (filed / _ONE).exists()


def test_a_season_folder_that_still_holds_a_file_stays(tmp_path: Path) -> None:
    """Only what the episodes set apart left empty goes: a file of somebody else keeps its folder."""
    for name in ("Saison 02/S02E01 - Three.mkv", "Saison 02/notes.txt", "Saison 03/S03E01 - Four.mkv"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("1")

    unplace(
        _journey("b", "Drift.S02-S03.FRENCH", tmp_path),
        tmp_path,
        [Path("Saison 02/S02E01 - Three.mkv"), Path("Saison 03/S03E01 - Four.mkv")],
    )

    assert (tmp_path / "Saison 02/notes.txt").exists() and not (tmp_path / "Saison 03").exists()
    assert len(list((tmp_path / "Drift.S02-S03.FRENCH").rglob("*.mkv"))) == 2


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


# --------------------------------------------------------------------------- the search it asks


class _Searches:
    """What asks a search, recorded: the account, the follow, and how the request stood when it was asked."""

    def __init__(self, acquire: ConcreteAcquireStore, folder: Path, refusal: Exception | None = None) -> None:
        """Record nothing yet.

        Args:
            acquire: The acquisition store.
            folder: The staged folder the files leave.
            refusal: What the ask raises, if it does.
        """
        self._acquire, self._folder, self._refusal = acquire, folder, refusal
        self.asked: list[tuple[str, int]] = []
        self.seen: list[tuple[int, list[str]]] = []

    def __call__(self, account_id: str, followed_id: int) -> str:
        """Record an ask.

        Args:
            account_id: Whose it is.
            followed_id: The follow.

        Returns:
            The run's uid.

        Raises:
            Exception: The refusal given, if any.
        """
        self.asked.append((account_id, followed_id))
        waiting = [one for one in self._acquire.wanted.list_pending() if one.followed_id == followed_id]
        self.seen.append((len(waiting), sorted(one.name[:6] for one in self._folder.rglob("*.mkv"))))
        if self._refusal is not None:
            raise self._refusal
        return "run-1"


def _search_kept(store: AppStore, name: str) -> SearchAsked | None:
    """What a journey keeps of the search its answer asked.

    Args:
        store: The store.
        name: The journey.

    Returns:
        It.
    """
    return search_asked(_read(store, name).blocks[-1].details)


def test_another_release_asked_for_is_searched_at_once(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path
) -> None:
    """The files gone and the request waiting again, its search is asked in the name of who answered, and kept.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: Another release asked for starts the search « Search now » starts, once its files are set aside.
    """
    lobe, searches = SimpleNamespace(store=acquire, delete_authority=None), _Searches(acquire, lone)
    run("a", lobe, searches)
    assert searches.asked == []  # nothing is searched before a person answers
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe, searches) is TunnelRunOutcome.DONE

    wanted = acquire.wanted.get(_read(store, "a").wanted_id or 0)
    assert wanted is not None and searches.asked == [(_WHO, wanted.followed_id)]
    assert searches.seen == [(1, [])]
    assert _search_kept(store, "a") == SearchAsked("run-1", None)


def test_a_file_kept_searches_nothing(store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path) -> None:
    """« Keep » asks no search."""
    lobe, searches = SimpleNamespace(store=acquire, delete_authority=None), _Searches(acquire, lone)
    run("a", lobe, searches)
    _answer(store, "a", AudioAnswer.KEEP)
    run("a", lobe, searches)

    assert (searches.asked, _search_kept(store, "a")) == ([], None)


@pytest.mark.parametrize(
    ("refusal", "said"),
    [
        (AppConflict("paused", code=RefusalCode.FOLLOW_PAUSED), "follow.paused"),
        (sqlite3.OperationalError("database is locked"), "internal"),
    ],
)
def test_a_search_that_does_not_start_is_said_and_undoes_nothing(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path, refusal: Exception, said: str
) -> None:
    """Refused or failed, its cause is kept for the screen; the files are set aside and the request waits."""
    lobe, searches = SimpleNamespace(store=acquire, delete_authority=None), _Searches(acquire, lone, refusal)
    run("a", lobe, searches)
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe, searches) is TunnelRunOutcome.DONE

    wanted = acquire.wanted.get(_read(store, "a").wanted_id or 0)
    assert wanted is not None and wanted.status == "pending" and not lone.exists()
    assert _search_kept(store, "a") == SearchAsked(None, said)


def test_the_episodes_of_a_season_asked_again_are_searched_once(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run
) -> None:
    """Read at the verification and again at the filing, the release asks one search, the others still to file."""
    show = _pack(config, store, acquire)
    lobe, searches = SimpleNamespace(store=acquire, delete_authority=None), _Searches(acquire, show)
    run("p", lobe, searches)
    _answer(store, "p", AudioAnswer.REPLACE)

    assert run("p", lobe, searches) is TunnelRunOutcome.DONE

    assert len(searches.asked) == 1
    assert searches.seen == [(1, ["S01E01", "S01E03"])]
    assert _search_kept(store, "p") == SearchAsked("run-1", None)


def test_a_season_cut_short_before_its_search_asks_it_when_taken_up_again(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wrong episode is gone already: what is left of the answer is its search, and it is not lost."""
    show = _pack(config, store, acquire)
    lobe, searches = SimpleNamespace(store=acquire, delete_authority=None), _Searches(acquire, show)
    run("p", lobe, searches)
    _answer(store, "p", AudioAnswer.REPLACE)
    with monkeypatch.context() as cut:
        cut.setattr("personalscraper.app.tunnels.audio_check.AudioCheck._forget", _refuse_after(0))
        run("p", lobe, searches)
    assert not (show / _TWO).exists() and searches.asked == []
    resumed = _read(store, "p")
    resumed.resume(3000)
    store.tunnels.save(resumed)

    assert run("p", lobe, searches) is TunnelRunOutcome.DONE

    assert len(searches.asked) == 1


# --------------------------------------------------------------------------- whose file it is


def _identified(folder: Path, *videos: str) -> tuple[str, ...]:
    """What the disk knows some videos by, as their journey's sort kept it.

    Args:
        folder: The medium's folder.
        *videos: The videos, by path below it.

    Returns:
        Their identities.
    """
    return tuple(one for video in videos for one in videos_brought(folder / video))


@pytest.fixture
def overtaken(config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore) -> Path:
    """An English episode placed, and the release chosen after it for the same episode, its file not placed yet.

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
    write_matroska(show / _LATER / f"{_LATER}.mkv", _BOTH)
    for name, release, chosen_at in (("a", "Drift.S01E01.FRENCH.1080p.WEB-OLD", 100), ("b", _LATER, 200)):
        wanted = _grabbed(acquire, name * 40, episode=1)
        store.tunnels.save(_journey(name, release, show, chosen_at=chosen_at, wanted_id=wanted, carried=((1, 1),)))
    return show


@pytest.mark.parametrize("proven", [True, False], ids=["by-its-file", "by-its-name"])
def test_the_file_of_an_episode_is_not_a_later_release_s(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, run: Run, overtaken: Path, proven: bool
) -> None:
    """The older release answers for the English file it brought, and that file alone is set aside."""
    if proven:
        tunnel = _read(store, "a")
        tunnel.brought_files = _identified(overtaken, _ONE)
        store.tunnels.save(tunnel)
    lobe = SimpleNamespace(store=acquire, delete_authority=None)

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED
    assert _asked(_read(store, "a"))["episodes"] == ["S01E01"]
    _answer(store, "a", AudioAnswer.REPLACE)
    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert not (overtaken / _ONE).exists() and (overtaken / _LATER / f"{_LATER}.mkv").exists()
    [aside] = (config.paths.staging_dir / "_quarantine").rglob("*.mkv")
    assert aside.name == Path(_ONE).name


def test_a_later_release_is_not_accused_of_an_older_file(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, overtaken: Path
) -> None:
    """Its own file holds French: whatever stops it, it is not asked about the audio of another's."""
    run("b", SimpleNamespace(store=acquire, delete_authority=None))

    said = _read(store, "b")
    assert not awaits_audio(said)
    assert said.tracks_read is not None and said.tracks_read.audio is AudioVerdict.PRESENT
    assert (overtaken / _ONE).exists()


def _two_for_one(config: Config, store: AppStore, acquire: ConcreteAcquireStore) -> Path:
    """One English episode placed, that two releases cover and nothing says whose it is.

    Args:
        config: The config.
        store: The store.
        acquire: The acquisition store.

    Returns:
        The show's folder.
    """
    show = _staged(config)
    write_matroska(show / _ONE, _ENGLISH)
    for name, chosen_at in (("a", 100), ("b", 200)):
        wanted = _grabbed(acquire, name * 40, episode=1)
        release = f"Drift.S01E01.FRENCH.1080p.WEB-{name.upper()}"
        store.tunnels.save(_journey(name, release, show, chosen_at=chosen_at, wanted_id=wanted, carried=((1, 1),)))
    return show


@pytest.mark.parametrize("name", ["a", "b"])
def test_a_file_nobody_can_attribute_is_neither_moved_nor_filed(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run, name: str
) -> None:
    """It stops with the question, which says why no other release can be looked for; kept, it is filed."""
    show = _two_for_one(config, store, acquire)
    lobe = SimpleNamespace(store=acquire, delete_authority=None)

    assert run(name, lobe) is TunnelRunOutcome.BLOCKED

    stopped = _read(store, name)
    assert _asked(stopped)["request"] == "shared" and not may_look_again(stopped)
    assert (show / _ONE).exists() and not (config.paths.staging_dir / "_quarantine").exists()
    _answer(store, name, AudioAnswer.KEEP)
    assert run(name, lobe) is TunnelRunOutcome.DONE


def test_a_medium_added_by_hand_does_not_file_a_file_that_may_be_a_grabbed_one(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run
) -> None:
    """In doubt between the two, a person says it."""
    show = _two_for_one(config, store, acquire)
    by_hand = _read(store, "a")
    by_hand.wanted_id = None
    store.tunnels.save(by_hand)

    assert run("a", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.BLOCKED

    assert _asked(_read(store, "a"))["request"] == "shared" and (show / _ONE).exists()


def test_one_of_two_films_in_one_folder_is_set_aside_alone(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run
) -> None:
    """Two releases of one film can share its folder, the second a lone file: each answers for its own."""
    film = config.paths.staging_dir / "001-MOVIES" / "Film (2020)"
    film.mkdir(parents=True)
    (film / "movie.nfo").write_text("<movie><title>Film</title><year>2020</year></movie>")
    for name, video, audio in (
        ("a", "Film.2020.FRENCH.WEB-A.mkv", _ENGLISH),
        ("b", "Film.2020.FRENCH.WEB-B.mkv", _BOTH),
    ):
        write_matroska(film / video, audio)
        wanted = _grabbed(acquire, name * 40, "movie", None)
        store.tunnels.save(
            _journey(name, Path(video).stem, film, wanted_id=wanted, brought_files=_identified(film, video))
        )
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    assert run("a", lobe) is TunnelRunOutcome.BLOCKED
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert [one.name for one in film.glob("*.mkv")] == ["Film.2020.FRENCH.WEB-B.mkv"]
    [aside] = (config.paths.staging_dir / "_quarantine").rglob("*.mkv")
    assert aside.name == "Film.2020.FRENCH.WEB-A.mkv"
    assert not awaits_audio(_read(store, "b"))


def test_the_filing_records_an_episode_with_the_release_whose_file_it_is(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run
) -> None:
    """The filing reads the same owners: a later release that covers the episode did not bring the file."""
    show = _two_for_one(config, store, acquire)
    older = _read(store, "a")
    older.brought_files = _identified(show, _ONE)
    store.tunnels.save(older)

    assert run("b") is TunnelRunOutcome.DONE

    filed = store.tunnels.filed(FilingUnit("tvdb:403245", 1, 1))
    assert filed is not None and filed.tunnel_id == "a"


# --------------------------------------------------------------------------- an act cut short, or that cannot be done


def test_an_act_done_again_leaves_the_release_grabbed_since(
    store: AppStore, acquire: ConcreteAcquireStore, run: Run, lone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut short after the request went back, the search grabbed another release: it is not undone."""
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("a", lobe)
    _answer(store, "a", AudioAnswer.REPLACE)
    with monkeypatch.context() as cut:
        cut.setattr("personalscraper.app.tunnels.audio_check.os.rename", _refuse_after(0))
        assert run("a", lobe) is TunnelRunOutcome.BLOCKED
    wanted = _read(store, "a").wanted_id or 0
    acquire.wanted.set_carried_grabbed_hash(wanted, "c" * 40)
    acquire.wanted.set_status(wanted, "grabbed")
    resumed = _read(store, "a")
    resumed.resume(3000)
    store.tunnels.save(resumed)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    row = acquire.wanted.get(wanted)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", "c" * 40)
    assert acquire.wanted.list_tried_hashes(wanted) == ("a" * 40,) and not lone.exists()


def _refuse_after(moves: int) -> Callable[[Path, Path], None]:
    """A move that fails once some were made.

    Args:
        moves: How many succeed.

    Returns:
        What stands for ``os.rename``.
    """
    left = iter(range(moves))
    rename = os.rename

    def one(source: Path, target: Path) -> None:
        """Move, or fail.

        Args:
            source: The file.
            target: Its place.

        Raises:
            OSError: Every move allowed was made.
        """
        if next(left, None) is None:
            raise OSError("cut short")
        rename(source, target)

    return one


def test_each_move_to_the_quarantine_has_its_two_lines_and_the_act_is_taken_up_again(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Run,
    shared: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What moved before a failure is told in the journal, what did not is said failed, and the rest goes later."""
    journal = RecordingJournal()
    monkeypatch.setattr("tests.unit.app.tunnels.test_unplaced_journeys.RecordingJournal", lambda: journal)
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("b", lobe)
    _answer(store, "b", AudioAnswer.REPLACE)
    with monkeypatch.context() as cut:
        cut.setattr("personalscraper.app.tunnels.audio_check.os.rename", _refuse_after(1))
        assert run("b", lobe) is TunnelRunOutcome.BLOCKED

    said = [str(row["detail"]) for row in journal.rows]
    assert [one.partition("Discard")[0] for one in said] == ["intent: ", "", "intent: ", "failed: "]
    assert (shared / _TWO).exists()
    resumed = _read(store, "b")
    resumed.resume(3000)
    store.tunnels.save(resumed)

    assert run("b", lobe) is TunnelRunOutcome.DONE

    assert not list(shared.rglob("S01E02*")) and (shared / _ONE).exists()
    aside = {one.name for one in (config.paths.staging_dir / "_quarantine").rglob("*") if one.is_file()}
    assert aside == {"S01E02 - Two.mkv", "S01E02 - Two.nfo", "S01E02 - Two.en.srt"}


@pytest.mark.parametrize("why", ["given_up", "unnumbered"])
def test_a_season_whose_wrong_episode_cannot_be_asked_stays_open_and_says_why(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Run, why: str
) -> None:
    """Every check comes before a write: the season is not closed over an episode nothing would look for."""
    show = _pack(config, store, acquire)
    season = acquire.wanted.get(_read(store, "p").wanted_id or 0)
    assert season is not None and season.id is not None
    if why == "given_up":
        acquire.set_aside.mark(season.followed_id, 1, 2, at=1, account_id=None)
    else:
        (show / _TWO).rename(show / "Saison 01/Bonus.mkv")
        tunnel = _read(store, "p")
        tunnel.brought_files = _identified(show, _ONE, "Saison 01/Bonus.mkv", "Saison 01/S01E03 - Three.mkv")
        store.tunnels.save(tunnel)

    assert run("p", SimpleNamespace(store=acquire, delete_authority=None)) is TunnelRunOutcome.BLOCKED

    stopped = _read(store, "p")
    assert _asked(stopped)["request"] == why and not may_look_again(stopped)
    kept = acquire.wanted.get(season.id)
    assert kept is not None and (kept.status, kept.tried_hashes) == ("grabbed", ())


def test_a_season_is_asked_again_whole_or_not_at_all(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write that fails after the season was closed undoes the closing, and nothing moved."""
    show = _pack(config, store, acquire)
    lobe = SimpleNamespace(store=acquire, delete_authority=None)
    run("p", lobe)
    _answer(store, "p", AudioAnswer.REPLACE)

    def refuse(*_args: object) -> None:
        """Fail as a locked store does.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(type(acquire.wanted), "append_tried_hash", refuse)

    assert run("p", lobe) is TunnelRunOutcome.BLOCKED

    season = acquire.wanted.get(_read(store, "p").wanted_id or 0)
    assert season is not None and season.status == "grabbed"
    assert [one for one in acquire.wanted.list_pending() if one.kind == "episode"] == []
    assert (show / _TWO).exists()
