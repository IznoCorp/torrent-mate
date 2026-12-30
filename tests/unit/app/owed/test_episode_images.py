"""An episode Plex shows a frame of the video for is given the image its folder holds, and nothing else is touched."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from personalscraper.api.plex import PlexItem
from personalscraper.api.plex_images import PlexImage, PlexImages
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.owed.episode_images import EpisodeImages
from personalscraper.conf import sandbox_guard
from personalscraper.conf.environment import Environment
from personalscraper.owed import EPISODE_IMAGES_GIVEN, PLEX_ITSELF, OwedKindId
from tests._images import jpeg, stand_in
from tests.unit.app.owed.conftest import DAY, HOUR, Library

_ADMIN = Actor.system(InstanceCeiling(forbidden=frozenset(), read_only=False), account_id="owner", name="Owner")

_FRAME = PlexImage("media://a/b.bundle/Contents/Thumbnails/thumb1.jpg", None, True)
_PROVIDED = PlexImage("metadata://posters/tv.plex.agents.series_1", "tmdb", True)
_LOCAL = PlexImage("metadata://posters/5cfd", "local", False)
_OURS = jpeg(shade=40, size=(90, 60))
_ACCENTED = "S01E01 - \u00c9t\u00e9"


def _sent(content: bytes) -> str:
    """The name Plex gives an image it was sent."""
    return f"upload://posters/seasons/1/episodes/1/{hashlib.sha1(content).hexdigest()}"


@dataclass
class _Plex:
    """A server of episodes, which does what the real one was seen doing.

    Attributes:
        files: Each episode's file.
        listed: The images each one lists.
        locked: Those whose image is locked.
        up: Whether it answers.
        unlocks: Whether it takes a lock off.
        takes: Whether it shows what it accepts.
        accepts: Whether it accepts an image sent.
        dumb: The episodes it fails on.
        unlisted: The shows it fails to list, by their folder's name.
        asked: The acts and the lists its online sources are asked for.
    """

    files: dict[str, Path] = field(default_factory=dict)
    listed: dict[str, list[PlexImage]] = field(default_factory=dict)
    locked: set[str] = field(default_factory=set)
    up: bool = True
    unlocks: bool = True
    takes: bool = True
    accepts: bool = True
    dumb: set[str] = field(default_factory=set)
    unlisted: set[str] = field(default_factory=set)
    asked: list[tuple[str, str]] = field(default_factory=list)

    def shown(self, key: str) -> str:
        """The image an episode shows."""
        return next(one.key for one in self.listed[key] if one.selected)

    def show(self, key: str, image: PlexImage) -> None:
        """Have an episode show an image."""
        others = [replace(one, selected=False) for one in self.listed[key] if one.key != image.key]
        self.listed[key] = [*others, replace(image, selected=True)]

    def answers(self) -> bool:
        """Say whether it answers at all."""
        return self.up

    def episodes_under(self, folder: Path) -> list[PlexItem] | None:
        """List a show's episodes."""
        if not self.up or folder.name in self.unlisted:
            return None
        return [
            PlexItem(key, "", [], [str(file)], [], grandparent_key="70")
            for key, file in self.files.items()
            if file.is_relative_to(folder)
        ]

    def shows_frame(self, key: str) -> bool | None:
        """Say whether a frame is shown."""
        return self.shown(key).startswith("media://") if self.up and key not in self.dumb else None

    def images(self, key: str) -> list[PlexImage] | None:
        """List the images."""
        self.asked.append(("list", key))
        return self.listed[key] if self.up else None

    def image_locked(self, key: str) -> bool | None:
        """Say whether it is locked."""
        return key in self.locked if self.up else None

    def lists_item(self, key: str) -> bool | None:
        """Say whether it holds an episode."""
        return key in self.files if self.up else None

    @staticmethod
    def may_send() -> bool:
        """Send from production alone, as the client does."""
        return PlexImages.may_send()

    def send_image(self, key: str, content: bytes) -> bool:
        """Take an image, show it and lock it."""
        self.asked.append(("send", key))
        if not self.accepts:
            return False
        if self.takes:
            self.show(key, PlexImage(_sent(content), None, True))
        self.locked.add(key)
        return True

    def choose_image(self, key: str, image: str) -> bool:
        """Show a listed image and lock it."""
        self.asked.append(("choose", key))
        if self.takes:
            self.show(key, next(one for one in self.listed[key] if one.key == image))
        self.locked.add(key)
        return True

    def unlock_image(self, key: str) -> bool:
        """Take a lock off."""
        self.asked.append(("unlock", key))
        if self.unlocks:
            self.locked.discard(key)
        return self.unlocks


@dataclass
class _World:
    """A library of shows and its Plex."""

    library: Library
    plex: _Plex = field(default_factory=_Plex)
    _shows: dict[str, Path] = field(default_factory=dict)

    def episode(
        self,
        key: str,
        stem: str = _ACCENTED,
        image: bytes | None = _OURS,
        *,
        show: str = "1",
        shown: PlexImage = _FRAME,
    ) -> Path:
        """File an episode Plex shows something for.

        Args:
            key: Its key in Plex.
            stem: Its video's name.
            image: The image beside it, if any.
            show: Its show's id.
            shown: What Plex shows.

        Returns:
            Its video.
        """
        if show not in self._shows:
            item = self.library.index.item(f"Show {show}", kind="show", tvdb=show)
            self.library.index.episodes(item, 1, [1], folder=f"series/Show {show}/Saison 01")
            self._shows[show] = self.library.root / "series" / f"Show {show}" / "Saison 01"
            self._shows[show].mkdir(parents=True)
        video = self._shows[show] / f"{stem}.mkv"
        video.write_bytes(b"video")
        if image is not None:
            video.with_name(f"{stem}-thumb.jpg").write_bytes(image)
        self.plex.files[key] = video
        self.plex.listed[key] = [shown]
        return video

    def run(self) -> dict[str, int]:
        """Make one pass, and keep its figures about Plex."""
        work = self.library.work(self.library.kind(lacks=None))
        work._episode_images = EpisodeImages(  # type: ignore[arg-type]
            self.plex,
            self.library.store.owed,
            self.library.config,
            clock=lambda: self.library.now,
            sleep=lambda _s: None,
        )
        return {name: count for name, count in work.run().items() if name.startswith("episode_images")}

    def next_day(self) -> dict[str, int]:
        """Make a pass a day later."""
        self.library.now += DAY
        return self.run()


@pytest.fixture
def world(library: Library) -> _World:
    """An empty one."""
    return _World(library)


def test_an_accented_episode_is_sent_its_image_and_left_unlocked(world: _World) -> None:
    """Plex never finds the image by its name; unlocked, a better one its agent finds later wins."""
    world.episode("7")

    assert world.run() == {"episode_images_for_plex": 1}
    assert (world.plex.shown("7"), world.plex.locked) == (_sent(_OURS), set())
    assert world.next_day() == {}
    assert [act for act, _key in world.plex.asked].count("send") == 1


def test_an_image_plex_lists_is_chosen_not_sent_again(world: _World) -> None:
    """Beside a plain name, Plex knows the folder's image and still shows its frame."""
    world.episode("7", "S01E01 - Pilot")
    world.plex.listed["7"].append(_LOCAL)

    assert world.run() == {"episode_images_for_plex": 1}
    assert (world.plex.shown("7"), world.plex.locked) == (_LOCAL.key, set())
    assert ("send", "7") not in world.plex.asked


@pytest.mark.parametrize("environment", [Environment.DEV, Environment.STAGING])
def test_a_sandbox_chooses_a_listed_image_and_leaves_the_sending_to_production(
    world: _World, monkeypatch: pytest.MonkeyPatch, environment: Environment
) -> None:
    """What is sent reaches every section of the server; what is chosen is the item's own. No failure is noted."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment.value)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda _path: True)
    (world.library.root / sandbox_guard.root_marker(environment)).write_bytes(b"")
    disk = world.library.config.disks[0].model_copy(update={"path": world.library.root})
    world.library.config = world.library.config.model_copy(update={"disks": [disk]})
    world.episode("7")
    world.episode("8", "S01E02 - Pilot")
    world.plex.listed["8"].append(_LOCAL)

    assert world.run() == {"episode_images_for_plex": 1, "episode_images_production_only": 1}
    assert (world.plex.shown("7"), world.plex.shown("8")) == (_FRAME.key, _LOCAL.key)
    assert not {("send", "7"), ("send", "8")} & set(world.plex.asked)
    world.library.now += 2 * DAY
    assert world.library.reads().overdue() == 0


def test_an_image_plex_has_not_read_yet_beside_a_plain_name_is_left_to_it(world: _World) -> None:
    """It reads the folder by itself: nothing is sent."""
    world.episode("7", "S01E01 - Pilot")

    assert world.run() == {}
    assert world.plex.asked == [("list", "7")]


def test_an_episode_of_two_files_is_given_the_image_plex_lists(world: _World) -> None:
    """The image belongs to the file without an accent: Plex lists it, though the other file's name has one."""
    world.episode("7", "S01E01 - Pilot")
    world.plex.listed["7"].append(_LOCAL)
    episode = PlexItem("7", "", [], [], [], grandparent_key="70")
    episode.files = [str(world.plex.files["7"]), str(world.plex.files["7"].with_name(f"{_ACCENTED}.avi"))]
    world.plex.episodes_under = lambda _folder: [episode]  # type: ignore[method-assign]

    assert world.run() == {"episode_images_for_plex": 1}
    assert world.plex.shown("7") == _LOCAL.key


def _locked(world: _World) -> None:
    """A person chose the frame."""
    world.plex.locked.add("7")


def _provided(world: _World) -> None:
    """Plex shows its agent's image."""
    world.plex.listed["7"] = [_PROVIDED]


def _from_the_video(world: _World) -> None:
    """The folder's image is itself a frame."""
    world.plex.files["7"].with_name(f"{_ACCENTED}-thumb.jpg").write_bytes(stand_in())


def _cut_short(world: _World) -> None:
    """The folder's image is broken."""
    world.plex.files["7"].with_name(f"{_ACCENTED}-thumb.jpg").write_bytes(_OURS[:-20])


def _none(world: _World) -> None:
    """The folder holds none."""
    world.plex.files["7"].with_name(f"{_ACCENTED}-thumb.jpg").unlink()


@pytest.mark.parametrize("case", [_locked, _provided, _from_the_video, _cut_short, _none])
def test_what_is_not_ours_to_change_is_left_alone(world: _World, case: Callable[[_World], None]) -> None:
    """A person's choice, a provider's image, and a folder with no real one; Plex is asked for no list either."""
    world.episode("7")
    case(world)
    before = (world.plex.shown("7"), set(world.plex.locked))

    assert world.run() == {}
    assert (world.plex.shown("7"), world.plex.locked) == before
    assert world.plex.asked == []


def test_a_lock_that_could_not_be_taken_off_is_taken_off_by_the_next_pass(world: _World) -> None:
    """The image is counted once its lock is off, not before, and the health check hears of it past a day."""
    world.episode("7")
    world.plex.unlocks = False

    assert world.run() == {}
    assert world.plex.locked == {"7"}
    world.library.now += DAY + HOUR
    assert world.library.reads().overdue() == 1

    world.plex.unlocks = True
    assert world.run() == {"episode_images_for_plex": 1}
    assert (world.plex.locked, world.library.reads().overdue()) == (set(), 0)
    assert [act for act, _key in world.plex.asked].count("send") == 1


def test_a_choice_made_since_keeps_its_lock(world: _World) -> None:
    """A pass stopped before the lock was off, then a person chose: the lock is theirs."""
    world.episode("7")
    world.plex.unlocks = False
    world.run()
    world.plex.show("7", _PROVIDED)
    world.plex.unlocks = True

    assert world.run() == {}
    assert (world.plex.shown("7"), world.plex.locked) == (_PROVIDED.key, {"7"})


@pytest.mark.parametrize("stem", [_ACCENTED, "S01E01 - Pilot"])
def test_an_image_that_did_not_hold_is_said_once_and_given_again_only_when_it_changes(world: _World, stem: str) -> None:
    """Never the same one every day for ever."""
    video = world.episode("7", stem)
    world.plex.listed["7"].append(_LOCAL)
    world.run()
    world.plex.show("7", _FRAME)

    assert world.next_day() == {"episode_images_not_kept": 1}
    assert world.next_day() == {}
    assert world.plex.shown("7") == _FRAME.key

    video.with_name(f"{stem}-thumb.jpg").write_bytes(jpeg(shade=200, size=(90, 60)))
    assert world.next_day() == {"episode_images_for_plex": 1}


def test_an_image_plex_accepts_and_does_not_show_is_not_counted_as_shown(world: _World) -> None:
    """It answers 200 to an image it does not hold, and locks the field all the same: that lock is no person's."""
    world.episode("7")
    world.plex.takes = False

    assert world.run() == {"episode_images_not_kept": 1}
    assert (world.plex.shown("7"), world.plex.locked) == (_FRAME.key, set())
    assert world.next_day() == {}


def test_the_lock_of_an_image_never_shown_is_taken_off_by_a_later_pass(world: _World) -> None:
    """Left on, it would pass for a person's choice, and the episode would keep its frame for ever."""
    world.episode("7")
    world.plex.takes = world.plex.unlocks = False
    assert world.run() == {}
    assert world.plex.locked == {"7"}

    world.plex.takes = world.plex.unlocks = True
    world.library.now += HOUR
    assert world.run() == {"episode_images_for_plex": 1}
    assert world.plex.locked == set()


@pytest.mark.parametrize("image", [jpeg(shade=200, size=(90, 60)), stand_in()])
def test_an_episode_that_became_another_does_not_keep_the_former_s_image(world: _World, image: bytes) -> None:
    """Plex keeps the item, and the image sent with it, when its show is corrected."""
    video = world.episode("7")
    world.run()
    video.with_name(f"{_ACCENTED}-thumb.jpg").write_bytes(image)

    assert world.next_day() == {"episode_images_for_plex": 1}
    assert (world.plex.shown("7"), world.plex.locked) == (_sent(image), set())


@pytest.mark.parametrize("way", ["accepts", "takes"])
def test_a_former_image_is_known_as_ours_until_the_new_one_is_shown(world: _World, way: str) -> None:
    """One refused send does not leave the former episode's image there for ever, nor untold."""
    video = world.episode("7")
    world.run()
    image = jpeg(shade=200, size=(90, 60))
    video.with_name(f"{_ACCENTED}-thumb.jpg").write_bytes(image)
    setattr(world.plex, way, False)
    assert world.next_day() == {}
    assert (world.plex.shown("7"), world.plex.locked) == (_sent(_OURS), set())
    world.library.now += DAY + HOUR
    assert world.library.reads().overdue() == 1

    setattr(world.plex, way, True)
    assert world.run() == {"episode_images_for_plex": 1}
    assert (world.plex.shown("7"), world.library.reads().overdue()) == (_sent(image), 0)


def test_an_image_always_refused_is_said_once_and_tried_less_and_less(world: _World) -> None:
    """After an hour, three, twelve, then a day each time; the alert stays until Plex takes it."""
    world.episode("7")
    world.plex.accepts = False
    sent: list[int] = []
    with capture_logs() as logs:
        for hour in range(5 * 24):
            before = world.plex.asked.count(("send", "7"))
            world.run()
            if world.plex.asked.count(("send", "7")) > before:
                sent.append(hour)
            assert world.library.reads().overdue() == (1 if hour > 24 else 0)
            world.library.now += HOUR

    assert sent == [0, 1, 4, 16, 40, 64, 88, 112]
    assert [log["event"] for log in logs if log["log_level"] == "warning"] == ["owed.episode_image_failed"]
    (medium,) = world.library.reads().read(_ADMIN)
    assert [thing.kind for thing in medium.things] == [OwedKindId.EPISODE_IMAGES_UNTOLD]

    world.plex.accepts = True
    assert world.next_day() == {"episode_images_for_plex": 1}
    assert world.library.reads().overdue() == 0
    assert world.library.reads().read(_ADMIN) == ()


def test_what_is_asked_is_written_down_before_plex_is_asked(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The process stopped once Plex had the image: the next pass knows the lock is ours."""
    world.episode("7")
    given = world.plex.send_image

    def stopped(key: str, content: bytes) -> bool:
        given(key, content)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(world.plex, "send_image", stopped)
        with pytest.raises(KeyboardInterrupt):
            world.run()
    assert world.plex.locked == {"7"}

    world.library.now += HOUR
    assert world.run() == {"episode_images_for_plex": 1}
    assert world.plex.locked == set()


def test_an_image_a_person_sent_is_not_taken_for_ours(world: _World) -> None:
    """It is a sent image as ours are, of another content: it stays, and so does its lock."""
    world.episode("7")
    world.plex.unlocks = False
    world.run()
    theirs = PlexImage(_sent(b"theirs"), None, True)
    world.plex.show("7", theirs)
    world.plex.unlocks = True
    world.next_day()
    world.next_day()

    assert (world.plex.shown("7"), world.plex.locked) == (theirs.key, {"7"})


def test_each_episode_waits_its_own_time(world: _World) -> None:
    """Another one of its show, tried again earlier, does not have it sent again."""
    world.episode("7")
    world.plex.accepts = False
    world.run()
    world.episode("8", "S01E02 - \u00c9t\u00e9")
    for _hour in range(2):
        world.library.now += HOUR
        world.run()

    assert [key for act, key in world.plex.asked if act == "send"] == ["7", "8", "7", "8"]


def test_a_failure_no_longer_needed_is_said_no_more(world: _World) -> None:
    """Its agent found an image since."""
    world.episode("7")
    world.plex.accepts = False
    world.run()
    world.plex.show("7", _PROVIDED)
    world.next_day()

    world.library.now += 2 * DAY
    assert world.library.reads().overdue() == 0


def test_the_agent_s_image_that_replaced_ours_stays(world: _World) -> None:
    """The folder's image changing later does not bring ours back over it."""
    video = world.episode("7")
    world.run()
    world.plex.show("7", _PROVIDED)
    video.with_name(f"{_ACCENTED}-thumb.jpg").write_bytes(jpeg(shade=200, size=(90, 60)))

    assert world.next_day() == {}
    assert world.plex.shown("7") == _PROVIDED.key


def test_a_plex_that_is_away_is_asked_later_and_nothing_is_counted(world: _World) -> None:
    """The show is still due at the next pass, whether Plex was away from the start or left on the way."""
    world.episode("7")
    world.library.plex_answers = False
    assert world.run() == {}
    world.library.plex_answers, world.plex.up = True, False
    assert world.run() == {}

    world.plex.up = True
    assert world.run() == {"episode_images_for_plex": 1}


def test_an_episode_plex_fails_on_keeps_no_other_show_waiting(world: _World) -> None:
    """Its own show is asked about again at the next pass, and the health check says it past a day."""
    world.episode("7", show="1")
    world.episode("8", show="2")
    world.plex.dumb = {"7"}

    assert world.run() == {"episode_images_for_plex": 1}
    assert world.plex.shown("8") == _sent(_OURS)
    world.library.now += DAY + HOUR
    assert world.library.reads().overdue() == 1


def test_an_image_waiting_for_its_lock_keeps_no_show_waiting(world: _World) -> None:
    """Plex fails on the one episode a former pass left half done; the others are looked at all the same."""
    world.episode("7", show="1")
    world.plex.unlocks = False
    world.run()
    world.plex.unlocks, world.plex.dumb = True, {"7"}
    world.plex.images = lambda key: None if key in world.plex.dumb else world.plex.listed[key]  # type: ignore[method-assign]
    world.episode("8", show="2")
    world.library.now += HOUR

    assert world.run() == {"episode_images_for_plex": 1}
    assert world.plex.shown("8") == _sent(_OURS)


def test_shows_plex_never_lists_keep_no_other_waiting(world: _World) -> None:
    """Four of them come first, and each is said."""
    for show in "1234":
        world.episode(show, show=show)
    world.plex.unlisted = {f"Show {show}" for show in "1234"}
    world.episode("9", show="9")

    assert world.run() == {"episode_images_for_plex": 1}
    world.library.now += DAY + HOUR
    assert world.library.reads().overdue() == 4
    world.plex.unlisted.clear()
    assert world.run() == {"episode_images_for_plex": 4}
    assert world.library.reads().overdue() == 0


def test_silent_episodes_keep_no_other_of_their_show_waiting(world: _World) -> None:
    """A show is left after three in a row; the next pass begins with the others."""
    for number in range(1, 6):
        world.episode(str(number), f"S01E0{number} - \u00c9t\u00e9")
    world.plex.dumb = {"1", "2", "3"}

    assert world.run() == {}
    world.library.now += HOUR
    assert world.run() == {"episode_images_for_plex": 2}


def test_a_plex_that_leaves_on_the_way_is_no_failure_of_a_medium(world: _World) -> None:
    """Its own absence is said by the health check's look at the services."""
    world.episode("7")
    world.plex.up = False
    world.run()

    world.library.now += 2 * DAY
    assert world.library.reads().overdue() == 0


def test_a_pass_gives_a_few_and_the_next_goes_on(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Gentle on Plex."""
    monkeypatch.setattr("personalscraper.app.owed.episode_images._GIVEN_A_PASS", 2)
    for number in range(1, 4):
        world.episode(str(number), f"S01E0{number} - \u00c9t\u00e9")

    assert world.run() == {"episode_images_for_plex": 2}
    assert world.run() == {"episode_images_for_plex": 1}


def test_a_show_is_looked_at_once_a_day(world: _World) -> None:
    """Thousands of episodes are not asked about every hour."""
    world.episode("7", shown=_PROVIDED)
    world.run()
    world.plex.show("7", _FRAME)
    world.library.now += HOUR

    assert world.run() == {}
    assert world.next_day() == {"episode_images_for_plex": 1}


def test_a_folder_in_use_is_left_to_the_next_pass(world: _World) -> None:
    """A filing or a correction is at work on it: its image may be the former medium's."""
    world.episode("7")
    world.library.writer = True
    assert world.run() == {}

    world.library.writer = False
    assert world.run() == {"episode_images_for_plex": 1}


def test_what_was_given_is_remembered_although_it_is_of_no_medium(world: _World) -> None:
    """The pass forgets what is owed to a medium that left the library; this row is Plex's own."""
    world.episode("7")
    world.run()
    world.library.now += 30 * DAY
    world.run()

    rows = [row for row in world.library.store.owed.rows() if row.kind == EPISODE_IMAGES_GIVEN]
    assert [row.medium for row in rows] == [PLEX_ITSELF]
