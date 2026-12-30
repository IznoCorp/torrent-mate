"""An episode Plex shows a frame of the video for, while its folder holds a real image: that image, given to Plex.

Plex finds no image beside a video whose name has an accent (``docs/reference/plex-api.md``, « A name with an accent »),
and no other name would do: the image is sent to it. Beside any other name it lists the image, and may still show the
frame it took before: that image is chosen.

* ONLY A FRAME IS REPLACED, never a provider's image, and never under a lock: a lock says that a person chose.
* THE LOCK PLEX SETS WITH AN IMAGE GIVEN IS TAKEN OFF AT ONCE, whatever Plex then shows: a better one its agent finds
  later wins, and one left on would pass for a person's. It is ours when there was none just before we asked. What is
  asked is written down first, so that the next pass ends what a stop or a refusal left.
* ONE TRY AN IMAGE THAT DID NOT HOLD: it is said once, and not given again until the folder's image changes.
* A FAILURE LIVES until what failed succeeds, is no longer needed, or the folder's image changes. It is tried again
  after the waits of :data:`_WAITS_S`; an image refused at each of them is not sent again. Each show with one has its
  row, which the maintenance page and the health check say.
* ONE FAILURE HOLDS NOTHING ELSE: the pass goes past it. Only a Plex that is away as a whole ends it.
* PRODUCTION ALONE SENDS: an image sent reaches every section of the server, so a sandbox counts what production would
  send. It chooses among the images Plex lists, which touches its own item alone.
* An image we sent is not left on an episode that became another: the folder's new one takes its place, and the former
  is remembered as ours until Plex shows the new one.

No file is touched. Every show is looked at about once a day, a bounded number of episodes a pass.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import astuple, dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.owed.model import DAY_S, HOUR_S, TAKEN_EARLY_S, Cause, OwedMedium, medium_keys
from personalscraper.app.store.owed_repository import OwedRepository, OwedRow
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.core.path_forms import one_spelling
from personalscraper.lock import FolderBusy
from personalscraper.logger import get_logger
from personalscraper.owed import EPISODE_IMAGES_GIVEN, EPISODE_IMAGES_UNTOLD, PLEX_ITSELF

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexItem
    from personalscraper.api.plex_images import PlexImage, PlexImages
    from personalscraper.conf.models.config import Config
    from personalscraper.indexer.library_view import IndexItem

__all__ = ["EpisodeImages"]

log = get_logger("app.owed.episode_images")

#: What begins the name each show's daily look is remembered under, beside those of the kinds.
_LOOK: Final = "episode_images"
#: How many episodes a pass asks Plex about, a show begun being ended: a question is answered in a few milliseconds.
_LOOKED_A_PASS: Final = 1000
#: How many images a pass gives, or fails to give, and the wait after each.
_GIVEN_A_PASS: Final = 20
_PAUSE_S: Final = 1.0
#: The images Plex reads beside an episode, by what follows the video's own name.
_ENDINGS: Final = ("-thumb.jpg", "-thumb.jpeg", "-thumb.png", ".jpg", ".jpeg", ".png")
_SENT: Final = "upload://"
#: How many episodes in a row Plex says nothing of before their show is left for later: each may cost a minute.
_SILENCES: Final = 3
#: How long what failed is left before it is tried again.
_WAITS_S: Final = (HOUR_S, 3 * HOUR_S, 12 * HOUR_S, DAY_S)
_REPLACES_A_FRAME: Final = (ImageState.REAL,)
#: What an episode that became another holds may be a frame of its own video: better than the other's image.
_REPLACES_OUR_OWN: Final = (ImageState.REAL, ImageState.STAND_IN)

type _Holding = Callable[[OwedMedium], AbstractContextManager[None]]


class _State(StrEnum):
    """Where an image given stands."""

    GIVEN = "given"
    """Shown, its lock taken off."""
    NOT_KEPT = "not_kept"
    """Plex does not show it, or showed it and went back to a frame: it is not given again."""


@dataclass(frozen=True, slots=True)
class _Image:
    """An image of a folder, as Plex may hold it.

    Attributes:
        sha1: The SHA-1 of the folder's image.
        chosen: The image's name in Plex when it was listed there; ``None`` for one sent.
    """

    sha1: str
    chosen: str | None

    def is_(self, image: PlexImage) -> bool:
        """Say whether an image Plex lists is this one.

        Args:
            image: It.

        Returns:
            Whether it is.
        """
        if self.chosen is not None:
            return image.key == self.chosen
        return image.key.startswith(_SENT) and image.key.endswith(f"/{self.sha1}")


@dataclass(frozen=True, slots=True)
class _Given(_Image):
    """An image given to an episode, and what became of it.

    Attributes:
        state: Where it stands.
    """

    state: _State


@dataclass(frozen=True, slots=True)
class _Asked(_Image):
    """An image Plex was asked to show: it may hold it, and its lock may still be on.

    Attributes:
        show: The episode's show, by its key.
    """

    show: str


@dataclass(frozen=True, slots=True)
class _Failure:
    """What fails for an episode, or for a whole show.

    Attributes:
        show: The show, by its key.
        since: Since when.
        attempts: How many times in a row.
        next_try: When it is tried again; ``None`` when it is not.
        detail: What was seen.
        sha1: The image Plex refused, if it is one.
    """

    show: str
    since: float
    attempts: int
    next_try: float | None
    detail: str
    sha1: str | None = None


class _Unanswered(Exception):
    """Plex did not answer a question."""


class _Away(Exception):
    """Plex answers nothing at all: nothing more is asked of it in this pass."""


class EpisodeImages:
    """The step of a pass, over what it remembers of the images given."""

    def __init__(
        self,
        plex: PlexImages,
        owed: OwedRepository,
        config: Config,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Hold what the step uses; nothing is read yet.

        Args:
            plex: The Plex client.
            owed: Where it remembers what it gave, and when it looked at each show.
            config: The configuration, for the roots of a sandbox.
            clock: The epoch clock.
            sleep: Waits after each image given.
        """
        self._plex = plex
        self._owed = owed
        self._config = config
        self._clock = clock
        self._sleep = sleep
        self._given: dict[str, _Given] = {}
        self._asked: dict[str, _Asked] = {}
        self._failing: dict[str, _Failure] = {}
        self._counts: Counter[str] = Counter()
        self._failed = 0

    def run(
        self,
        shows: Iterable[IndexItem],
        filed: Callable[[IndexItem], OwedMedium | None],
        holding: _Holding,
    ) -> dict[str, int]:
        """End what a pass left half done, then look at the shows whose turn it is.

        Args:
            shows: The shows of the library.
            filed: Says where one is filed; ``None`` when its folder cannot be reached.
            holding: Takes a show's folder, or raises ``FolderBusy``.

        Returns:
            How many episodes Plex shows our image for now, how many it did not keep it for, and in a sandbox how many
            would be sent theirs in production; each only when there are some.
        """
        self._counts, self._failed = Counter(), 0
        self._read()
        held = {keys[0]: item for item in shows if (keys := medium_keys("show", dict(item.ids)))}
        if held:
            self._failing = {key: one for key, one in self._failing.items() if one.show in held}
        try:
            self._end_what_was_asked()
            self._look(held, filed, holding)
        except _Away:
            # What was not looked at is due at the next pass, and what was asked is written down.
            log.info("owed.episode_images_wait_for_plex")
        self._write()
        self._say_what_fails()
        if self._counts:
            log.info("owed.episode_images", **self._counts)
        return dict(self._counts)

    # ------------------------------------------------------------------ the look

    def _look(
        self,
        shows: Mapping[str, IndexItem],
        filed: Callable[[IndexItem], OwedMedium | None],
        holding: _Holding,
    ) -> None:
        """Look at the shows whose turn it is, the one waiting longest first, until the pass has done its part.

        Args:
            shows: The shows, by their key.
            filed: Says where one is filed.
            holding: Takes a show's folder.

        Raises:
            _Away: Plex answers nothing any more.
        """
        now = self._clock()
        again = {one.show for one in self._failing.values() if one.next_try is not None and self._is_due(one)}
        due = [
            (looked, key)
            for key in shows
            if (looked := self._owed.looked_at(f"{_LOOK}:{key}") or 0.0) + DAY_S <= now + TAKEN_EARLY_S or key in again
        ]
        asked = 0
        for _looked, key in sorted(due):
            if asked >= _LOOKED_A_PASS or self._tried() >= _GIVEN_A_PASS:
                return
            show = filed(shows[key])
            if show is None:
                continue
            try:
                episodes = self._answered(self._plex.episodes_under(show.folder))
            except _Unanswered:
                self._go_past(key, key, "Plex did not list its episodes")
                self._owed.looked(f"{_LOOK}:{key}", now)
                continue
            asked += len(episodes)
            # What failed for an episode Plex holds no more fails no more, and it did list the show.
            listed = {episode.rating_key for episode in episodes}
            for one in [one for one, failure in self._failing.items() if failure.show == key and one not in listed]:
                if one not in self._asked:
                    self._failing.pop(one)
            if self._look_at_all(key, show, episodes, holding):
                self._owed.looked(f"{_LOOK}:{key}", now)

    def _look_at_all(self, key: str, show: OwedMedium, episodes: Iterable[PlexItem], holding: _Holding) -> bool:
        """Look at the episodes of one show.

        Args:
            key: The show's key.
            show: It.
            episodes: Those Plex holds.
            holding: Takes the show's folder.

        Returns:
            Whether the show had its turn; not when the pass has done its part, or another work has the folder.

        Raises:
            _Away: Plex answers nothing any more.
        """
        silences = 0
        # What failed before comes last: it keeps no other episode waiting.
        for episode in sorted(episodes, key=lambda each: each.rating_key in self._failing):
            if self._tried() >= _GIVEN_A_PASS:
                return False
            one = episode.rating_key
            failure = self._failing.get(one)
            if one in self._asked or (
                failure is not None and failure.next_try is not None and not self._is_due(failure)
            ):
                continue
            try:
                if self._look_at(key, show, episode, holding):
                    self._failing.pop(one, None)
            except _Unanswered:
                self._go_past(one, key, "Plex did not answer about it")
                silences += 1
                if silences >= _SILENCES:
                    return True
                continue
            except FolderBusy as exc:
                log.info("owed.episode_images_busy", folder=show.folder.name, detail=str(exc))
                return False
            except (OSError, SandboxGuardError) as exc:
                self._fail(one, key, f"its folder's image was not read: {exc}")
            silences = 0
        return True

    def _look_at(self, key: str, show: OwedMedium, episode: PlexItem, holding: _Holding) -> bool:
        """Give one episode its image, if Plex shows a frame for it, or one we sent for what it was before.

        Args:
            key: Its show's key.
            show: Its show.
            episode: It.
            holding: Takes the show's folder.

        Returns:
            Whether nothing fails for it.

        Raises:
            _Unanswered: Plex did not answer.
            FolderBusy: Another work has the folder.
            OSError: The disk did not give the image.
            SandboxGuardError: The folder is not this environment's.
        """
        one, before = episode.rating_key, self._given.get(episode.rating_key)
        frame = self._answered(self._plex.shows_frame(one))
        if not frame and (before is None or before.chosen is not None or before.state is not _State.GIVEN):
            return True
        with holding(show):
            image = _image_of(episode)
            if image is None:
                return True
            content = image.read_bytes()
            sha1 = hashlib.sha1(content, usedforsecurity=False).hexdigest()
            known = before is not None and before.sha1 == sha1
            worth = known or image_state(image, decode=True) in (_REPLACES_A_FRAME if frame else _REPLACES_OUR_OWN)
        if known and before is not None:
            if frame and before.state is _State.GIVEN:
                self._not_kept(one, before, "a frame came back")
            return True
        if not worth or self._answered(self._plex.image_locked(one)):
            return True
        assert_all_within_sandbox(self._config, show.folder)
        if not frame and before is not None and not self._still_shows(one, before):
            # The folder's image is another than the one we sent, and its agent's took that one's place.
            self._given.pop(one)
            return True
        return not self._refused_for_good(one, sha1) and self._give(one, key, image, sha1, content)

    def _refused_for_good(self, one: str, sha1: str) -> bool:
        """Say whether Plex refused an image at every try; what failed with a former image is forgotten.

        Args:
            one: The episode's key.
            sha1: The image the folder holds now.

        Returns:
            Whether it did.
        """
        failure = self._failing.get(one)
        if failure is None or failure.sha1 is None:
            return False
        if failure.sha1 != sha1:
            self._failing.pop(one)
            return False
        return failure.next_try is None

    def _give(self, one: str, show: str, image: Path, sha1: str, content: bytes) -> bool:
        """Give an episode the image its folder holds.

        Args:
            one: The episode's key.
            show: Its show's.
            image: That image: Plex lists it when the video whose name it bears has no accent.
            sha1: Its SHA-1.
            content: Its bytes.

        Returns:
            Whether nothing fails for it.

        Raises:
            _Unanswered: Plex did not answer.
        """
        chosen = None
        if one_spelling(image.name):
            listed = self._answered(self._plex.images(one))
            local = next((each for each in listed if each.provider == "local"), None)
            if local is None:
                # Plex has not read the folder since the image came: it will by itself.
                return True
            chosen = local.key
            if self._answered(self._plex.image_locked(one)):
                # A person chose while Plex was asking its sources.
                return True
        elif not self._plex.may_send():
            self._counts["episode_images_production_only"] += 1
            return True
        asked = _Asked(sha1, chosen, show)
        self._asked[one] = asked
        self._write()
        if chosen is not None:
            accepted = self._plex.choose_image(one, chosen)
        else:
            accepted = self._plex.send_image(one, content)
        given = self._end(one, asked, accepted=accepted)
        self._sleep(_PAUSE_S)
        return given

    def _tried(self) -> int:
        """How many images the pass gave or failed to give.

        Returns:
            It; one left to production costs Plex nothing, and is not among them.
        """
        return self._counts["episode_images_for_plex"] + self._counts["episode_images_not_kept"] + self._failed

    # ------------------------------------------------------------------ the lock

    def _end_what_was_asked(self) -> None:
        """End what a stop, or a refusal of Plex, left between an image given and its lock taken off.

        Raises:
            _Away: Plex answers nothing any more.
        """
        for one, asked in list(self._asked.items()):
            failure = self._failing.get(one)
            if failure is not None and not self._is_due(failure):
                continue
            try:
                if not self._answered(self._plex.lists_item(one)):
                    self._asked.pop(one)
                    self._failing.pop(one, None)
                elif self._end(one, asked, accepted=None):
                    self._failing.pop(one, None)
            except _Unanswered:
                self._go_past(one, asked.show, "Plex did not answer about it")

    def _end(self, one: str, asked: _Asked, *, accepted: bool | None) -> bool:
        """Take the lock off an image given, and note whether Plex shows it.

        Args:
            one: The episode's key.
            asked: The image.
            accepted: Whether Plex accepted it just now; ``None`` when an earlier pass gave it: it may never have
                reached Plex, and a person may have chosen since.

        Returns:
            Whether nothing fails for it.

        Raises:
            _Unanswered: Plex did not answer.
        """
        shown = self._shown(one)
        former = self._given.get(one)
        ours = shown is not None and asked.is_(shown)
        still_former = shown is not None and former is not None and former.is_(shown)
        as_before = shown is None or shown.is_frame or still_former
        # There was no lock when it was asked: one found now with what we asked, or with what was there, is ours. One
        # found later with a third image is of a person who chose since.
        if (accepted is not None or ours or as_before) and (
            self._answered(self._plex.image_locked(one))
            and (not self._plex.unlock_image(one) or self._answered(self._plex.image_locked(one)))
        ):
            self._fail(one, asked.show, "the lock Plex set with our image is still on")
            return False
        self._asked.pop(one)
        if ours:
            self._given[one] = _Given(asked.sha1, asked.chosen, _State.GIVEN)
            self._counts["episode_images_for_plex"] += 1
            return True
        if accepted is None:
            if as_before:
                # It did not get there, or did not hold: the next look says which, what failed being kept until then.
                return one not in self._failing
            self._given.pop(one, None)
            return True
        if not accepted or still_former:
            self._fail(
                one, asked.show, "Plex refused our image" if not accepted else "Plex kept the former", asked.sha1
            )
            return False
        self._not_kept(one, asked, "Plex accepted it and does not show it")
        return True

    def _still_shows(self, one: str, image: _Image) -> bool:
        """Say whether an episode shows an image of ours.

        Args:
            one: The episode's key.
            image: The image.

        Returns:
            Whether it does.

        Raises:
            _Unanswered: Plex did not answer.
        """
        shown = self._shown(one)
        return shown is not None and image.is_(shown)

    def _shown(self, one: str) -> PlexImage | None:
        """The image an episode shows.

        Args:
            one: The episode's key.

        Returns:
            It; ``None`` when Plex says of none that it is shown.

        Raises:
            _Unanswered: Plex did not answer.
        """
        return next((each for each in self._answered(self._plex.images(one)) if each.selected), None)

    def _not_kept(self, one: str, image: _Image, why: str) -> None:
        """Note an image Plex did not keep: it is said, and not given again.

        Args:
            one: The episode's key.
            image: The image.
            why: What was seen.
        """
        log.warning("owed.episode_image_not_kept", rating_key=one, sha1=image.sha1, detail=why)
        self._given[one] = _Given(image.sha1, image.chosen, _State.NOT_KEPT)
        self._counts["episode_images_not_kept"] += 1

    # ------------------------------------------------------------------ what fails

    def _is_due(self, failure: _Failure) -> bool:
        """Say whether the time to try again has come.

        Args:
            failure: What failed.

        Returns:
            Whether it has, or there is no time set.
        """
        return failure.next_try is None or failure.next_try <= self._clock() + TAKEN_EARLY_S

    def _go_past(self, one: str, show: str, detail: str) -> None:
        """Note that Plex did not answer about one thing, if it still answers at all.

        Args:
            one: The episode's key, or the show's for the show itself.
            show: The show's key.
            detail: What was asked.

        Raises:
            _Away: It does not: nothing is wrong with that thing.
        """
        if not self._plex.answers():
            raise _Away
        self._fail(one, show, detail)

    def _fail(self, one: str, show: str, detail: str, sha1: str | None = None) -> None:
        """Note a failure, and when it is tried again.

        Args:
            one: The episode's key, or the show's for the show itself.
            show: The show's key.
            detail: What was seen.
            sha1: The image Plex refused: it is tried again at each wait, then no more.
        """
        now = self._clock()
        before = self._failing.get(one)
        sha1 = sha1 or (before.sha1 if before is not None else None)
        attempts = 1 if before is None else before.attempts + 1
        wait = _WAITS_S[min(attempts, len(_WAITS_S)) - 1]
        ended = sha1 is not None and attempts > len(_WAITS_S)
        self._failing[one] = _Failure(
            show, now if before is None else before.since, attempts, None if ended else now + wait, detail, sha1
        )
        self._failed += 1
        log.warning("owed.episode_image_failed", show=show, rating_key=one, detail=detail, attempts=attempts)

    def _say_what_fails(self) -> None:
        """Keep one row for each show something fails for: the maintenance page and the health check read them."""
        failing: dict[str, list[_Failure]] = {}
        for failure in self._failing.values():
            failing.setdefault(failure.show, []).append(failure)
        for row in self._owed.rows():
            if row.kind == EPISODE_IMAGES_UNTOLD and row.medium not in failing:
                self._owed.forget(row.medium, row.kind)
        for show, failures in failing.items():
            oldest = min(failures, key=lambda failure: failure.since)
            self._owed.save(
                OwedRow(
                    show,
                    EPISODE_IMAGES_UNTOLD,
                    oldest.since,
                    cause=Cause.FAILED,
                    detail=oldest.detail,
                    attempts=max(failure.attempts for failure in failures),
                    next_try=min((each.next_try for each in failures if each.next_try is not None), default=None),
                    failing_since=oldest.since,
                )
            )

    # ------------------------------------------------------------------ what is remembered

    def _read(self) -> None:
        """Read what was given, what was asked and what fails."""
        row = next((row for row in self._owed.rows([PLEX_ITSELF]) if row.kind == EPISODE_IMAGES_GIVEN), None)
        kept = json.loads(row.progress) if row is not None and row.progress else {}
        self._given = {
            one: _Given(sha1, chosen, _State(state)) for one, (sha1, chosen, state) in kept.get("given", {}).items()
        }
        self._asked = {one: _Asked(*fields) for one, fields in kept.get("asked", {}).items()}
        self._failing = {one: _Failure(*fields) for one, fields in kept.get("failing", {}).items()}

    def _write(self) -> None:
        """Write it down, in one row; none before there is something to remember."""
        if not (self._given or self._asked or self._failing) and not self._owed.rows([PLEX_ITSELF]):
            return
        kept = {
            name: {one: astuple(it) for one, it in held.items()}
            for name, held in (("given", self._given), ("asked", self._asked), ("failing", self._failing))
        }
        self._owed.save(OwedRow(PLEX_ITSELF, EPISODE_IMAGES_GIVEN, self._clock(), progress=json.dumps(kept)))

    @staticmethod
    def _answered[T](answer: T | None) -> T:
        """Take an answer of Plex.

        Args:
            answer: It.

        Returns:
            It.

        Raises:
            _Unanswered: There was none.
        """
        if answer is None:
            raise _Unanswered
        return answer


def _image_of(episode: PlexItem) -> Path | None:
    """The image beside an episode's video, under a name Plex reads for it.

    Args:
        episode: The episode.

    Returns:
        It; ``None`` when there is none.
    """
    for file in episode.files:
        video = Path(file)
        for ending in _ENDINGS:
            if (image := video.with_name(f"{video.stem}{ending}")).is_file():
                return image
    return None
