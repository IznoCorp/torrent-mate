"""The address of the poster a medium is drawn with, one for every screen: tile, sheet, torrent, follow, queue card."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal
from urllib.parse import quote

from personalscraper.app.library.identity import Provider

__all__ = ["poster_of_medium", "poster_route_url"]

#: Where the v1 interface serves a medium, its prefix included.
_MEDIA_ROUTE: Final = "/api/v1/media"


def poster_route_url(provider: Provider, provider_id: str, kind: Literal["movie", "show"]) -> str:
    """``readMediaPoster``'s URL for one identity, prefix included, usable as an image source.

    A film and a show can share one provider number, so the URL names the kind the poster is of: without it
    the route would read the lowest holding row of either kind and both media would show one folder's poster.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider, percent-encoded as one path segment.
        kind: What the medium is.

    Returns:
        ``/api/v1/media/{provider}/{providerId}/poster?kind={kind}``.
    """
    return f"{_MEDIA_ROUTE}/{provider.value}/{quote(provider_id, safe='')}/poster?kind={kind}"


#: The order a film's ids name it, as the interface's ``MOVIE_ORDER`` does: TMDB first.
_MOVIE_ORDER: Final[tuple[Provider, ...]] = (Provider.TMDB, Provider.TVDB, Provider.IMDB)

#: The order a show's ids name it: TVDB first.
_SHOW_ORDER: Final[tuple[Provider, ...]] = (Provider.TVDB, Provider.TMDB, Provider.IMDB)


def poster_of_medium(
    kind: Literal["movie", "show"],
    ids: Mapping[str, int | str],
    folder_poster: bool,
    provider_url: str | None,
    language_poster: str | None = None,
) -> str | None:
    """The poster of a medium: the ONE derivation every screen shares.

    A medium has up to three sources for one image. The folder's own poster file comes first: it is the one
    Plex shows, and it is served from the page's origin, while a provider host the page's policy does not list
    (``www.thetvdb.com``, ``static.tvmaze.com``) is blocked by the browser. Without one, the poster a follow of
    the medium holds, which its cards draw until the medium is filed; then the provider's URL the NFO names. The
    folder's address is asked at the id the interface names the medium by, so every screen asks one address and
    the browser keeps one copy.

    Args:
        kind: What the medium is.
        ids: The ids of the row holding it, at least one when ``folder_poster``.
        folder_poster: Whether the library folder holds a poster file for it.
        provider_url: The provider's poster URL, or ``None``.
        language_poster: The poster a follow of the medium holds, or ``None``.

    Returns:
        ``readMediaPoster``'s URL when the folder holds a poster (a film's id TMDB first, then TVDB; a show's
        TVDB first, then TMDB; IMDb last); else the follow's poster when one is held; else the provider URL, or
        ``None``.
    """
    if not folder_poster:
        return language_poster if language_poster is not None else provider_url
    provider = next(known for known in (_MOVIE_ORDER if kind == "movie" else _SHOW_ORDER) if known.value in ids)
    return poster_route_url(provider, str(ids[provider.value]), kind)
