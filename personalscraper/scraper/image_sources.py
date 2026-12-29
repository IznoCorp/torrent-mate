"""Where the images of a medium come from: every provider the settings name, in their order.

The images the medium's own details carried come first, then each provider of ``ArtworkProvider`` is asked in turn, and
only while none has answered with an image that serves. An image in a language of the settings, or with no text on it,
goes before any other; one in another language is better than none.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._contracts import ArtworkProvider
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.metadata._base import EpisodeInfo
    from personalscraper.api.metadata.registry import ProviderRegistry

__all__ = ["UNREAD_DETAILS", "Artwork", "MediumImages", "ids_of", "order_images", "told_of", "whole_still"]

log = get_logger("scraper.image_sources")

#: An image as the providers' payloads spell it: ``file_path``, ``iso_639_1``, ``vote_average``.
Artwork = dict[str, Any]
#: The key of details made of a sheet alone, no provider having given them.
UNREAD_DETAILS: Final = "unread_details"
#: What an image shows, as the providers sort them.
ImageType = Literal["poster", "backdrop"]

#: TVDB's three-letter codes of the languages an artwork setting can name; any other is « another language ».
_TWO_LETTERS: Final = {
    "fra": "fr",
    "eng": "en",
    "spa": "es",
    "deu": "de",
    "ita": "it",
    "jpn": "ja",
    "kor": "ko",
    "por": "pt",
    "rus": "ru",
    "zho": "zh",
    "ara": "ar",
    "nld": "nl",
}


def _language(image: Artwork) -> str | None:
    """The language written on an image, as the settings spell it.

    Args:
        image: The image.

    Returns:
        Its two-letter code; ``None`` for an image with no text.
    """
    language = image.get("iso_639_1") or None
    return _TWO_LETTERS.get(language, language) if language else None


def order_images(images: Iterable[Artwork], languages: Mapping[str | None, int]) -> list[Artwork]:
    """Order images, the best first: the settings' languages, then no text, then any other; the best voted of each.

    Args:
        images: The images.
        languages: The rank of each language of the settings, the best being 0.

    Returns:
        Those that have an address.
    """

    def rank(image: Artwork) -> tuple[int, float]:
        """Rank one image.

        Args:
            image: It.

        Returns:
            Its place, the lowest first.
        """
        language = _language(image)
        others = len(languages) + (1 if language is not None else 0)
        return languages.get(language, others), -float(image.get("vote_average") or 0.0)

    return sorted((one for one in images if one.get("file_path")), key=rank)


def ids_of(details: Mapping[str, Any], media_type: MediaType) -> dict[str, str]:
    """The ids a medium's details name it by, by provider.

    Args:
        details: The details, in the shape the sheets are written from.
        media_type: What the medium is.

    Returns:
        Its TMDB, TVDB and IMDb ids, those it has.
    """
    external = details.get("external_ids") or {}
    # A film's own id is TMDB's; a show's is its TMDB cross-reference, 0 when it has none.
    ids = {
        "tmdb": details.get("id") or external.get("tmdb_id"),
        "tvdb": external.get("tvdb_id"),
        "imdb": external.get("imdb_id") or details.get("imdb_id"),
    }
    if media_type == MediaType.MOVIE:
        # TMDB's films carry no TVDB id that was checked: the film is looked for there by its other ids.
        ids.pop("tvdb")
    return {provider: str(value) for provider, value in ids.items() if value}


def whole_still(address: str) -> str:
    """An episode's image at its full size: TMDB's client names a thumbnail, too small for a television.

    Args:
        address: The image's address, as the provider's client gives it.

    Returns:
        The address of the whole image; empty when the provider has none.
    """
    return address.replace("/t/p/w300/", "/t/p/original/")


def told_of(ep: EpisodeInfo) -> dict[str, str]:
    """What a provider tells of an episode, for its sheet: its plot and its air date.

    Args:
        ep: The episode, as the provider's client parsed it.

    Returns:
        ``overview`` and ``air_date``, those it gives.
    """
    return {key: value for key, value in (("overview", ep.overview), ("air_date", ep.air_date)) if value}


@dataclass
class MediumImages:
    """The images of one medium, each provider asked once and only when needed.

    Attributes:
        registry: The providers; ``None`` leaves the details' images alone.
        media_type: What the medium is.
        ids: Its ids, by provider (:func:`ids_of`).
        carried: The images its details carried, by type.
        languages: The rank of each language of the settings.
        answered: Whether a provider said what images it has: only then can « none has one » be said.
        unanswered: The classes of what kept a provider from answering: nothing then says it has no image.
    """

    registry: ProviderRegistry | None
    media_type: MediaType
    ids: Mapping[str, str]
    carried: Mapping[ImageType, list[Artwork]]
    languages: Mapping[str | None, int]
    answered: bool = True
    unanswered: list[str] = field(default_factory=list)
    _asked: dict[str, dict[ImageType, list[Artwork]]] = field(default_factory=dict)

    def addresses(self, wanted: ImageType) -> Iterator[str]:
        """The addresses of the images of one type, the best first; a provider is asked when the ones before ran out.

        Args:
            wanted: The type.

        Yields:
            Each address once, as the provider gives it.
        """
        said: set[str] = set()
        others: list[Artwork] = []
        for read in self._pools(wanted):
            for image in order_images(read(), self.languages):
                language = _language(image)
                if language is not None and language not in self.languages:
                    others.append(image)
                elif image["file_path"] not in said:
                    said.add(image["file_path"])
                    yield image["file_path"]
        for image in order_images(others, self.languages):
            if image["file_path"] not in said:
                said.add(image["file_path"])
                yield image["file_path"]

    def _pools(self, wanted: ImageType) -> Iterator[Callable[[], list[Artwork]]]:
        """The places images are read from, in their order.

        Args:
            wanted: The type.

        Yields:
            The read of each place.
        """
        yield lambda: list(self.carried.get(wanted) or [])
        if self.registry is None:
            return
        for provider in self.registry.providers_for(ArtworkProvider):
            yield lambda provider=provider: self._ask(provider).get(wanted, [])  # type: ignore[misc]

    def _ask(self, provider: Any) -> dict[ImageType, list[Artwork]]:
        """Ask a provider for the medium's images, once.

        Args:
            provider: The provider, a client of the registry.

        Returns:
            Its images by type; none when it does not know the medium, or did not answer (kept in ``unanswered``).
        """
        name = str(getattr(provider, "provider_name", ""))
        if name in self._asked:
            return self._asked[name]
        found: dict[ImageType, list[Artwork]] = {"poster": [], "backdrop": []}
        self._asked[name] = found
        try:
            medium = self.ids.get(name) or self._found_there(provider)
            items = provider.get_artwork_urls(medium, self.media_type) if medium else []
            self.answered = self.answered or bool(medium)
            for item in items:
                if item.type in found:
                    found[item.type].append(
                        {"file_path": item.url, "iso_639_1": item.language, "vote_average": item.vote_average}
                    )
        except Exception as exc:  # noqa: BLE001 — a client raises many classes: each says the provider gave no answer
            self.unanswered.append(type(exc).__name__)
            log.warning("images_provider_unanswered", provider=name, error=type(exc).__name__)
        return found

    def _found_there(self, provider: Any) -> str | None:
        """Look a film up at a provider that lists it under an id of its own.

        Args:
            provider: The provider.

        Returns:
            Its id there; ``None`` when it does not list it, or cannot be asked so.
        """
        find = getattr(provider, "find_movie_id", None)
        if self.media_type != MediaType.MOVIE or find is None or not self.ids:
            return None
        found = find(self.ids)
        self.answered = True
        return str(found) if found else None
