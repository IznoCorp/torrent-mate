"""What of a film or a show a person chose, and where the profile of a television left it.

A medium is found in Plex by its provider ids, never by its title: one no id finds is not known. The profile of a
television is that of the last playback heard on it; it is never named.
"""

from __future__ import annotations

from typing import Literal

from personalscraper.api.plex_playback import PlexMedium
from personalscraper.app.errors import AppBadRequest, AppConflict, AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.playback.history import medium_ref
from personalscraper.app.playback.model import ViewingRow
from personalscraper.app.playback.shelf import PlexShelf
from personalscraper.app.remote.model import Resume
from personalscraper.app.store.store import AppStore
from personalscraper.core.identity import MediaRef

__all__ = ["Chooser", "Scope"]

type Scope = Literal["film", "next", "show", "season", "episode"]


class Chooser:
    """Finds the items of Plex a choice names."""

    def __init__(self, store: AppStore, shelf: PlexShelf | None) -> None:
        """Keep what is read.

        Args:
            store: The environment's ``app.db``.
            shelf: Finds films and episodes in Plex; ``None`` without a Plex.
        """
        self._store = store
        self._shelf = shelf

    def chosen(
        self,
        profile: int | None,
        ref: MediaRef,
        *,
        kind: Literal["movie", "show"],
        scope: Scope,
        season: int | None,
        episode: int | None,
    ) -> tuple[PlexMedium, list[PlexMedium]]:
        """Find in Plex the items a person chose, in the order aired.

        Args:
            profile: Whose history is read; ``None`` when not known.
            ref: The film or the show.
            kind: Which of the two.
            scope: What of it.
            season: For a season or an episode.
            episode: For an episode.

        Returns:
            The film or show, and the items, never empty.

        Raises:
            AppRefusal: ``media.not_found``, ``playback.plex_away``, ``remote.episode_needed``,
                ``request.invalid``.
        """
        found = self.held(ref, kind)
        if (scope == "film") != (kind == "movie"):
            raise AppBadRequest("The scope does not fit the kind.", code=RefusalCode.REQUEST_INVALID)
        if scope == "film":
            return found, [found]
        aired = self.episodes(found.rating_key)
        if scope == "show":
            chosen = [one for one in aired if one.season]
        elif scope == "season":
            chosen = [one for one in aired if one.season == season and season is not None]
        elif scope == "episode":
            chosen = [one for one in aired if one.season == season and one.episode == episode]
        elif profile is None:
            raise AppConflict("Who watches is not known.", code=RefusalCode.REMOTE_EPISODE_NEEDED)
        else:
            chosen = self._next(profile, found, ref, aired)
        if not chosen:
            raise AppNotFound("Plex holds none of what was chosen.", code=RefusalCode.MEDIA_NOT_FOUND)
        return found, chosen

    def followed(self, show: PlexMedium, first: PlexMedium) -> list[PlexMedium]:
        """Give an episode and those aired after it, which follow it on the screen.

        Args:
            show: The show.
            first: The episode; a special stays alone.

        Returns:
            Them, in order.
        """
        if show.kind != "show" or not first.season:
            return [first]
        after = (first.season, first.episode or 0)
        later = [one for one in self.episodes(show.rating_key) if (one.season or 0, one.episode or 0) > after]
        return [first, *later]

    def resume(self, profile: int | None, ref: MediaRef, kind: Literal["movie", "show"]) -> Resume:
        """Say what « continue » would start on a device.

        Args:
            profile: Whose history is read; ``None`` when not known.
            ref: The film or the show.
            kind: Which of the two.

        Returns:
            The episode and where it was left; empty when who watches there is not known.

        Raises:
            AppRefusal: ``media.not_found``, ``playback.plex_away``.
        """
        if profile is None:
            return Resume()
        found = self.held(ref, kind)
        if kind == "movie":
            return Resume(position_ms=self.left_at(profile, ref, found, found))
        following = self._next(profile, found, ref, self.episodes(found.rating_key))
        if not following:
            return Resume()
        first = following[0]
        return Resume(first.season, first.episode, self.left_at(profile, ref, found, first))

    def held(self, ref: MediaRef, kind: str) -> PlexMedium:
        """Find a film or a show in Plex by its provider ids.

        Args:
            ref: Its ids.
            kind: ``movie`` or ``show``.

        Returns:
            The item.

        Raises:
            AppRefusal: ``media.not_found``, ``playback.plex_away``.
        """
        if self._shelf is None:
            raise AppUnavailable("No Plex server.", code=RefusalCode.PLAYBACK_PLEX_AWAY)
        found = self._shelf.find(ref, kind)
        if found is None:
            raise AppNotFound("Plex holds nothing of this medium.", code=RefusalCode.MEDIA_NOT_FOUND)
        return found

    def episodes(self, show_key: str) -> list[PlexMedium]:
        """List a show's episodes as aired.

        Args:
            show_key: The show's item.

        Returns:
            Them.

        Raises:
            AppUnavailable: ``playback.plex_away``.
        """
        found = None if self._shelf is None else self._shelf.episodes(show_key)
        if found is None:
            raise AppUnavailable("Plex did not list the episodes.", code=RefusalCode.PLAYBACK_PLEX_AWAY)
        return found

    def _viewings(self, profile: int | None, ref: MediaRef, item: PlexMedium, kind: str) -> list[ViewingRow]:
        """Read what the profile of a device did with a film or a show, latest first.

        Args:
            profile: Whose history is read; ``None`` when not known.
            ref: The film or show, as asked.
            item: It in Plex.
            kind: ``movie`` or ``episode``.

        Returns:
            Them; none when the profile is not known.
        """
        if profile is None:
            return []
        asked = next(
            (provider, str(one))
            for provider, one in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id), ("imdb", ref.imdb_id))
            if one
        )
        provider, provider_id = medium_ref(kind, item.guids) or asked
        return self._store.playback.of_medium(provider, provider_id, kind, [profile])

    def left_at(self, profile: int | None, ref: MediaRef, found: PlexMedium, item: PlexMedium) -> int | None:
        """Say where the profile of a device left an item unfinished.

        Args:
            profile: Whose history is read; ``None`` when not known.
            ref: The film or show, as asked.
            found: It in Plex.
            item: The film, or one of the show's episodes.

        Returns:
            Milliseconds; ``None`` when finished, never started or not known.
        """
        kind = "movie" if found.kind == "movie" else "episode"
        latest = next(
            (
                one
                for one in self._viewings(profile, ref, found, kind)
                if kind == "movie" or (one.season, one.episode) == (item.season, item.episode)
            ),
            None,
        )
        if latest is None or latest.finished or not latest.last_position_s:
            return None
        return latest.last_position_s * 1000

    def _next(self, profile: int | None, show: PlexMedium, ref: MediaRef, aired: list[PlexMedium]) -> list[PlexMedium]:
        """Choose the first episode the profile of the television has not finished.

        Args:
            profile: Whose history is read; ``None`` when not known.
            show: The show in Plex.
            ref: The show, as asked.
            aired: Its episodes in order.

        Returns:
            The one, or none when all are finished.
        """
        finished = {(one.season, one.episode) for one in self._viewings(profile, ref, show, "episode") if one.finished}
        return [one for one in aired if one.season and (one.season, one.episode) not in finished][:1]
