"""The image Plex shows for an episode: read, given one of ours, and left to Plex again.

Read on the real server (1.43.5, 2026-12-30):

* An image sent as a body (``POST /library/metadata/{key}/posters``) is shown at once, and listed as
  ``upload://posters/…/<SHA-1 of its bytes>``. Sent twice, it is kept once.
* AN IMAGE SENT BELONGS TO THE SERVER, not to a section: Plex keeps it for the matched show, and lists it for every item
  of that show. A sandbox shares production's server, so :meth:`PlexImages.send_image` sends from production alone.
  An image chosen is the item's own: another item of the same show keeps what it shows, and no file is made.
* Plex locks the field by itself when an image is sent or chosen; a locked one never changes, whatever its agent finds.
  A choice made by a person is told by that same lock.
* Unlocked, it stays through every refresh while its agent has none, and gives way to one it finds later.
* ``PUT …/poster`` answers 200 to an image Plex does not hold, and locks the field all the same: only what is shown
  afterwards tells whether a choice was made.
* ``GET …/posters`` has Plex ask its online sources; ``GET …/thumbs``, the frames of the video alone, does not.

As in :mod:`personalscraper.api.plex`, nothing raises and the token is never logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from personalscraper.api.plex import _GUARD_TIMEOUT, PlexClient, PlexItem
from personalscraper.conf.environment import is_sandboxed
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    import requests

__all__ = ["PlexImage", "PlexImages"]

log = get_logger("api.plex_images")

#: How Plex names an image it took from the video.
_FRAME: Final = "media://"
#: The field an episode's image is, among those a lock holds.
_FIELD: Final = "thumb"


@dataclass(frozen=True, slots=True)
class PlexImage:
    """One image Plex lists for an item.

    Attributes:
        key: Its name there: ``upload://…``, ``metadata://…``, ``media://…`` or an address.
        provider: Where it is from; ``local`` for one beside the video.
        selected: Whether it is the one shown.
    """

    key: str
    provider: str | None
    selected: bool

    @property
    def is_frame(self) -> bool:
        """Whether Plex took it from the video."""
        return self.key.startswith(_FRAME)


class PlexImages(PlexClient):
    """The Plex client, with what it takes to give an episode its image."""

    def answers(self) -> bool:
        """Say whether the server answers now, whatever became of one question: asked anew each time.

        Returns:
            Whether it does.
        """
        try:
            return self._get("/identity").status_code == 200  # noqa: PLR2004 — HTTP's OK
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning("plex.away", error=type(exc).__name__)
            return False

    def episodes_under(self, folder: Path) -> list[PlexItem] | None:
        """List the episodes Plex holds under a folder.

        Args:
            folder: The show's folder.

        Returns:
            Them; ``None`` when Plex did not answer.
        """
        held = self._held_under(folder)
        return None if held is None else [item for item in held if item.grandparent_key]

    def shows_frame(self, rating_key: str) -> bool | None:
        """Say whether an episode shows a frame of its video.

        Args:
            rating_key: The episode.

        Returns:
            ``None`` when Plex did not say.
        """
        frames = self._images(rating_key, "thumbs")
        return None if frames is None else any(one.selected and one.is_frame for one in frames)

    def images(self, rating_key: str) -> list[PlexImage] | None:
        """List every image an episode may show. Plex asks its online sources for it: once per image given, no more.

        Args:
            rating_key: The episode.

        Returns:
            Them; ``None`` when Plex did not say.
        """
        return self._images(rating_key, "posters")

    def image_locked(self, rating_key: str) -> bool | None:
        """Say whether an episode's image is locked: a person chose it, or it was just given.

        Args:
            rating_key: The episode.

        Returns:
            ``None`` when Plex did not say.
        """
        entries = self._listed(f"/library/metadata/{rating_key}", rating_key)
        if not entries:
            return None
        fields = entries[0].get("Field")
        return any(
            isinstance(one, dict) and one.get("name") == _FIELD and one.get("locked") in (True, 1, "1")
            for one in (fields if isinstance(fields, list) else [])
        )

    @staticmethod
    def may_send() -> bool:
        """Say whether this environment sends images: production alone, what is sent reaching every section.

        Returns:
            Whether :meth:`send_image` sends anything.
        """
        return not is_sandboxed()

    def send_image(self, rating_key: str, content: bytes) -> bool:
        """Send an episode an image, which Plex shows and locks. Refused in a sandbox, whatever the caller.

        Args:
            rating_key: The episode.
            content: The image's bytes.

        Returns:
            Whether Plex accepted it; ``False`` in a sandbox, where it is not asked.
        """
        if not self.may_send():
            log.warning("plex.image_send_refused_in_sandbox", rating_key=rating_key)
            return False
        try:
            answer = self._session.post(
                f"{self.base_url}/library/metadata/{rating_key}/posters",
                data=content,
                headers={"X-Plex-Token": self._token, "Accept": "application/json"},
                timeout=_GUARD_TIMEOUT,
                allow_redirects=False,
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning("plex.image_send_unreachable", rating_key=rating_key, error=type(exc).__name__)
            return False
        return self._accepted(answer, "send", rating_key)

    def choose_image(self, rating_key: str, image: str) -> bool:
        """Have an episode show an image Plex lists, which it locks.

        Args:
            rating_key: The episode.
            image: The image's :attr:`PlexImage.key`.

        Returns:
            Whether Plex accepted the request, which does not say that the image is shown.
        """
        return self._put_image(f"/library/metadata/{rating_key}/poster", {"url": image}, "choose", rating_key)

    def unlock_image(self, rating_key: str) -> bool:
        """Leave an episode's image to Plex again: the one shown stays until its agent finds one.

        Args:
            rating_key: The episode.

        Returns:
            Whether Plex accepted the request.
        """
        return self._put_image(f"/library/metadata/{rating_key}", {f"{_FIELD}.locked": "0"}, "unlock", rating_key)

    def _put_image(self, path: str, parameters: dict[str, str], act: str, rating_key: str) -> bool:
        """Issue one PUT on an episode's image and fold every failure into ``False``.

        Args:
            path: Server-absolute path.
            parameters: Query parameters, never the token.
            act: What is asked, for the log.
            rating_key: The episode.

        Returns:
            Whether Plex accepted it.
        """
        try:
            answer = self._put(path, parameters)
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning(f"plex.image_{act}_unreachable", rating_key=rating_key, error=type(exc).__name__)
            return False
        return self._accepted(answer, act, rating_key)

    @staticmethod
    def _accepted(answer: requests.Response, act: str, rating_key: str) -> bool:
        """Read whether Plex accepted an act on an image.

        Args:
            answer: Its answer; a redirection is not followed, and is no acceptance.
            act: What was asked, for the log.
            rating_key: The episode.

        Returns:
            Whether it did.
        """
        if answer.status_code // 100 == 2:  # noqa: PLR2004 — the success class of HTTP
            return True
        log.warning(f"plex.image_{act}_http_error", rating_key=rating_key, status=answer.status_code)
        return False

    def _images(self, rating_key: str, which: str) -> list[PlexImage] | None:
        """List images of an episode.

        Args:
            rating_key: The episode.
            which: ``posters`` or ``thumbs``.

        Returns:
            Them; ``None`` when Plex did not say.
        """
        entries = self._listed(f"/library/metadata/{rating_key}/{which}", rating_key)
        if entries is None:
            return None
        return [
            PlexImage(str(one["ratingKey"]), one.get("provider"), one.get("selected") in (True, 1, "1"))
            for one in entries
            if one.get("ratingKey")
        ]

    def _listed(self, path: str, rating_key: str) -> list[dict[str, Any]] | None:
        """Read the ``Metadata`` entries of an answer.

        Args:
            path: Server-absolute path.
            rating_key: The episode.

        Returns:
            Them; ``None`` when Plex did not answer, or answered something unparseable.
        """
        try:
            answer = self._get(path, timeout=_GUARD_TIMEOUT)
            if answer.status_code != 200:  # noqa: PLR2004 — HTTP's OK
                log.warning("plex.images_http_error", rating_key=rating_key, status=answer.status_code)
                return None
            entries = answer.json()["MediaContainer"].get("Metadata", [])
            return [one for one in entries if isinstance(one, dict)]
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning("plex.images_unread", rating_key=rating_key, error=type(exc).__name__)
            return None
