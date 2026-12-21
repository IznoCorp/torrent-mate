"""digitalcore's publisher: its rules, its request and what each of its answers means.

Built from the FAQ's « Api » section and from the upload page's own public front-end code, as
``docs/reference/digitalcore-api.md`` (« Upload ») holds them; no upload was ever captured, so an answer that is
not understood is never taken for a refusal. What the site serves only to a signed-in account (its rules, its
upload policy) is unread, and none of it is guessed here.

* The key is the account's one API key (``DIGITALCORE_API_KEY``, no scope separates reading from writing), sent as
  ``X-API-KEY`` on a transport of its own: nothing is retried, no breaker is shared with the searches, and no
  tracker health is written whatever the answer. The only guard is ``accepts_uploads``, off in the example.
* The site rewrites the torrent it takes (``announce``, ``source``, ``private``), so its hash is never ours and the
  answer gives none: the site's own torrent is always downloaded (``fetch``) by the id the answer gives.
* The category is the site's id for the kind, the line count and whether it is a whole season. A disc or a remux,
  which the captures show in two classes, has none: ``category_unknown``.
* The site's film id is read from ``/api/v1/moviedata/imdb/{tt}`` just before the sending, as the page does; a medium
  with no IMDb id is ``medium_unidentified``, since the site asks that link of a movie and a series.
* One text box, ``nfo``, takes the description in BBCode and the release's NFO in ``[nfo]``; the main video's report
  has its own field. No title, language or screenshot is sent: the page sends no title, the language tags are the
  site's free text, and the screenshots go to an image host this repository does not use.
* digitalcore keeps no draft on its side and answers no question by hash, so this publisher is neither a
  ``DraftKeeper`` nor a ``HashAsker``; it renames nothing (``ReleaseNamer``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Final

from personalscraper.api._activation import resolve_optional_secret
from personalscraper.api.tracker._publish import (
    NotSent,
    Publication,
    PublicationRules,
    Published,
    Refused,
    RulesUnread,
    Unanswered,
    clean_words,
)
from personalscraper.api.tracker._quality import after_title
from personalscraper.api.tracker.digitalcore import DIGITALCORE_BASE_URL, DIGITALCORE_DOWNLOAD_PATH
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.conf import ids
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["DIGITALCORE_RULES", "DigitalCorePublisher"]

log = get_logger("api.tracker.digitalcore_publish")

_UPLOAD_PATH: Final = "/api/v1/torrents/upload"
_FILM_PATH: Final = "/api/v1/moviedata/imdb/{imdb_id}"
#: The announce route the site's own profile page builds, on the host its public configuration names.
_ANNOUNCE_URL: Final = "https://tracker.digitalcore.club/announce/{passkey}"
#: The header the key travels in.
_KEY_HEADER: Final = "X-API-KEY"
#: The transport's name: its breaker and its events are not the searches'.
_PROVIDER: Final = "digitalcore-upload"
_TIMEOUT_S: Final = 15

_MIB: Final = 1024**2
_GIB: Final = 1024**3

#: digitalcore's rules (``docs/reference/digitalcore-api.md``, « Upload »). The site states neither a piece size nor
#: a bound for the torrent or the NFO to a reader who is not signed in: the table is C411's, the torrent's bound is
#: its 10 MB and the NFO's the 3 MB no text report exceeds, all ours. The tag only makes our hash differ from the
#: origin's: the site rewrites ``source`` and the hash with it.
DIGITALCORE_RULES: Final = PublicationRules(
    source_tag="DIGITALCORE",
    piece_sizes=((_GIB, _MIB), (2 * _GIB, 2 * _MIB), (3 * _GIB, 4 * _MIB), (8 * _GIB, 8 * _MIB), (None, 16 * _MIB)),
    max_torrent_bytes=10_000_000,
    max_nfo_bytes=3_000_000,
    seeds_first=False,
    description_language="en",
)

#: The site's classes by line count, for a film and for an episode (``docs/reference/digitalcore-api.md``,
#: « Categories »); ``None`` is the SD class.
_MOVIE_CLASSES: Final = {"2160p": 4, "1080p": 6, "720p": 5, None: 2}
_EPISODE_CLASSES: Final = {"2160p": 13, "1080p": 9, "720p": 8, None: 10}
#: Where every whole season sits in the TV capture: « PACKS ».
_SEASON_PACKS: Final = 12
#: The tokens of a release the captures show in more than one class: discs and remuxes.
_DISC_MARKERS: Final = frozenset({"COMPLETE", "REMUX", "BDMV", "BDISO", "ISO", "DVDR", "DVD5", "DVD9"})
_GROUPS: Final = {
    **dict.fromkeys(ids.MOVIE_CATEGORY_IDS, "Movies"),
    **dict.fromkeys(ids.TV_CATEGORY_IDS, "TV"),
}
#: The line counts a name may say, as the sheet reads them, folded to the class's key.
_LINE_COUNTS: Final = {"2160p": "2160p", "4k": "2160p", "uhd": "2160p", "1080p": "1080p", "720p": "720p", "480p": None}
_IMDB_ID: Final = re.compile(r"tt\d{6,10}")
#: What a sheet's identifier is: digits, as the download path takes it.
_SITE_ID: Final = re.compile(r"[0-9]{1,12}")
_NFO_CLOSE: Final = re.compile(r"\[/nfo\]", re.IGNORECASE)
#: Where the words of a refusal are, when ``error`` is not the duplicate's code, first found first.
_WORD_KEYS: Final = ("error", "message")


def _decoded(body: str) -> Any:
    """Decode an answer's JSON, ``None`` when it is not JSON."""
    try:
        return json.loads(body)
    except ValueError:
        return None


def _identifier(value: Any) -> str | None:
    """Return a sheet's identifier as the digits of its path, ``None`` when it is not a positive number."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    text = str(value)
    return text if _SITE_ID.fullmatch(text) and int(text) > 0 else None


def _published(body: str) -> Published:
    """Read what a 2xx says of the sheet: the ``id`` of its object. The site's answer holds no hash."""
    answer = _decoded(body)
    return Published(site_id=_identifier(answer.get("id")) if isinstance(answer, dict) else None)


def _words(body: str) -> str:
    """Return what a refusal says: the duplicate's sentence, else its string, ``error``, ``message`` or body."""
    answer = _decoded(body)
    if isinstance(answer, str) and answer:
        return answer
    if isinstance(answer, dict):
        said = answer.get("error")
        if said == "Duplicate":
            name = str(answer.get("torrent_name") or "").replace("_", " ").strip()
            where = f" (torrent {answer['torrent_id']})" if answer.get("torrent_id") not in (None, "") else ""
            return f"Duplicate: {name}{where}" if name else f"Duplicate{where}"
        for key in _WORD_KEYS:
            said = answer.get(key)
            if isinstance(said, str) and said:
                return said
        data = answer.get("data")
        if isinstance(data, dict) and isinstance(data.get("message"), str) and data["message"]:
            return str(data["message"])
    return body


def _text(data: bytes) -> str:
    """Read an NFO as text: UTF-8, else the DOS code page the scene's banners are drawn in."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp437", "replace")


class DigitalCorePublisher:
    """Publish a torrent on digitalcore, in the account's name.

    A ``TorrentPublisher`` and a ``CategoryNamer``. It holds no search client and retries nothing.
    """

    def __init__(self, *, api_key: str | None, passkey: str | None, event_bus: EventBus) -> None:
        """Keep the two secrets; a transport is built only when there is a key.

        Args:
            api_key: ``DIGITALCORE_API_KEY``, ``None`` when the environment has none.
            passkey: ``DIGITALCORE_PASSKEY``, ``None`` when the environment has none.
            event_bus: Event bus of the HTTP transport.
        """
        self._api_key = api_key
        self._passkey = passkey
        self._transport = HttpTransport(self.policy(api_key), event_bus=event_bus) if api_key else None

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, event_bus: EventBus) -> DigitalCorePublisher:
        """Build the publisher from the environment.

        Args:
            env: Secret source.
            event_bus: Event bus of the HTTP transport.

        Returns:
            The publisher, which says ``upload_key_missing`` when a secret is absent.
        """
        secrets = resolve_optional_secret("digitalcore", env)
        return cls(
            api_key=env.get("DIGITALCORE_API_KEY") or None,
            passkey=secrets["DIGITALCORE_PASSKEY"],
            event_bus=event_bus,
        )

    @staticmethod
    def policy(api_key: str) -> TransportPolicy:
        """Build the upload's transport policy: the key as a header of the session, one attempt per request.

        The session carries ``X-API-KEY``, so that a download of the site's own torrent, which sends the session's
        headers and no other, is authenticated as the calls that name the header are.

        Args:
            api_key: The account's API key.

        Returns:
            The policy.
        """
        return TransportPolicy(
            provider_name=_PROVIDER,
            base_url=DIGITALCORE_BASE_URL,
            auth=ApiKeyAuth(api_key, param=_KEY_HEADER, location="header"),
            timeout_seconds=_TIMEOUT_S,
            retry=RetryPolicy(max_attempts=1),
            rate_limit=RateLimitPolicy(requests_per_second=0.5),
        )

    @property
    def rules(self) -> PublicationRules:
        """Return what digitalcore asks of a torrent."""
        return DIGITALCORE_RULES

    def announce_url(self) -> str:
        """Return the announce URL of a torrent made to be uploaded, passkey included.

        Raises:
            ValueError: The environment has no passkey.
        """
        if not self._passkey:
            raise ValueError("DIGITALCORE_PASSKEY is not set")
        return _ANNOUNCE_URL.format(passkey=self._passkey)

    def category_words(self, category: str) -> str | None:
        """Return the group of the site a library category is sent to: its class follows the line count.

        Args:
            category: The library's category id.

        Returns:
            ``Movies`` or ``TV``, ``None`` when the site has no class for it.
        """
        return _GROUPS.get(category)

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Return the issues digitalcore adds for a sheet.

        The film's id is read last, and only when neither the caller nor this publisher already holds something
        against the sheet.

        Args:
            publication: The sheet's content; its torrent is not read.
            read_rules: ``False`` when the sheet is already blocked: digitalcore is then asked nothing.

        Returns:
            The issue codes, empty when it can be sent.
        """
        issues = self._issues(publication)
        if read_rules and not issues:
            try:
                self._film_id(publication)
            except RulesUnread:
                issues = ("rules_unread",)
        return issues

    def send(self, publication: Publication) -> Published:
        """Read the site's film id, then send the publication once.

        Args:
            publication: Everything sent, the torrent included.

        Returns:
            The site's identifier when its answer gives one; no hash, since the site rewrites the torrent.

        Raises:
            ValueError: The torrent is not built.
            Refused: digitalcore answered 4xx, a duplicate included.
            RulesUnread: The film's id could not be read; nothing was sent.
            NotSent: Nothing left.
            Unanswered: No usable answer came back, a 3xx or a 5xx included.
        """
        if publication.torrent is None:
            raise ValueError("the torrent is not built")
        issues = self._issues(publication)
        if issues or self._transport is None:
            raise NotSent(f"{_PROVIDER}: {', '.join(issues)}")
        fields = {
            "category": str(self._category_id(publication)),
            "anonymousUpload": "false",
            "imdbId": self._film_id(publication),
            "nfo": self._nfo(publication),
            **({"mediainfo": publication.mediainfo} if publication.mediainfo else {}),
            **({"firstpic": publication.poster_url} if publication.poster_url else {}),
        }
        files = {"file": (f"{publication.title}.torrent", publication.torrent, "application/x-bittorrent")}
        answer = self._transport.post_form_once(_UPLOAD_PATH, fields, files, header=_KEY_HEADER, prefix="")
        if 200 <= answer.status < 300:
            return _published(answer.body)
        if 400 <= answer.status < 500:
            secrets = (self._api_key or "", self._passkey or "")
            raise Refused(clean_words(_words(answer.body), secrets))
        raise Unanswered(f"{_PROVIDER}: status {answer.status}")

    def fetch(self, published: Published) -> bytes:
        """Download digitalcore's own ``.torrent`` of a sheet: the one it rewrote, which is never ours.

        Args:
            published: The answer that named the sheet.

        Returns:
            The file, as digitalcore serves it.

        Raises:
            NotImplementedError: The answer gave no id: there is no torrent of the site's to take, so the engine
                keeps ours (DESIGN § 2.6 row 2, the pair ends active with no site id).
            ValueError: The id is not a number.
            NotSent: There is no key.
            ApiError: digitalcore refused the key or failed.
        """
        site_id = published.site_id
        if site_id is None:
            raise NotImplementedError("the answer gave no id: there is no torrent of the site's to download")
        if _identifier(site_id) != site_id:
            raise ValueError("the site's id of the sheet is not a number")
        if self._transport is None:
            raise NotSent(f"{_PROVIDER}: upload_key_missing")
        return self._transport.get_bytes(
            DIGITALCORE_DOWNLOAD_PATH.format(id=site_id), max_bytes=DIGITALCORE_RULES.max_torrent_bytes
        )

    def _issues(self, publication: Publication) -> tuple[str, ...]:
        """Return what stops a publication before digitalcore is asked anything."""
        found = {
            "category_unknown": self._class_of(publication) is None,
            "medium_unidentified": not _IMDB_ID.fullmatch(publication.imdb_id or ""),
            # The passkey too: without it no torrent can be announced.
            "upload_key_missing": not (self._api_key and self._passkey),
        }
        return tuple(code for code, present in found.items() if present)

    @staticmethod
    def _class_of(publication: Publication) -> int | None:
        """Return the site's category id for a publication, ``None`` when no class is read for it.

        A release in two classes in the captures (a disc, a remux), or one whose line count is neither a
        known one nor an SD source's, has none.

        Args:
            publication: The sheet's content.

        Returns:
            The id of § Categories, ``None`` for a release whose class is not read.
        """
        series = publication.category in ids.TV_CATEGORY_IDS
        if publication.category not in ids.MOVIE_CATEGORY_IDS and not series:
            return None
        if {token.upper() for token in re.split(r"[\W_]+", after_title(publication.title)) if token} & _DISC_MARKERS:
            return None
        resolution = (publication.resolution or "").lower()
        if resolution in _LINE_COUNTS:
            line_count = _LINE_COUNTS[resolution]
        elif not resolution and publication.source.lower().startswith("dvd") and publication.source.upper() != "DVDR":
            line_count = None  # a DVD rip names no line count: it is SD
        else:
            return None
        if series and publication.season is not None and publication.episode is None:
            return _SEASON_PACKS
        return (_EPISODE_CLASSES if series else _MOVIE_CLASSES)[line_count]

    def _category_id(self, publication: Publication) -> int:
        """Return the site's category id of a publication whose class is read."""
        category = self._class_of(publication)
        assert category is not None  # noqa: S101 — category_unknown stops a publication without one
        return category

    def _film_id(self, publication: Publication) -> str:
        """Read the site's film id of the publication's IMDb id, as the upload page does.

        The page takes ``id`` of the film data, else its ``internalId``, else the ``tt…`` it looked up.

        Args:
            publication: A publication whose IMDb id is valid.

        Returns:
            The value of the upload's ``imdbId``.

        Raises:
            RulesUnread: The film data could not be read, or holds none of those.
        """
        transport = self._transport
        assert transport is not None  # noqa: S101 — upload_key_missing stops a publisher without one
        imdb_id = str(publication.imdb_id)
        path = _FILM_PATH.format(imdb_id=imdb_id)
        try:
            data = transport.get_json_with_header_key(path, header=_KEY_HEADER, prefix="")
            if not isinstance(data, dict):
                raise ValueError("the film data is not an object")
            identifier = next(
                (
                    str(value)
                    for value in (data.get("id"), data.get("internalId"))
                    if isinstance(value, (int, str)) and not isinstance(value, bool) and value not in (0, "")
                ),
                imdb_id if data.get("imdbid") else None,
            )
            if identifier is None:
                raise ValueError("the film data holds no id")
        except Exception as exc:  # noqa: BLE001 — whatever went wrong, the rules are not read
            log.warning("api.tracker.digitalcore_publish.rules_unread", path="moviedata", error=type(exc).__name__)
        else:
            return identifier
        # Raised outside the handler, so that no ``__context__`` keeps the request and its key.
        raise RulesUnread(f"{_PROVIDER}: film data unread")

    @staticmethod
    def _nfo(publication: Publication) -> str:
        """Return the page's one text box: the description, then the release's own NFO in ``[nfo]``.

        The sheet makes the main video's report the NFO when the release has none: the report goes in its own
        field, so it is not given twice here.

        Args:
            publication: The sheet's content.

        Returns:
            The BBCode, the NFO's closing tag defused so that it cannot end the block early.
        """
        nfo = _text(publication.nfo).strip("\r\n")
        if not nfo.strip() or nfo.strip() == publication.mediainfo.strip():
            return publication.description
        return f"{publication.description}\n\n[nfo]{_NFO_CLOSE.sub('[/ nfo]', nfo)}[/nfo]"
