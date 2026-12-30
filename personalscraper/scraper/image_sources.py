"""Where the images of a medium come from: every provider the settings name, in their order.

The images the medium's own details carried come first, then each provider of ``ArtworkProvider`` is asked in turn, and
only while none has answered with an image that serves. A poster in the medium's own language goes first when the
settings ask it. Then an image in a language of the settings, or with no text on it, goes before any other; one in
another language is better than none.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._contracts import ArtworkProvider
from personalscraper.core.languages import language_code
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.metadata._base import ArtworkItem, EpisodeInfo
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient

__all__ = [
    "UNREAD_DETAILS",
    "Artwork",
    "MediumImages",
    "as_artwork",
    "ids_of",
    "one_language",
    "order_images",
    "told_of",
    "whole_still",
    "written_in",
]

log = get_logger("scraper.image_sources")

#: An image as the providers' payloads spell it: ``file_path``, ``iso_639_1``, ``vote_average``.
Artwork = dict[str, Any]
#: The key of details made of a sheet alone, no provider having given them.
UNREAD_DETAILS: Final = "unread_details"
#: What an image shows, as the providers sort them.
ImageType = Literal["poster", "backdrop"]

#: The codes the providers write a language with, folded onto one, beside those :func:`language_code` knows: TVDB's
#: three letters against TMDB's two, and the languages one of them splits where its images do not (Cantonese is
#: ``cn`` on a TMDB film, whose posters are ``zh``; Bokmål and Nynorsk are Norwegian).
_ONE_CODE: Final[Mapping[str, str]] = {
    **dict.fromkeys(("cn", "yue", "zhtw"), "zh"),
    **dict.fromkeys(("nor", "nb", "nob", "nn", "nno"), "no"),
    **{"ara": "ar", "ben": "bn", "bos": "bs", "bul": "bg", "cat": "ca", "ces": "cs", "ell": "el", "est": "et"},
    **{"eus": "eu", "fas": "fa", "fin": "fi", "gle": "ga", "glg": "gl", "heb": "he", "hin": "hi", "hrv": "hr"},
    **{"hun": "hu", "hye": "hy", "ind": "id", "isl": "is", "kan": "kn", "kat": "ka", "kaz": "kk", "khm": "km"},
    **{"lav": "lv", "lit": "lt", "mal": "ml", "mar": "mr", "mkd": "mk", "mon": "mn", "msa": "ms", "pan": "pa"},
    **{"pol": "pl", "ron": "ro", "slk": "sk", "slv": "sl", "sqi": "sq", "srp": "sr", "swe": "sv", "tam": "ta"},
    **{"tel": "te", "tgl": "tl", "tha": "th", "tur": "tr", "ukr": "uk", "urd": "ur", "vie": "vi"},
}
#: TMDB's code of a work with no spoken language.
_WORDLESS: Final = "xx"


def one_language(raw: str | None) -> str | None:
    """Read the language a provider names, of a medium or of an image, in one code for both.

    Args:
        raw: The provider's code (``"fr"``, ``"fra"``, ``"cn"``, ``"xx"``…).

    Returns:
        Its code; ``None`` when it names none.
    """
    code = language_code(raw)
    return None if code == _WORDLESS else _ONE_CODE.get(code, code) if code else None


def _language(image: Artwork) -> str | None:
    """The language written on an image, as the settings spell it.

    Args:
        image: The image.

    Returns:
        Its two-letter code; ``None`` for an image with no text.
    """
    return one_language(image.get("iso_639_1"))


def written_in(images: Iterable[Artwork], language: str | None) -> list[Artwork]:
    """The images written in one language, the best voted first.

    Args:
        images: The images.
        language: The language, in the code :func:`one_language` gives; ``None`` keeps none.

    Returns:
        Those that have an address.
    """
    return order_images((one for one in images if language is not None and _language(one) == language), {})


def as_artwork(item: ArtworkItem) -> Artwork:
    """Write an image of a client as the details' payloads spell it.

    Args:
        item: The image.

    Returns:
        It.
    """
    return {"file_path": item.url, "iso_639_1": item.language, "vote_average": item.vote_average}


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


def told_of(ep: EpisodeInfo) -> dict[str, Any]:
    """What a provider tells of an episode: its plot and air date for its sheet, its length and its first title.

    Args:
        ep: The episode, as the provider's client parsed it.

    Returns:
        ``overview``, ``air_date``, ``runtime_minutes`` and ``original_title``, those it gives.
    """
    told = {
        "overview": ep.overview,
        "air_date": ep.air_date,
        "runtime_minutes": ep.runtime_minutes,
        "original_title": ep.original_title,
    }
    return {key: value for key, value in told.items() if value}


@dataclass
class MediumImages:
    """The images of one medium, each provider asked once and only when needed.

    Attributes:
        registry: The providers; ``None`` leaves the details' images alone.
        media_type: What the medium is.
        ids: Its ids, by provider (:func:`ids_of`).
        carried: The images its details carried, by type.
        languages: The rank of each language of the settings.
        own_language: The medium's, whose posters go before any other; ``None`` when the settings do not ask it, or
            no provider says it.
        answered: Whether a provider said what images it has: only then can « none has one » be said.
        unanswered: The classes of what kept a provider from answering: nothing then says it has no image.
        carried_unanswered: The class of what kept TVDB from listing the images of the details it gave, until it is
            asked for them again and answers.
    """

    registry: ProviderRegistry | None
    media_type: MediaType
    ids: Mapping[str, str]
    carried: Mapping[ImageType, list[Artwork]]
    languages: Mapping[str | None, int]
    own_language: str | None = None
    answered: bool = True
    unanswered: list[str] = field(default_factory=list)
    carried_unanswered: str | None = None
    _asked: dict[str, dict[ImageType, list[Artwork]]] = field(default_factory=dict)
    _seasons: dict[int, list[Artwork] | None] = field(default_factory=dict)

    def addresses(self, wanted: ImageType) -> Iterator[str]:
        """The addresses of the images of one type, the best first; a provider is asked when the ones before ran out.

        Args:
            wanted: The type.

        Yields:
            Each address once, as the provider gives it.
        """
        said: set[str] = set()
        # A details read carries French, English and textless images alone: another language's are at the provider's own
        # list, which is asked before an English one is settled for. A background is best without text: none of this.
        if wanted == "poster":
            for address in self._own_posters():
                if address not in said:
                    said.add(address)
                    yield address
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

    def _own_posters(self) -> Iterator[str]:
        """The medium's posters in its own language, a provider being asked when the ones before ran out.

        Yields:
            Each address, the same maybe twice; none when the medium's language is not asked for.
        """
        if self.own_language is None:
            return
        for read in self._pools("poster"):
            for image in written_in(read(), self.own_language):
                yield image["file_path"]

    def own_language_posters(self, season: int | None, details: Mapping[str, Any]) -> Iterator[str]:
        """The posters in the medium's own language that a scrape puts before any other.

        Args:
            season: The season they are of; ``None`` for the medium's.
            details: What the details say of the season, as :meth:`season_addresses` takes it.

        Returns:
            Their addresses, the best first.
        """
        if season is None:
            return self._own_posters()
        return (one["file_path"] for one in written_in(self._season_posters(season, details), self.own_language))

    def misses_own_language(self, taken: str, season: int | None, details: Mapping[str, Any]) -> bool:
        """Whether a poster was taken in another language while one in the medium's own may exist.

        Args:
            taken: The address of the one taken.
            season: The season it is of; ``None`` for the medium's.
            details: What the details say of the season.

        Returns:
            Whether it was: one is listed and did not come, or what would list it did not answer.
        """
        if self.own_language is None:
            return False
        listed = False
        # Read no further than the one taken: no provider is asked for the rest.
        for address in self.own_language_posters(season, details):
            if address == taken:
                return False
            listed = True
        return listed or self.own_language_untold(season)

    def own_language_untold(self, season: int | None) -> bool:
        """Whether what would list a poster in the medium's own language did not answer.

        Args:
            season: The season; ``None`` for the medium.

        Returns:
            It, of what was asked so far.
        """
        if season is None:
            return bool(self.unanswered or self.carried_unanswered)
        return self._seasons.get(season, []) is None

    def season_addresses(self, season: int, details: Mapping[str, Any]) -> Iterator[str]:
        """The addresses of a season's poster: its own in the medium's language, the provider's pick, the medium's.

        A season's own poster in another language goes before the medium's: it alone tells the season from the others.

        Args:
            season: The season.
            details: What the details say of it: its ``posters`` when they list them (``None``: their provider did not
                answer), and its ``poster_path``.

        Yields:
            Each, as the provider gives it; the same may come twice.
        """
        for image in written_in(self._season_posters(season, details), self.own_language):
            yield image["file_path"]
        if details.get("poster_path"):
            yield details["poster_path"]
        yield from self.addresses("poster")

    def _season_posters(self, season: int, details: Mapping[str, Any]) -> list[Artwork]:
        """The posters of a season, in every language, from the provider the details come from.

        Args:
            season: The season.
            details: What the details say of it.

        Returns:
            Them; none when the medium's language is not asked for, or the provider did not answer.
        """
        if self.own_language is None or not details:
            return []
        if "posters" in details:
            if details["posters"] is None:
                self._seasons[season] = None
            return list(details["posters"] or [])
        # TVDB's details list them; TMDB's do not, and another provider may number the seasons otherwise.
        if "tmdb" not in self.ids or self.registry is None:
            return []
        if season not in self._seasons:
            try:
                tmdb = cast("TMDBClient", self.registry.get("tmdb"))
                self._seasons[season] = [as_artwork(one) for one in tmdb.get_season_posters(self.ids["tmdb"], season)]
            except Exception as exc:  # noqa: BLE001 — a client raises many classes: the pick of the details is left
                log.warning("season_posters_unanswered", season=season, error=type(exc).__name__)
                self._seasons[season] = None
        return self._seasons[season] or []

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
            if name == "tvdb":
                self.carried_unanswered = None
            for item in items:
                if item.type in found:
                    found[item.type].append(as_artwork(item))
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
