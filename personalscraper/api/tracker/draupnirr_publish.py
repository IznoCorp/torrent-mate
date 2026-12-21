"""draupnirr's publisher: its rules, its request and what each of its answers means.

Built from the site's members' wiki, as ``docs/reference/draupnirr-api.md`` (« Upload ») holds it; no upload was ever
captured, so an answer that is not understood is never taken for a refusal.

* The key is the account's passkey (``DRAUPNIRR_API_KEY``: the site has one secret, no scope separates reading from
  writing), sent as ``X-Api-Key`` on a transport of its own: nothing is retried, no breaker is shared with the searches,
  and no tracker health is written whatever the answer. The same value is the announce key of the torrent made to be
  uploaded. A ``drp_`` device token opens the API and never the announce, so it is no key here. The only guard is
  ``accepts_uploads``, off in the example.
* The site does not rewrite the torrent: its source tag (``DRAUPNIRR``) is what makes the hash the site's own. Its
  answer gives the sheet's opaque id and the hash, so ours is normally the one listed; the site's own torrent is
  downloaded only when the answer names another hash.
* The category is a slug the wiki states: ``films-film`` for a film, the family's ``films`` for the other film kinds,
  ``series`` for every series kind (the field takes a category's slug or a sub-category's). A disc image goes to a
  category whose slug the wiki does not state, and a ``VO`` release is refused too: ``vo`` is a slug the wiki lists, but
  it does not say whether it takes VO series, so none is sent there until the operator rules: ``category_unknown``. A
  disc is the wiki's ``COMPLETE.Bluray``, ``COMPLETE.UHD.Bluray`` or ``COMPLETE.DVD`` (a ``BDMV`` or ``ISO`` too);
  ``S01.COMPLETE`` is an ordinary series marker. A film or a series asks its TMDB association
  (``medium_unidentified``) and a series its episode marker (``kind_unsupported`` when the season is unknown).
* ``meta[work_title]`` is not sent: the library holds no title of the work, and a guess from the release's name would
  be wrong. The wiki says that without it the canonical name cannot be written and the release keeps the name of its
  ``.torrent``, which is the name we give it. What is sent is the report (``mediainfo``), the TMDB identity, the episode
  marker and the two facets no probe can read (the source, only when it is a word of the closed vocabulary, and the
  team the name ends with).
* No anonymity field exists on the API. draupnirr keeps no draft on its side, so this publisher is no ``DraftKeeper``;
  it renames nothing (``ReleaseNamer``). It is a ``HashAsker``: an unanswered sending is asked of
  ``GET /api/torrents/{infohash}``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import quote

from personalscraper.api._contracts import ApiError
from personalscraper.api.tracker._publish import (
    NotSent,
    Publication,
    PublicationRules,
    Published,
    Refused,
    Unanswered,
    clean_words,
)
from personalscraper.api.tracker._quality import after_title
from personalscraper.api.tracker.draupnirr import DRAUPNIRR_DESCRIPTOR
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.conf import ids
from personalscraper.core.event_bus import EventBus

__all__ = ["DRAUPNIRR_RULES", "DraupnirrPublisher"]

_UPLOAD_PATH: Final = "/api/upload"
_SHEET_PATH: Final = "/api/torrents/{ident}"
_DOWNLOAD_PATH: Final = "/api/torrents/{site_id}/download"
#: The announce route a torrent made to be uploaded carries (``docs/reference/draupnirr-api.md``, « Creating the
#: torrent »).
_ANNOUNCE_URL: Final = "https://draupnirr.xyz/announce/{passkey}"
#: The header the key travels in.
_KEY_HEADER: Final = "X-Api-Key"
#: A device token opens the API and never the announce.
_DEVICE_TOKEN_PREFIX: Final = "drp_"  # noqa: S105 — a prefix the site documents, not a secret
#: The transport's name: its breaker and its events are not the searches'.
_PROVIDER: Final = "draupnirr-upload"
_TIMEOUT_S: Final = 15

_MIB: Final = 1024**2
_GIB: Final = 1024**3

#: draupnirr's rules (``docs/reference/draupnirr-api.md``, « Upload »). The bounds are the wiki's « 10 Mo » and
#: « 512 Ko », taken as decimal multiples so that neither is ever exceeded. It states no piece size (« Automatique »):
#: the table is C411's, ours.
DRAUPNIRR_RULES: Final = PublicationRules(
    source_tag="DRAUPNIRR",
    piece_sizes=((_GIB, _MIB), (2 * _GIB, 2 * _MIB), (3 * _GIB, 4 * _MIB), (8 * _GIB, 8 * _MIB), (None, 16 * _MIB)),
    max_torrent_bytes=10_000_000,
    max_nfo_bytes=512_000,
    seeds_first=False,
    description_language="fr",
)

#: The slug the wiki states for each library kind: the one sub-category it names, and the families' slugs.
_FILM_SLUG: Final = "films-film"
_FILMS_FAMILY: Final = "films"
_SERIES_FAMILY: Final = "series"
_SLUGS: Final = {
    ids.MOVIES: _FILM_SLUG,
    ids.MOVIES_ANIMATION: _FILMS_FAMILY,
    ids.MOVIES_DOCUMENTARY: _FILMS_FAMILY,
    ids.STANDUP: _FILMS_FAMILY,
    ids.THEATER: _FILMS_FAMILY,
    **dict.fromkeys(ids.TV_CATEGORY_IDS, _SERIES_FAMILY),
}
#: The tokens of a release's name that say a disc image, which has a category of its own.
_DISC_MARKERS: Final = frozenset({"BDMV", "BDISO", "ISO", "DVDR", "DVD5", "DVD9"})
#: ``COMPLETE`` makes a disc only before one of the wiki's three disc sources (``COMPLETE.Bluray``,
#: ``COMPLETE.UHD.Bluray``, ``COMPLETE.DVD``): ``S01.COMPLETE`` is a finished series' marker.
_COMPLETE: Final = "COMPLETE"
_DISC_SOURCES: Final = frozenset({"BLURAY", "UHD", "DVD"})
#: A disc's own folder in a file's path.
_DISC_FOLDER: Final = re.compile(r"(?:^|[\\/])(?:BDMV|VIDEO_TS)(?:[\\/]|$)", re.IGNORECASE)
#: The source facet's closed vocabulary (wiki: Nomenclature › Films), by the source folded to its letters and digits.
_SOURCES: Final = {
    "bluray": "Bluray",
    "uhdbluray": "UHD.Bluray",
    "bdrip": "BDRip",
    "webdl": "WEB.DL",
    "webrip": "WEBRip",
    "web": "WEB",
    "hdtv": "HDTV",
    "dvdrip": "DVDRip",
    "hdlight": "HDLight",
}
_REMUXABLE: Final = frozenset({"Bluray", "UHD.Bluray"})
_GROUP: Final = re.compile(r"-([A-Za-z0-9]+)$")
_INFO_HASH: Final = re.compile(r"[0-9a-fA-F]{40}")
#: What a sheet's identifier is: the opaque public sqid, letters and digits, one path segment, never an integer.
_SQID: Final = re.compile(r"[A-Za-z0-9]{1,64}")
#: The ``status`` of a sheet a person can see on the site: published, or waiting for a moderator.
_LISTED: Final = frozenset({"approved", "pending"})
#: Where the words of a refusal are, first found first.
_WORD_KEYS: Final = ("error", "message")


def _decoded(body: str) -> Any:
    """Decode an answer's JSON, ``None`` when it is not JSON."""
    try:
        return json.loads(body)
    except ValueError:
        return None


def _identifier(value: Any) -> str | None:
    """Return a sheet's identifier, ``None`` when it is not a sqid: a number is never one."""
    return value if isinstance(value, str) and _SQID.fullmatch(value) else None


def _hash_of(value: Any) -> str | None:
    """Return an answer's info-hash in lower case, ``None`` when it is not 40 hexadecimal digits."""
    return value.lower() if isinstance(value, str) and _INFO_HASH.fullmatch(value) else None


def _published(body: str) -> Published:
    """Read what a 2xx says of the sheet: its ``id`` and its ``infohash``; what is not understood is ``None``."""
    answer = _decoded(body)
    if not isinstance(answer, dict):
        return Published()
    return Published(site_id=_identifier(answer.get("id")), info_hash=_hash_of(answer.get("infohash")))


def _words(body: str) -> str:
    """Return what a refusal says: its ``error``, else its ``message``, else its body."""
    answer = _decoded(body)
    if isinstance(answer, str) and answer:
        return answer
    if isinstance(answer, dict):
        for key in _WORD_KEYS:
            said = answer.get(key)
            if isinstance(said, str) and said:
                return said
    return body


def _text(data: bytes) -> str:
    """Read an NFO as text: UTF-8, else the DOS code page the scene's banners are drawn in."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp437", "replace")


class DraupnirrPublisher:
    """Publish a torrent on draupnirr, in the account's name.

    A ``TorrentPublisher``, a ``CategoryNamer`` and a ``HashAsker``. It holds no search client and retries nothing.
    """

    def __init__(self, *, api_key: str | None, event_bus: EventBus) -> None:
        """Keep the key; a transport is built only when there is one.

        Args:
            api_key: ``DRAUPNIRR_API_KEY``, ``None`` when the environment has none.
            event_bus: Event bus of the HTTP transport.
        """
        self._api_key = api_key
        self._transport = HttpTransport(self.policy(api_key), event_bus=event_bus) if api_key else None

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, event_bus: EventBus) -> DraupnirrPublisher:
        """Build the publisher from the environment.

        Args:
            env: Secret source.
            event_bus: Event bus of the HTTP transport.

        Returns:
            The publisher, which says ``upload_key_missing`` when the key is absent.
        """
        return cls(api_key=env.get("DRAUPNIRR_API_KEY") or None, event_bus=event_bus)

    @staticmethod
    def policy(api_key: str) -> TransportPolicy:
        """Build the upload's transport policy: the key as a header of the session, one attempt per request.

        The session carries ``X-Api-Key``, so that a download of the site's own torrent, which sends the session's
        headers and no other, is authenticated as the calls that name the header are.

        Args:
            api_key: The account's passkey.

        Returns:
            The policy.
        """
        return TransportPolicy(
            provider_name=_PROVIDER,
            base_url=DRAUPNIRR_DESCRIPTOR.base_url,
            auth=ApiKeyAuth(api_key, param=_KEY_HEADER, location="header"),
            timeout_seconds=_TIMEOUT_S,
            retry=RetryPolicy(max_attempts=1),
            rate_limit=RateLimitPolicy(requests_per_second=0.5),
        )

    @property
    def rules(self) -> PublicationRules:
        """Return what draupnirr asks of a torrent."""
        return DRAUPNIRR_RULES

    def announce_url(self) -> str:
        """Return the announce URL of a torrent made to be uploaded, passkey included.

        Raises:
            ValueError: The environment has no key, or holds a device token, which opens no announce.
        """
        if not self._api_key:
            raise ValueError("DRAUPNIRR_API_KEY is not set")
        if self._api_key.startswith(_DEVICE_TOKEN_PREFIX):
            raise ValueError("DRAUPNIRR_API_KEY is a device token: it opens no announce")
        return _ANNOUNCE_URL.format(passkey=quote(self._api_key, safe=""))

    def category_words(self, category: str) -> str | None:
        """Return the slug a library category is sent as.

        Args:
            category: The library's category id.

        Returns:
            The slug, ``None`` when the wiki states none for it.
        """
        return _SLUGS.get(category)

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Return the issues draupnirr adds for a sheet.

        Every rule is this publisher's own, read from the wiki: the site is asked nothing.

        Args:
            publication: The sheet's content; its torrent is not read.
            read_rules: Unused: there is no rule to read from the site.

        Returns:
            The issue codes, empty when it can be sent.
        """
        return self._issues(publication)

    def send(self, publication: Publication) -> Published:
        """Send the publication once.

        Args:
            publication: Everything sent, the torrent included.

        Returns:
            The sheet's opaque id and the hash the site gives, each when the answer says it.

        Raises:
            ValueError: The torrent is not built.
            Refused: draupnirr answered 4xx, a duplicate and a rate limit included.
            NotSent: Nothing left.
            Unanswered: No usable answer came back, a 3xx or a 5xx included.
        """
        if publication.torrent is None:
            raise ValueError("the torrent is not built")
        issues = self._issues(publication)
        if issues or self._transport is None:
            raise NotSent(f"{_PROVIDER}: {', '.join(issues)}")
        answer = self._transport.post_form_once(
            _UPLOAD_PATH, self._fields(publication), self._files(publication), header=_KEY_HEADER, prefix=""
        )
        if 200 <= answer.status < 300:
            return _published(answer.body)
        if 400 <= answer.status < 500:
            raise Refused(clean_words(_words(answer.body), (self._api_key or "",)))
        raise Unanswered(f"{_PROVIDER}: status {answer.status}")

    def ask_by_hash(self, info_hash: str) -> Published | None:
        """Ask draupnirr whether it lists a torrent, by its hash: ``GET /api/torrents/{infohash}``.

        Args:
            info_hash: The 40 hexadecimal digits of the hash, in either case.

        Returns:
            The sheet's id and the hash asked when the site lists it, approved or awaiting a moderator; ``None``
            when it says it knows none (404).

        Raises:
            ValueError: The value is not an info-hash, or the answer is not understood.
            NotSent: There is no key.
            ApiError: The site refused the key, was busy or failed.
        """
        if not _INFO_HASH.fullmatch(info_hash):
            raise ValueError("an info-hash is 40 hexadecimal digits")
        if self._transport is None:
            raise NotSent(f"{_PROVIDER}: upload_key_missing")
        asked = info_hash.lower()
        try:
            answer = self._transport.get_json_with_header_key(
                _SHEET_PATH.format(ident=asked), header=_KEY_HEADER, prefix=""
            )
        except ApiError as exc:
            if exc.http_status == 404:
                return None
            raise
        except ValueError:
            answer = None
        site_id = _identifier(answer.get("id")) if isinstance(answer, dict) else None
        if site_id is None or answer.get("status") not in _LISTED:
            raise ValueError(f"{_PROVIDER}: the answer to the question by hash is not understood")
        return Published(site_id=site_id, info_hash=asked)

    def fetch(self, published: Published) -> bytes:
        """Download draupnirr's own ``.torrent`` of a sheet, as its uploader may.

        Args:
            published: The answer that named the sheet.

        Returns:
            The file, as the site serves it.

        Raises:
            NotImplementedError: The answer gave no id: there is no torrent of the site's to download, so the engine
                keeps ours.
            ValueError: The id is not one path segment.
            NotSent: There is no key.
            ApiError: The site refused (a quarantined release, a ratio under the floor), failed, or redirected: a
                redirect is never followed, since the key is in the request.
        """
        site_id = published.site_id
        if site_id is None:
            raise NotImplementedError("the answer gave no id: there is no torrent of the site's to download")
        if _identifier(site_id) != site_id:
            raise ValueError("the site's id of the sheet is not one path segment")
        if self._transport is None:
            raise NotSent(f"{_PROVIDER}: upload_key_missing")
        # The key travels as this request's own header, which the transport never lets a redirect carry elsewhere.
        return self._transport.get_bytes(
            _DOWNLOAD_PATH.format(site_id=site_id), max_bytes=DRAUPNIRR_RULES.max_torrent_bytes, header=_KEY_HEADER
        )

    def _issues(self, publication: Publication) -> tuple[str, ...]:
        """Return what stops a publication before draupnirr is asked anything."""
        found = {
            "category_unknown": self._slug(publication) is None,
            # The wiki makes the TMDB association mandatory on a film and a series.
            "medium_unidentified": publication.tmdb_id is None,
            # The episode marker is the one thing no probe guesses of a series; a programme named by its date has none.
            "kind_unsupported": publication.category in ids.TV_CATEGORY_IDS and publication.season is None,
            # A device token opens no announce, so no torrent made with it could be seeded.
            "upload_key_missing": not self._api_key or self._api_key.startswith(_DEVICE_TOKEN_PREFIX),
        }
        return tuple(code for code, present in found.items() if present)

    @staticmethod
    def _slug(publication: Publication) -> str | None:
        """Return the category slug of a publication, ``None`` when the wiki states none for it.

        A disc image has a category of its own (« Disques complets ») and so does a VO release: their slugs are not
        stated, so none is guessed.

        Args:
            publication: The sheet's content.

        Returns:
            The slug, ``None`` for a kind the site has none for, a disc image or a VO release.
        """
        slug = _SLUGS.get(publication.category)
        if slug is None or publication.language.upper() == "VO":
            return None
        tokens = [token.upper() for token in re.split(r"[\W_]+", after_title(publication.title)) if token]
        if set(tokens) & _DISC_MARKERS:
            return None
        if any(first == _COMPLETE and then in _DISC_SOURCES for first, then in zip(tokens, tokens[1:], strict=False)):
            return None
        if any(_DISC_FOLDER.search(name) or name.lower().endswith(".iso") for name, _size in publication.files):
            return None
        return slug

    def _fields(self, publication: Publication) -> dict[str, str]:
        """Return the form's text parts: only what the wiki names, and only what the sheet holds."""
        series = publication.category in ids.TV_CATEGORY_IDS
        fields = {
            "category": str(self._slug(publication)),
            "description": publication.description,
            "description_format": "bbcode",
            "meta[tmdb_id]": str(publication.tmdb_id),
            "meta[tmdb_type]": "tv" if series else "movie",
        }
        if publication.mediainfo:
            fields["mediainfo"] = publication.mediainfo
        if publication.poster_url:
            fields["meta[poster_url]"] = publication.poster_url
        if series and publication.season is not None:
            marker = f"S{publication.season:02d}"
            fields["meta[episode]"] = marker if publication.episode is None else f"{marker}E{publication.episode:02d}"
        source = self._source(publication)
        if source:
            fields["meta[facets][source]"] = source
        group = _GROUP.search(publication.title)
        if group:
            fields["meta[facets][group]"] = group.group(1)
        return fields

    @staticmethod
    def _files(publication: Publication) -> dict[str, tuple[str, bytes, str]]:
        """Return the form's file parts: the torrent, and the release's own NFO when it has one.

        The NFO is optional on a film and a series, where the site's bot writes one: the report the sheet makes the
        NFO when the release has none goes in its own field, and an NFO past the bound is left out.

        Args:
            publication: The sheet's content, its torrent built.

        Returns:
            The file parts by field name.
        """
        assert publication.torrent is not None  # noqa: S101 — send() refuses a publication without one
        files = {"torrent": (f"{publication.title}.torrent", publication.torrent, "application/x-bittorrent")}
        nfo = _text(publication.nfo)
        if (
            nfo.strip()
            and nfo.strip() != publication.mediainfo.strip()
            and len(publication.nfo) <= DRAUPNIRR_RULES.max_nfo_bytes
        ):
            files["nfo"] = ("release.nfo", publication.nfo, "text/plain")
        return files

    @staticmethod
    def _source(publication: Publication) -> str | None:
        """Return the source facet when the release's source is a word of the closed vocabulary.

        Args:
            publication: The sheet's content.

        Returns:
            The vocabulary's word (a remux of a Blu-ray is ``Bluray.Remux``), ``None`` when the source is none of them.
        """
        word = _SOURCES.get(re.sub(r"[^a-z0-9]", "", publication.source.lower()))
        if word in _REMUXABLE and "REMUX" in {t.upper() for t in re.split(r"[\W_]+", after_title(publication.title))}:
            return "Bluray.Remux"
        return word
