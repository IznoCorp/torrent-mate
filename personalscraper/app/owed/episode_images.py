"""An episode Plex shows a frame of the video for, while its folder holds a real image: that image, given to Plex.

Plex finds no image beside a video whose name has an accent (``docs/reference/plex-api.md``, « A name with an accent »),
and no other name would do: the image is sent to it. Beside any other name it lists the image, and may still show the
frame it took before: that image is chosen.

* ONLY A FRAME IS REPLACED, never a provider's image, and never under a lock: a lock says that a person chose.
* THE LOCK PLEX SETS WITH AN IMAGE GIVEN IS TAKEN OFF AT ONCE: a better one its agent finds later wins. What is given is
  written down before it is asked, so that a lock left on by a stop or a refusal is recognised, by the image's SHA-1,
  and taken off by the next pass; no other lock ever is.
* ONE TRY AN IMAGE: one that did not hold is said once, and not given again until the folder's image changes.
* PRODUCTION ALONE SENDS: an image sent reaches every section of the server, so a sandbox counts what production would
  send. It chooses among the images Plex lists, which touches its own item alone.
* An image we sent is not left on an episode that became another: the folder's new one takes its place.

No file is touched. Every show is looked at about once a day, a bounded number of episodes a pass.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.owed.model import DAY_S, TAKEN_EARLY_S, OwedMedium, medium_keys
from personalscraper.app.store.owed_repository import OwedRepository, OwedRow
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.core.path_forms import one_spelling
from personalscraper.lock import FolderBusy
from personalscraper.logger import get_logger
from personalscraper.owed import EPISODE_IMAGES_GIVEN, PLEX_ITSELF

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
#: How many images a pass gives, and the wait after each.
_GIVEN_A_PASS: Final = 20
_PAUSE_S: Final = 1.0
#: The images Plex reads beside an episode, by what follows the video's own name.
_ENDINGS: Final = ("-thumb.jpg", "-thumb.jpeg", "-thumb.png", ".jpg", ".jpeg", ".png")
_SENT: Final = "upload://"
#: How many shows in a row Plex says nothing of before it is taken for away.
_SILENCES: Final = 3
_REPLACES_A_FRAME: Final = (ImageState.REAL,)
#: What an episode that became another holds may be a frame of its own video: better than the other's image.
_REPLACES_OUR_OWN: Final = (ImageState.REAL, ImageState.STAND_IN)

type _Holding = Callable[[OwedMedium], AbstractContextManager[None]]


class _State(StrEnum):
    """Where an image given stands."""

    ASKED = "asked"
    """Asked: Plex may hold it, and its lock may still be on."""
    GIVEN = "given"
    """Shown, its lock taken off."""
    NOT_KEPT = "not_kept"
    """Plex does not show it, or showed it and went back to a frame: it is not given again."""


@dataclass(frozen=True, slots=True)
class _Given:
    """An image given to an episode.

    Attributes:
        sha1: The SHA-1 of the folder's image.
        state: Where it stands.
        chosen: The image's name in Plex when it was listed there; ``None`` for one sent.
    """

    sha1: str
    state: _State
    chosen: str | None = None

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


class _Unanswered(Exception):
    """Plex did not answer: nothing more is asked of it in this pass."""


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
        self._given = self._read()
        try:
            self._end_what_was_asked()
            self._look(shows, filed, holding)
        except _Unanswered:
            # What was not looked at is due at the next pass, and what was asked is written down.
            log.info("owed.episode_images_wait_for_plex")
        self._note_failures()
        if self._counts:
            log.info("owed.episode_images", **self._counts)
        return dict(self._counts)

    # ------------------------------------------------------------------ the look

    def _look(
        self, shows: Iterable[IndexItem], filed: Callable[[IndexItem], OwedMedium | None], holding: _Holding
    ) -> None:
        """Look at the shows whose turn it is, the one waiting longest first, until the pass has done its part.

        Args:
            shows: The shows.
            filed: Says where one is filed.
            holding: Takes a show's folder.

        Raises:
            _Unanswered: Plex answers nothing any more.
        """
        now = self._clock()
        due = [
            (looked, name, item)
            for item in shows
            for name in [f"{_LOOK}:{key}" for key in medium_keys("show", dict(item.ids))[:1]]
            if (looked := self._owed.looked_at(name) or 0.0) + DAY_S <= now + TAKEN_EARLY_S
        ]
        asked = silences = 0
        for _looked, name, item in sorted(due, key=lambda one: one[:2]):
            if asked >= _LOOKED_A_PASS:
                return
            show = filed(item)
            if show is None:
                continue
            try:
                episodes = self._answered(self._plex.episodes_under(show.folder))
                asked += len(episodes)
                for episode in episodes:
                    if self._tried() >= _GIVEN_A_PASS:
                        return
                    self._look_at(show, episode, holding)
            except _Unanswered:
                # One episode Plex fails on must not keep the other shows waiting for ever.
                self._failed += 1
                silences += 1
                log.warning("owed.episode_images_unanswered", folder=show.folder.name)
                if silences >= _SILENCES:
                    raise
                continue
            except FolderBusy as exc:
                log.info("owed.episode_images_busy", folder=show.folder.name, detail=str(exc))
                continue
            except (OSError, SandboxGuardError) as exc:
                log.warning("owed.episode_images_unread", folder=show.folder.name, error=str(exc))
                self._failed += 1
                continue
            silences = 0
            self._owed.looked(name, now)

    def _look_at(
        self,
        show: OwedMedium,
        episode: PlexItem,
        holding: _Holding,
    ) -> None:
        """Give one episode its image, if Plex shows a frame for it, or one we sent for what it was before.

        Args:
            show: Its show.
            episode: It.
            holding: Takes the show's folder.

        Raises:
            _Unanswered: Plex did not answer.
            FolderBusy: Another work has the folder.
            OSError: The disk did not give the image.
            SandboxGuardError: The folder is not this environment's.
        """
        key, before = episode.rating_key, self._given.get(episode.rating_key)
        frame = self._answered(self._plex.shows_frame(key))
        if not frame and (before is None or before.chosen is not None or before.state is not _State.GIVEN):
            return
        with holding(show):
            image = _image_of(episode)
            if image is None:
                return
            content = image.read_bytes()
            sha1 = hashlib.sha1(content, usedforsecurity=False).hexdigest()
            known = before is not None and before.sha1 == sha1
            worth = known or image_state(image, decode=True) in (_REPLACES_A_FRAME if frame else _REPLACES_OUR_OWN)
        if known and before is not None:
            if frame and before.state is _State.GIVEN:
                self._not_kept(key, before, "a frame came back")
            return
        if not worth or self._answered(self._plex.image_locked(key)):
            return
        assert_all_within_sandbox(self._config, show.folder)
        if not frame:
            # The folder's image is another than the one we sent: Plex may show that one still, or its agent's.
            shown = self._answered(self._plex.images(key))
            if before is not None and not any(one.selected and before.is_(one) for one in shown):
                self._remember(key, None)
                return
        self._give(key, image, _Given(sha1, _State.ASKED), content)

    def _give(self, key: str, image: Path, given: _Given, content: bytes) -> None:
        """Give an episode the image its folder holds.

        Args:
            key: The episode's key.
            image: That image: Plex lists it when the video whose name it bears has no accent.
            given: What is about to be given.
            content: The image's bytes.

        Raises:
            _Unanswered: Plex did not answer.
        """
        if one_spelling(image.name):
            listed = self._answered(self._plex.images(key))
            local = next((one for one in listed if one.provider == "local"), None)
            if local is None:
                # Plex has not read the folder since the image came: it will by itself.
                return
            given = replace(given, chosen=local.key)
        elif not self._plex.may_send():
            self._counts["episode_images_production_only"] += 1
            return
        self._remember(key, given)
        if given.chosen is not None:
            accepted = self._plex.choose_image(key, given.chosen)
        else:
            accepted = self._plex.send_image(key, content)
        if not accepted:
            # An answer that did not come says nothing: the next pass looks at what Plex shows.
            self._failed += 1
            return
        self._end(key, given)
        self._sleep(_PAUSE_S)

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
            _Unanswered: Plex did not answer.
        """
        for key, given in list(self._given.items()):
            if given.state is not _State.ASKED:
                continue
            if self._answered(self._plex.lists_item(key)):
                self._end(key, given, again=True)
            else:
                self._remember(key, None)

    def _end(self, key: str, given: _Given, *, again: bool = False) -> None:
        """Take the lock off an image given, once Plex shows it.

        Args:
            key: The episode's key.
            given: The image.
            again: Whether an earlier pass gave it: it may never have reached Plex, and a person may have chosen since.

        Raises:
            _Unanswered: Plex did not answer.
        """
        shown = self._answered(self._plex.images(key))
        if not any(one.selected and given.is_(one) for one in shown):
            if again:
                self._remember(key, None)
            else:
                self._not_kept(key, given, "Plex accepted it and does not show it")
            return
        if self._answered(self._plex.image_locked(key)) and (
            not self._plex.unlock_image(key) or self._answered(self._plex.image_locked(key))
        ):
            log.warning("owed.episode_image_still_locked", rating_key=key, sha1=given.sha1)
            self._failed += 1
            return
        self._remember(key, replace(given, state=_State.GIVEN))
        self._counts["episode_images_for_plex"] += 1

    def _not_kept(self, key: str, given: _Given, why: str) -> None:
        """Note an image Plex did not keep: it is said, and not given again.

        Args:
            key: The episode's key.
            given: The image.
            why: What was seen.
        """
        log.warning("owed.episode_image_not_kept", rating_key=key, sha1=given.sha1, detail=why)
        self._remember(key, replace(given, state=_State.NOT_KEPT))
        self._counts["episode_images_not_kept"] += 1

    # ------------------------------------------------------------------ what is remembered

    def _row(self) -> OwedRow | None:
        """The one row everything is remembered in.

        Returns:
            It; ``None`` before the first image.
        """
        return next((row for row in self._owed.rows([PLEX_ITSELF]) if row.kind == EPISODE_IMAGES_GIVEN), None)

    def _read(self) -> dict[str, _Given]:
        """Read the images given.

        Returns:
            Them, by the episode's key in Plex.
        """
        row = self._row()
        kept = json.loads(row.progress) if row is not None and row.progress else {}
        return {key: _Given(sha1, _State(state), chosen) for key, (sha1, state, chosen) in kept.items()}

    def _remember(self, key: str, given: _Given | None) -> None:
        """Write down where an image stands.

        Args:
            key: The episode's key.
            given: The image; ``None`` forgets it.
        """
        if given is None:
            self._given.pop(key, None)
        else:
            self._given[key] = given
        progress = json.dumps({one: [it.sha1, it.state, it.chosen] for one, it in self._given.items()})
        self._owed.save(replace(self._row() or self._new_row(), progress=progress))

    def _note_failures(self) -> None:
        """Write down since when something fails, for the health check; a pass where nothing did ends it."""
        row = self._row()
        if self._failed and (row is None or row.failing_since is None):
            self._owed.save(replace(row or self._new_row(), failing_since=self._clock()))
        elif not self._failed and row is not None and row.failing_since is not None and not self._waits():
            self._owed.save(replace(row, failing_since=None))

    def _waits(self) -> bool:
        """Whether an image given still waits for its lock to be taken off.

        Returns:
            Whether one does.
        """
        return any(given.state is _State.ASKED for given in self._given.values())

    def _new_row(self) -> OwedRow:
        """An empty memory.

        Returns:
            It.
        """
        return OwedRow(PLEX_ITSELF, EPISODE_IMAGES_GIVEN, self._clock())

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
