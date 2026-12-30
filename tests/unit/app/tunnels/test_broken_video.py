"""A video that is empty, unreadable or cut short is held before its filing, and nobody is told it arrived.

The videos are real ones, written by ffmpeg and read by the application's own ffprobe.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import BlockReason, Tunnel, TunnelState
from personalscraper.app.tunnels.real_audio import AudioAnswer, may_keep, may_leave, may_look_again, read_videos
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.i18n import t
from personalscraper.reports.reason_words import reason_in_words
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_real_audio import _ONE, _TWO, Run, _answer, _grabbed
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged, run, store

__all__ = ["config", "disk", "run", "store"]

pytestmark = [
    pytest.mark.real_lengths,
    pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"),
]

_HASH = "a" * 40
_RELEASE = "Drift.S01E01.FRENCH.1080p.WEB-GRP"


@pytest.fixture(scope="module")
def whole(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """A real video of two minutes, in French.

    Args:
        tmp_path_factory: Where it is written.

    Returns:
        Its bytes.
    """
    return _filmed(tmp_path_factory.mktemp("video") / "whole.mkv", "fre")


@pytest.fixture(scope="module")
def english(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """The same, in English alone.

    Args:
        tmp_path_factory: Where it is written.

    Returns:
        Its bytes.
    """
    return _filmed(tmp_path_factory.mktemp("video") / "english.mkv", "eng")


def _filmed(video: Path, language: str) -> bytes:
    """Encode two minutes of video.

    Args:
        video: Where.
        language: What its audio track says it speaks.

    Returns:
        Its bytes.
    """
    picture, sound = ["-f", "lavfi", "-i", "testsrc=s=64x64:r=5"], ["-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono"]
    out = ["-t", "120", "-c:v", "mpeg4", "-c:a", "aac", "-metadata:s:a:0", f"language={language}", str(video)]
    subprocess.run(["ffmpeg", "-loglevel", "error", *picture, *sound, *out], check=True, timeout=60)
    return video.read_bytes()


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


@pytest.fixture
def lobe(acquire: ConcreteAcquireStore) -> SimpleNamespace:
    """The acquisition lobe a run is given.

    Args:
        acquire: The store.

    Returns:
        It.
    """
    return SimpleNamespace(store=acquire, delete_authority=None)


def _question(tunnel: Tunnel, code: StepReasonCode = StepReasonCode.VERIFY_VIDEO_BROKEN) -> dict[str, object]:
    """The facts of the question a journey stops on.

    Args:
        tunnel: The journey.
        code: Which question it must be.

    Returns:
        Them.
    """
    reason = step_reason_kept(tunnel.block_details)
    assert tunnel.block_reason is BlockReason.STEP_ERROR
    assert reason is not None and reason.code is code
    return dict(reason.params)


def _show(config: Config, video: bytes) -> Path:
    """Stage a show whose one episode is a video.

    Args:
        config: The config.
        video: Its bytes.

    Returns:
        The show's folder.
    """
    show = _staged(config)
    (show / _ONE).write_bytes(video)
    return show


@pytest.mark.parametrize("asked", [True, False], ids=["grabbed", "added-by-hand"])
@pytest.mark.parametrize("damage", ["empty", "unreadable", "cut"])
def test_a_broken_video_waits_for_a_person(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    damage: str,
    asked: bool,
) -> None:
    """New to the library, whoever added it: nothing is filed, nothing deleted, and its card says why.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: A video that is empty, unreadable or cut short is held before its filing.
    """
    video = {"empty": b"", "unreadable": b"\x07" * len(whole), "cut": whole[: len(whole) // 3]}[damage]
    show = _show(config, video)
    wanted = _grabbed(acquire, _HASH, episode=1) if asked else None
    store.tunnels.save(_journey("a", _RELEASE, show, wanted_id=wanted))

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED

    stopped = _read(store, "a")
    facts = _question(stopped)
    assert (facts["name"], facts["episodes"]) == (show.name, ["S01E01"])
    assert may_look_again(stopped) is asked
    assert (show / _ONE).read_bytes() == video and list(disk.rglob("*.mkv")) == []


def test_a_whole_video_is_filed(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """Read to its end, it asks nothing."""
    store.tunnels.save(_journey("a", _RELEASE, _show(config, whole)))

    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert [one.read_bytes() for one in disk.rglob("*.mkv")] == [whole]


def test_nothing_that_could_not_be_read_is_held(
    config: Config,
    disk: Path,
    store: AppStore,
    lobe: SimpleNamespace,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ffprobe, or a disk that does not answer: nothing says the video is broken, and it goes on."""
    monkeypatch.setattr("personalscraper.core.video_length._ask", lambda *_question: None)
    store.tunnels.save(_journey("a", _RELEASE, _show(config, b"some video")))

    assert run("a", lobe) is TunnelRunOutcome.DONE
    assert len(list(disk.rglob("*.mkv"))) == 1


def test_a_broken_video_kept_is_filed(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """« Keep » files it as it is, and asks no more."""
    cut = whole[: len(whole) // 3]
    store.tunnels.save(_journey("a", _RELEASE, _show(config, cut)))
    run("a", lobe)
    _answer(store, "a", AudioAnswer.KEEP)

    assert run("a", lobe) is TunnelRunOutcome.DONE
    assert [one.read_bytes() for one in disk.rglob("*.mkv")] == [cut]


def test_a_broken_video_put_right_is_filed_once_relaunched(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """A relaunch reads the file again."""
    show = _show(config, whole[: len(whole) // 3])
    store.tunnels.save(_journey("a", _RELEASE, show))
    run("a", lobe)
    (show / _ONE).write_bytes(whole)
    stopped = _read(store, "a")
    stopped.resume(2000)
    store.tunnels.save(stopped)

    assert run("a", lobe) is TunnelRunOutcome.DONE
    assert [one.read_bytes() for one in disk.rglob("*.mkv")] == [whole]


def test_another_release_asked_for_sets_the_broken_one_aside(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
) -> None:
    """Its request is searched again without it, its file is in the quarantine, and its torrent still owes its share."""
    show = _show(config, b"")
    store.tunnels.save(_journey("a", _RELEASE, show, wanted_id=_grabbed(acquire, _HASH, episode=1)))
    run("a", lobe)
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    ended = _read(store, "a")
    assert (ended.state, ended.filed_path) == (TunnelState.DONE, None)
    [entry] = (config.paths.staging_dir / "_quarantine").iterdir()
    assert (entry / _ONE).exists() and list(disk.rglob("*.mkv")) == []
    wanted = acquire.wanted.get(ended.wanted_id or 0)
    assert wanted is not None and (wanted.status, wanted.tried_hashes) == ("pending", (_HASH,))
    assert acquire.seed.find_active_by_hash(_HASH) is not None


def test_a_broken_episode_of_another_journey_is_not_filed_with_the_show(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """The journey that files the show leaves the other's broken episode to its own card."""
    show = _show(config, whole)
    mine = videos_brought(show)
    (show / _TWO).write_bytes(b"")
    (show / _TWO).with_suffix(".nfo").write_text(
        '<episodedetails><uniqueid type="tvdb" default="true">9002</uniqueid></episodedetails>'
    )
    theirs = tuple(one for one in videos_brought(show) if one not in mine)
    store.tunnels.save(_journey("a", _RELEASE, show, brought_files=mine))
    store.tunnels.save(_journey("b", "Drift.S01E02.FRENCH.1080p.WEB-GRP", show, brought_files=theirs))

    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert [one.name for one in disk.rglob("*.mkv")] == [Path(_ONE).name]
    assert run("b", lobe) is TunnelRunOutcome.BLOCKED
    assert _question(_read(store, "b"))["episodes"] == ["S01E02"]


_THREE = "Saison 01/S01E03 - Three.mkv"


def _pack(
    config: Config, store: AppStore, whole: bytes, wanted: int | None = None, third: bytes | None = None
) -> bytes:
    """Stage a season brought by one release, its second episode cut short.

    Args:
        config: The config.
        store: The store.
        whole: A whole video.
        wanted: The request it answers, if any.
        third: Its third episode; a whole video when ``None``.

    Returns:
        The cut episode's bytes.
    """
    cut = whole[: len(whole) // 3]
    show = _staged(config, _TWO, _THREE)
    for number, (file, video) in enumerate(((_ONE, whole), (_TWO, cut), (_THREE, third or whole)), 1):
        (show / file).write_bytes(video)
        (show / file).with_suffix(".nfo").write_text(
            f'<episodedetails><uniqueid type="tvdb" default="true">900{number}</uniqueid></episodedetails>'
        )
    carried = ((1, 1), (1, 2), (1, 3))
    store.tunnels.save(_journey("a", "Drift.S01.FRENCH.1080p.WEB-GRP", show, wanted_id=wanted, carried=carried))
    return cut


def _others_filed(config: Config, disk: Path, cut: bytes) -> None:
    """Hold that every episode but the cut one is filed, and that one is in the quarantine, whole as it came.

    Args:
        config: The config.
        disk: The library's disk.
        cut: The cut episode's bytes.
    """
    assert sorted(one.name[:6] for one in disk.rglob("*.mkv")) == ["S01E01", "S01E03"]
    [aside] = (config.paths.staging_dir / "_quarantine").rglob("*.mkv")
    assert (aside.name[:6], aside.read_bytes()) == ("S01E02", cut)


@pytest.mark.parametrize("why", ["closed", "given_up"])
def test_the_others_of_a_pack_are_filed_without_its_broken_episode(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    why: str,
) -> None:
    """Added by hand, or its episode no longer awaited: nothing can be searched, and the good ones do not wait for it.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: Of a pack, the whole episodes can be filed without the broken one, which nothing deletes.
    """
    wanted = _grabbed(acquire, _HASH, "season", None) if why == "given_up" else None
    if wanted is not None:
        season = acquire.wanted.get(wanted)
        assert season is not None
        acquire.set_aside.mark(season.followed_id, 1, 2, at=1, account_id=None)
    cut = _pack(config, store, whole, wanted)
    assert run("a", lobe) is TunnelRunOutcome.BLOCKED
    facts = _question(_read(store, "a"))
    assert (facts["episodes"], facts["others"], facts["request"]) == (["S01E02"], 2, why)
    assert list(disk.rglob("*.mkv")) == []

    _answer(store, "a", AudioAnswer.LEAVE)

    assert run("a", lobe) is TunnelRunOutcome.DONE
    _others_filed(config, disk, cut)
    assert _read(store, "a").filed_path is not None


def test_another_release_of_a_broken_episode_files_the_others_of_its_pack(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
) -> None:
    """The broken one alone is asked again, by itself and without this release."""
    cut = _pack(config, store, whole, _grabbed(acquire, _HASH, "season", None))
    run("a", lobe)
    stopped = _read(store, "a")
    assert _question(stopped)["others"] == 2 and may_look_again(stopped) and not may_leave(stopped)
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    _others_filed(config, disk, cut)
    [asked] = [one for one in acquire.wanted.list_pending() if one.kind == "episode"]
    assert (asked.season, asked.episode) == (1, 2)
    assert acquire.wanted.list_tried_hashes(asked.id or 0) == (_HASH,)


@pytest.mark.parametrize("answer", [AudioAnswer.LEAVE, AudioAnswer.REPLACE])
def test_a_broken_episode_leaves_the_one_held_in_its_place(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    answer: AudioAnswer,
) -> None:
    """The library holds that episode already: its copy stays, and the new ones of the pack come beside it."""
    show = _show(config, whole)
    (show / _ONE).rename(show / _TWO)
    (show / _ONE).with_suffix(".nfo").rename((show / _TWO).with_suffix(".nfo"))
    store.tunnels.save(_journey("before", "Drift.S01E02.FRENCH.1080p.WEB-GRP", show))
    assert run("before", lobe) is TunnelRunOutcome.DONE
    [held] = disk.rglob("*.mkv")
    shutil.rmtree(show, ignore_errors=True)
    asked = _grabbed(acquire, _HASH, "season", None) if answer is AudioAnswer.REPLACE else None
    _pack(config, store, whole, asked)
    assert run("a", lobe) is TunnelRunOutcome.BLOCKED
    _answer(store, "a", answer)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert held.read_bytes() == whole
    assert sorted(one.name[:6] for one in disk.rglob("*.mkv")) == ["S01E01", "S01E02", "S01E03"]


def _in_library(config: Config, store: AppStore, lobe: SimpleNamespace, run: Run, video: bytes, episode: str) -> None:
    """File one episode of the show, and leave the staging empty.

    Args:
        config: The config.
        store: The store.
        lobe: The acquisition lobe.
        run: What runs a journey.
        video: Its bytes.
        episode: Its path below the show.
    """
    show = _show(config, video)
    if episode != _ONE:
        (show / _ONE).rename(show / episode)
        (show / _ONE).with_suffix(".nfo").rename((show / episode).with_suffix(".nfo"))
    store.tunnels.save(_journey("before", f"Drift.{Path(episode).name[:6]}.FRENCH.1080p.WEB-GRP", show))
    assert run("before", lobe) is TunnelRunOutcome.DONE
    shutil.rmtree(show, ignore_errors=True)


@pytest.mark.parametrize("asked", [True, False], ids=["grabbed", "added-by-hand"])
def test_a_broken_video_is_never_kept_where_the_library_holds_its_episode(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    asked: bool,
) -> None:
    """It takes no copy's place: the question says so, and « keep » is no answer.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: A broken video is not offered to be kept where the library holds its work.
    """
    _in_library(config, store, lobe, run, whole, _ONE)
    wanted = _grabbed(acquire, _HASH, episode=1) if asked else None
    store.tunnels.save(_journey("a", _RELEASE, _show(config, whole[: len(whole) // 3]), wanted_id=wanted))

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED

    stopped = _read(store, "a")
    assert _question(stopped)["held"] == "library" and not may_keep(stopped)
    assert may_look_again(stopped) is asked


def test_the_good_episodes_of_a_pack_do_not_wait_on_a_broken_one_the_library_holds(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """Kept, it would hold them all back: the others are filed without it, and the held copy stays."""
    _in_library(config, store, lobe, run, whole, _TWO)
    _pack(config, store, whole)
    run("a", lobe)
    stopped = _read(store, "a")
    assert _question(stopped)["held"] == "library" and may_leave(stopped) and not may_keep(stopped)
    _answer(store, "a", AudioAnswer.LEAVE)

    assert run("a", lobe) is TunnelRunOutcome.DONE
    assert sorted((one.name[:6], one.read_bytes() == whole) for one in disk.rglob("*.mkv")) == [
        ("S01E01", True),
        ("S01E02", True),
        ("S01E03", True),
    ]


def test_a_copy_that_came_after_the_answer_has_the_question_asked_again(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """Kept while the library held nothing, then something: the journey asks again, and never ends with no way out."""
    show = _show(config, whole[: len(whole) // 3])
    store.tunnels.save(_journey("a", _RELEASE, show))
    run("a", lobe)
    assert may_keep(_read(store, "a"))
    _answer(store, "a", AudioAnswer.KEEP)
    held = disk / "series" / show.name
    shutil.copytree(show, held)
    (held / _ONE).write_bytes(whole)

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED

    assert _question(_read(store, "a"))["held"] == "library" and not may_keep(_read(store, "a"))
    assert (held / _ONE).read_bytes() == whole


@pytest.mark.parametrize("second", [AudioAnswer.REPLACE, AudioAnswer.KEEP])
def test_a_pack_broken_and_without_the_audio_asked_is_asked_both_before_anything_moves(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    english: bytes,
    second: AudioAnswer,
) -> None:
    """« Look for another » for the broken one closes the season's request: the audio is asked about before it does.

    Design: docs/reference/pipeline-internals.md#the-tracks-a-release-really-holds
    Contract: Every question of a release is answered before one act does what they all ask.
    """
    season = _grabbed(acquire, _HASH, "season", None)
    _pack(config, store, whole, season, third=english)
    searches: list[int] = []

    def search(_who: str, follow: int) -> str:
        """Record a search asked."""
        searches.append(follow)
        return "run-1"

    assert run("a", lobe, search) is TunnelRunOutcome.BLOCKED
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe, search) is TunnelRunOutcome.BLOCKED

    stopped = _read(store, "a")
    assert _question(stopped, StepReasonCode.VERIFY_AUDIO_MISSING)["episodes"] == ["S01E03"]
    assert may_look_again(stopped)
    assert not (config.paths.staging_dir / "_quarantine").exists() and searches == []
    asked = acquire.wanted.get(season)
    assert asked is not None and asked.status == "grabbed"
    _answer(store, "a", second)

    assert run("a", lobe, search) is TunnelRunOutcome.DONE

    going = {2, 3} if second is AudioAnswer.REPLACE else {2}
    episodes = [one for one in acquire.wanted.list_pending() if one.kind == "episode"]
    assert {one.episode for one in episodes} == going and len(searches) == 1
    assert all(acquire.wanted.list_tried_hashes(one.id or 0) == (_HASH,) for one in episodes)
    assert {int(one.name[4:6]) for one in disk.rglob("*.mkv")} == {1, 2, 3} - going
    assert {int(one.name[4:6]) for one in (config.paths.staging_dir / "_quarantine").rglob("*.mkv")} == going


def test_a_pack_left_without_its_broken_episode_still_looks_for_the_audio_of_another(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    english: bytes,
) -> None:
    """The broken one is no longer awaited: it is set aside, and the one in English alone is asked again."""
    season = _grabbed(acquire, _HASH, "season", None)
    followed = acquire.wanted.get(season)
    assert followed is not None
    acquire.set_aside.mark(followed.followed_id, 1, 2, at=1, account_id=None)
    _pack(config, store, whole, season, third=english)
    run("a", lobe)
    _answer(store, "a", AudioAnswer.LEAVE)
    assert run("a", lobe) is TunnelRunOutcome.BLOCKED
    assert may_look_again(_read(store, "a"))
    _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert [one.episode for one in acquire.wanted.list_pending() if one.kind == "episode"] == [3]
    assert [one.name[:6] for one in disk.rglob("*.mkv")] == ["S01E01"]


def test_a_pack_with_nothing_left_to_file_ends(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    lobe: SimpleNamespace,
    run: Run,
    whole: bytes,
    english: bytes,
) -> None:
    """Every episode is broken or in English alone: the whole season is asked again, and the journey is over."""
    season = _grabbed(acquire, _HASH, "season", None)
    _pack(config, store, whole, season, third=english)
    (config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)" / _ONE).write_bytes(english)
    for _ in range(2):
        assert run("a", lobe) is TunnelRunOutcome.BLOCKED
        _answer(store, "a", AudioAnswer.REPLACE)

    assert run("a", lobe) is TunnelRunOutcome.DONE

    again = acquire.wanted.get(season)
    assert again is not None and (again.status, again.tried_hashes) == ("pending", (_HASH,))
    assert _read(store, "a").filed_path is None and list(disk.rglob("*.mkv")) == []
    assert len(list((config.paths.staging_dir / "_quarantine").rglob("*.mkv"))) == 3


def test_one_broken_episode_alone_has_no_other_to_file(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run
) -> None:
    """Nothing would be filed: the act is not offered."""
    store.tunnels.save(_journey("a", _RELEASE, _show(config, b"")))
    run("a", lobe)

    assert "others" not in _question(_read(store, "a")) and not may_leave(_read(store, "a"))


def test_a_part_that_never_came_has_its_own_words(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """The question names that cause, and none for a video that is empty or cut."""
    store.tunnels.save(_journey("a", _RELEASE, _show(config, whole + bytes(2 * 1024 * 1024) + whole)))
    run("a", lobe)
    assert _question(_read(store, "a"))["cause"] == "empty_part"
    (config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)" / _ONE).write_bytes(whole[: len(whole) // 3])
    stopped = _read(store, "a")
    stopped.resume(2000)
    store.tunnels.save(stopped)
    run("a", lobe)

    assert "cause" not in _question(_read(store, "a"))


@pytest.mark.parametrize("cause", ["seconds", "outlasted"])
def test_a_few_seconds_or_a_picture_that_stops_long_before_the_sound_wait_for_a_person(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, tmp_path: Path, cause: str
) -> None:
    """Both read well to their own end: the first was filed as the episode, and never searched again."""
    long = {"seconds": ("5", "5"), "outlasted": ("90", "120")}[cause]
    picture, sound = ["-f", "lavfi", "-i", "testsrc=s=64x64:r=5"], ["-f", "lavfi", "-i", "sine=frequency=440"]
    video = tmp_path / "made.mkv"
    made = ["-t", long[0], *picture, "-t", long[1], *sound, "-c:v", "mpeg4", "-c:a", "aac", str(video)]
    subprocess.run(["ffmpeg", "-loglevel", "error", *made], check=True, timeout=60)
    show = _show(config, video.read_bytes())
    store.tunnels.save(_journey("a", _RELEASE, show))

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED

    facts = _question(_read(store, "a"))
    assert facts["cause"] == cause
    said = reason_in_words(StepReason(StepReasonCode.VERIFY_VIDEO_BROKEN, facts))  # type: ignore[arg-type]
    assert t(f"cli_reasons.videoDamage.{cause}") in said
    assert (show / _ONE).exists() and list(disk.rglob("*.mkv")) == []


def test_an_arrival_whose_reader_loses_its_way_waits_for_a_person(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """Its length, its end and its weight are right: it was filed."""
    middle = len(whole) // 2
    broken = whole[:middle] + bytes(3000) + whole[middle + 3000 :]
    show = _show(config, broken)
    store.tunnels.save(_journey("a", _RELEASE, show))

    assert run("a", lobe) is TunnelRunOutcome.BLOCKED

    _question(_read(store, "a"))
    assert (show / _ONE).read_bytes() == broken and list(disk.rglob("*.mkv")) == []


def test_a_special_of_a_few_seconds_is_no_broken_video(tmp_path: Path) -> None:
    """A jingle is one: nothing is asked of it."""
    made = tmp_path / "S00E01.mkv"
    source = ["-f", "lavfi", "-t", "5", "-i", "testsrc=s=64x64:r=5", "-c:v", "mpeg4"]
    subprocess.run(["ffmpeg", "-loglevel", "error", *source, str(made)], check=True, timeout=60)

    [read] = read_videos(tmp_path, [Path("S00E01.mkv")], frozenset({"VO"}))

    assert (read.broken, read.cause) == (False, None)


def test_a_whole_arrival_takes_the_place_of_a_copy_with_an_empty_part(
    config: Config, disk: Path, store: AppStore, lobe: SimpleNamespace, run: Run, whole: bytes
) -> None:
    """The length its header gives protects nothing: the whole one replaces it, with no question."""
    padded = whole + bytes(2 * 1024 * 1024) + whole  # ffmpeg reads the first film, and its length
    show = _show(config, padded)
    store.tunnels.save(_journey("before", _RELEASE, show))
    assert run("before", lobe) is TunnelRunOutcome.BLOCKED, "it would be held today"
    _answer(store, "before", AudioAnswer.KEEP)
    assert run("before", lobe) is TunnelRunOutcome.DONE
    [held] = disk.rglob("*.mkv")
    assert held.read_bytes() == padded
    shutil.rmtree(show, ignore_errors=True)
    store.tunnels.save(_journey("a", "Drift.S01E01.FRENCH.720p.WEB-GRP", _show(config, whole)))

    assert run("a", lobe) is TunnelRunOutcome.DONE

    assert [one.read_bytes() for one in disk.rglob("*.mkv")] == [whole]
