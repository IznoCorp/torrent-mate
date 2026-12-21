"""v3x's publisher: its rules, its request and what each of its answers means.

Built from v3x's public wiki, as ``docs/reference/v3x-api.md`` (« Upload ») holds it; no upload was ever
captured, so an answer that is not understood is never taken for a refusal.

* The key is the upload's own (``V3X_UPLOAD_API_KEY``, scope ``upload``), sent as ``Authorization: Bearer`` on a
  transport of its own: the write scopes refuse a query parameter, nothing is retried, no breaker is shared with
  the searches, and no tracker health is written whatever the answer.
* The sub-category is an id of ``GET /api/categories``, found by its name just before the sending. The wiki names
  three (the film, series and documentary ones); a library category it does not say is an issue, and a tree that
  cannot be read, or that does not hold exactly that name, sends nothing.
* The torrent leaves with the declaration of the right to share it (``rightsDeclared``), the medium's TMDB or IMDb
  link (``tmdbUrl``, which the wiki says takes either), and an NFO that holds a real MediaInfo dump: the release's own
  NFO has the main video's report appended when it holds none. A film or a series is asked a link: a medium the
  library holds no TMDB or IMDb id of is the ``medium_unidentified`` issue, and ``noTmdb`` is never sent.
* v3x never renames a release, so this publisher is no ``ReleaseNamer``; its drafts' body and answers are unread,
  so it is no ``DraftKeeper``. It is a ``HashAsker``: an unanswered sending is asked of ``/api/torrents/exists``.
"""

from __future__ import annotations

import json
import re
import unicodedata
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
from personalscraper.api.tracker.v3x import V3X_BASE_URL
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.conf import ids
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["V3X_RULES", "V3xPublisher"]

log = get_logger("api.tracker.v3x_publish")

_UPLOAD_PATH: Final = "/api/torrents"
_TREE_PATH: Final = "/api/categories"
_EXISTS_PATH: Final = "/api/torrents/exists?infohash={info_hash}"
_DOWNLOAD_PATH: Final = "/torrents/{site_id}/download"
#: The announce route a torrent made to be uploaded carries (``docs/reference/v3x-api.md``, « Hosts »).
_ANNOUNCE_URL: Final = "https://announce.v3x.club/announce/{passkey}"
#: The transport's name: its breaker and its events are not the searches'.
_PROVIDER: Final = "v3x-upload"
_TIMEOUT_S: Final = 15

_MIB: Final = 1024**2
_GIB: Final = 1024**3

#: v3x's rules (``docs/reference/v3x-api.md``, « Upload »). The wiki states neither a piece size nor an NFO bound:
#: the table is C411's, and the NFO's bound is the 3 MB no text report exceeds, both ours.
V3X_RULES: Final = PublicationRules(
    source_tag="V3X",
    piece_sizes=((_GIB, _MIB), (2 * _GIB, 2 * _MIB), (3 * _GIB, 4 * _MIB), (8 * _GIB, 8 * _MIB), (None, 16 * _MIB)),
    max_torrent_bytes=32 * _MIB,
    max_nfo_bytes=3_000_000,
    seeds_first=False,
    description_language="fr",
)

#: The sub-category's name, as the wiki says it, for each library category it covers.
_FILM: Final = "Film"
_SERIES: Final = "Série TV"  # french-ok: the tracker's own sub-category name, matched against its API
_DOCUMENTARY: Final = "Documentaire"
_SUBCATEGORY_NAMES: Final = {
    ids.MOVIES: _FILM,
    ids.MOVIES_ANIMATION: _FILM,
    ids.MOVIES_DOCUMENTARY: _DOCUMENTARY,
    ids.TV_SHOWS: _SERIES,
    ids.TV_SHOWS_ANIMATION: _SERIES,
    ids.ANIME: _SERIES,
}
#: What the answer's ``error`` code is followed by when the answer gives it: the detail that says what was refused.
_DETAIL_KEYS: Final = ("name", "mark", "where", "file", "field")
#: Where the words of a refusal are, when ``error`` is not a code.
_WORD_KEYS: Final = ("error", "message", "statusMessage")
#: The ``status`` of a sheet a person can see on the site: published, or waiting for its review.
_LISTED: Final = frozenset({"active", "pending_review"})
_INFO_HASH: Final = re.compile(r"[0-9a-fA-F]{40}")
#: What a sheet's identifier may be: one path segment, nothing that reaches another path.
_SITE_ID: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")
#: The sections of a MediaInfo text dump: a ``General`` block, then a ``Video`` or ``Audio`` one.
_REPORT_GENERAL: Final = re.compile(r"^General\s*$", re.MULTILINE)
_REPORT_STREAM: Final = re.compile(r"^(?:Video|Audio)(?: #\d+)?\s*$", re.MULTILINE)


def _fold(text: str) -> str:
    """Return a name as compared: one Unicode form, trimmed, case-folded."""
    return unicodedata.normalize("NFC", text).strip().casefold()


def _decoded(body: str) -> Any:
    """Decode an answer's JSON, ``None`` when it is not JSON."""
    try:
        return json.loads(body)
    except ValueError:
        return None


def _identifier(value: Any) -> str | None:
    """Return a sheet's identifier as text, ``None`` when it is neither a number nor a non-empty string."""
    if isinstance(value, (int, str)) and not isinstance(value, bool) and value != "":
        return str(value)
    return None


def _published(body: str) -> Published:
    """Read what a 2xx says of the sheet: its ``id`` and its ``infoHash``; what is not understood is ``None``."""
    answer = _decoded(body)
    if not isinstance(answer, dict):
        return Published()
    info_hash = answer.get("infoHash")
    valid = isinstance(info_hash, str) and _INFO_HASH.fullmatch(info_hash) is not None
    return Published(
        site_id=_identifier(answer.get("id")),
        info_hash=info_hash.lower() if isinstance(info_hash, str) and valid else None,
    )


def _words(body: str) -> str:
    """Return what a refusal says: its error code with the detail it gives, else its message, else its body."""
    answer = _decoded(body)
    if isinstance(answer, dict):
        for key in _WORD_KEYS:
            said = answer.get(key)
            if isinstance(said, str) and said:
                details = [str(answer[one]) for one in _DETAIL_KEYS if isinstance(answer.get(one), str) and answer[one]]
                return f"{said}: {' '.join(details)}" if key == "error" and details else said
    return body


def _holds_a_report(text: str) -> bool:
    """Whether an NFO already holds a MediaInfo text dump: a ``General`` section and a stream's after it."""
    general = _REPORT_GENERAL.search(text)
    return general is not None and _REPORT_STREAM.search(text, general.end()) is not None


def _text(data: bytes) -> str:
    """Read an NFO as text: UTF-8, else the DOS code page the scene's banners are drawn in."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp437", "replace")


class V3xPublisher:
    """Publish a torrent on v3x, in the account's name.

    A ``TorrentPublisher`` and a ``HashAsker``. It holds no search client and retries nothing.
    """

    def __init__(self, *, upload_key: str | None, passkey: str | None, event_bus: EventBus) -> None:
        """Keep the two secrets; a transport is built only when there is an upload key.

        Args:
            upload_key: ``V3X_UPLOAD_API_KEY``, ``None`` when the environment has none.
            passkey: ``V3X_PASSKEY``, ``None`` when the environment has none.
            event_bus: Event bus of the HTTP transport.
        """
        self._upload_key = upload_key
        self._passkey = passkey
        self._transport = HttpTransport(self.policy(upload_key), event_bus=event_bus) if upload_key else None

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, event_bus: EventBus) -> V3xPublisher:
        """Build the publisher from the environment's optional secrets.

        Args:
            env: Secret source.
            event_bus: Event bus of the HTTP transport.

        Returns:
            The publisher, which says ``upload_key_missing`` when a secret is absent.
        """
        secrets = resolve_optional_secret("v3x", env)
        return cls(upload_key=secrets["V3X_UPLOAD_API_KEY"], passkey=secrets["V3X_PASSKEY"], event_bus=event_bus)

    @staticmethod
    def policy(upload_key: str) -> TransportPolicy:
        """Build the upload's transport policy: the key as a Bearer header, one attempt per request.

        The session carries ``Authorization: Bearer <key>`` whole, so that a download of the site's own torrent,
        which sends the session's headers and no other, is authenticated as the calls that name the header are.

        Args:
            upload_key: The upload key.

        Returns:
            The policy.
        """
        return TransportPolicy(
            provider_name=_PROVIDER,
            base_url=V3X_BASE_URL,
            auth=ApiKeyAuth(f"Bearer {upload_key}", param="Authorization", location="header"),
            timeout_seconds=_TIMEOUT_S,
            retry=RetryPolicy(max_attempts=1),
            rate_limit=RateLimitPolicy(requests_per_second=0.5),
        )

    @property
    def rules(self) -> PublicationRules:
        """Return what v3x asks of a torrent."""
        return V3X_RULES

    def announce_url(self) -> str:
        """Return the announce URL of a torrent made to be uploaded, passkey included.

        Raises:
            ValueError: The environment has no passkey.
        """
        if not self._passkey:
            raise ValueError("V3X_PASSKEY is not set")
        return _ANNOUNCE_URL.format(passkey=self._passkey)

    def category_words(self, category: str) -> str | None:
        """Return the sub-category a library category is sent as, as v3x names it.

        Args:
            category: The library's category id.

        Returns:
            The sub-category's name, ``None`` when the wiki names none for it.
        """
        return _SUBCATEGORY_NAMES.get(category)

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Return the issues v3x adds for a sheet.

        The category tree is read last, and only when neither the caller nor this publisher already holds
        something against the sheet.

        Args:
            publication: The sheet's content; its torrent is not read.
            read_rules: ``False`` when the sheet is already blocked: v3x is then asked nothing.

        Returns:
            The issue codes, empty when it can be sent.
        """
        issues = self._issues(publication)
        if read_rules and not issues:
            try:
                self._category_id(publication)
            except RulesUnread:
                issues = ("rules_unread",)
        return issues

    def send(self, publication: Publication) -> Published:
        """Read the sub-category's id, then send the publication once.

        Args:
            publication: Everything sent, the torrent included.

        Returns:
            The site's identifier and the hash it gives, each when the answer says it.

        Raises:
            ValueError: The torrent is not built.
            Refused: v3x answered 4xx, a duplicate and a full review quota included.
            RulesUnread: The category tree could not be read; nothing was sent.
            NotSent: Nothing left.
            Unanswered: No usable answer came back, a 3xx or a 5xx included.
        """
        if publication.torrent is None:
            raise ValueError("the torrent is not built")
        issues = self._issues(publication)
        if issues or self._transport is None:
            raise NotSent(f"{_PROVIDER}: {', '.join(issues)}")
        fields = {
            "categoryId": str(self._category_id(publication)),
            "rightsDeclared": "true",
            "nfo": self._nfo(publication),
            "description": publication.description,
            "descriptionFormat": "standard",
            **self._medium_link(publication),
        }
        files = {"file": (f"{publication.title}.torrent", publication.torrent, "application/x-bittorrent")}
        answer = self._transport.post_form_once(_UPLOAD_PATH, fields, files, header="Authorization", prefix="")
        if 200 <= answer.status < 300:
            return _published(answer.body)
        if 400 <= answer.status < 500:
            secrets = (self._upload_key or "", self._passkey or "")
            raise Refused(clean_words(_words(answer.body), secrets))
        raise Unanswered(f"{_PROVIDER}: status {answer.status}")

    def ask_by_hash(self, info_hash: str) -> Published | None:
        """Ask v3x whether it lists a torrent, by its hash: ``GET /api/torrents/exists``.

        Args:
            info_hash: The 40 hexadecimal digits of the hash, in either case.

        Returns:
            The sheet's id and the hash asked when v3x lists it, active or awaiting its review; ``None`` when
            it says it does not, or lists it in a state a person cannot see.

        Raises:
            ValueError: The value is not an info-hash, or the answer is not understood.
            NotSent: There is no upload key.
            ApiError: v3x refused the key, was busy or failed.
        """
        if not _INFO_HASH.fullmatch(info_hash):
            raise ValueError("an info-hash is 40 hexadecimal digits")
        if self._transport is None:
            raise NotSent(f"{_PROVIDER}: upload_key_missing")
        asked = info_hash.lower()
        answer = self._transport.get_json_with_header_key(
            _EXISTS_PATH.format(info_hash=asked), header="Authorization", prefix=""
        )
        exists = answer.get("exists") if isinstance(answer, dict) else None
        if not isinstance(exists, bool):
            raise ValueError(f"{_PROVIDER}: the answer to the question by hash is not understood")
        site_id = _identifier(answer.get("id"))
        if not exists or site_id is None or answer.get("status") not in _LISTED:
            return None
        return Published(site_id=site_id, info_hash=asked)

    def fetch(self, published: Published) -> bytes:
        """Download v3x's own ``.torrent`` of a sheet, as its uploader may before the review.

        Args:
            published: The answer that named the sheet.

        Returns:
            The file, as v3x serves it.

        Raises:
            ValueError: The sheet has no id, or one that is not a single path segment.
            NotSent: There is no upload key.
            ApiError: v3x refused the key or failed.
        """
        site_id = published.site_id
        if site_id is None or not _SITE_ID.fullmatch(site_id):
            raise ValueError("the site's id of the sheet is missing or is not one path segment")
        if self._transport is None:
            raise NotSent(f"{_PROVIDER}: upload_key_missing")
        return self._transport.get_bytes(_DOWNLOAD_PATH.format(site_id=site_id), max_bytes=V3X_RULES.max_torrent_bytes)

    def _issues(self, publication: Publication) -> tuple[str, ...]:
        """Return what stops a publication before v3x is asked anything."""
        found = {
            "category_unknown": publication.category not in _SUBCATEGORY_NAMES,
            # Every sub-category v3x takes here is a film or a series, which the wiki asks a TMDB or IMDb link of.
            "medium_unidentified": publication.tmdb_id is None and not publication.imdb_id,
            # The passkey too: without it no torrent can be announced.
            "upload_key_missing": not (self._upload_key and self._passkey),
        }
        return tuple(code for code, present in found.items() if present)

    def _category_id(self, publication: Publication) -> int:
        """Resolve the publication's sub-category name to the id v3x answers now.

        Args:
            publication: A publication whose category v3x takes.

        Returns:
            The sub-category's id.

        Raises:
            RulesUnread: The tree could not be read, or does not hold that name exactly once.
        """
        transport = self._transport
        assert transport is not None  # noqa: S101 — upload_key_missing stops a publisher without one
        wanted = _fold(_SUBCATEGORY_NAMES[publication.category])
        try:
            tree = transport.get_json_with_header_key(_TREE_PATH, header="Authorization", prefix="")["categories"]
            found = [
                sub["id"]
                for root in tree
                for sub in root["subcategories"]
                if isinstance(sub, dict) and isinstance(sub.get("name"), str) and _fold(sub["name"]) == wanted
            ]
            if len(found) != 1 or isinstance(found[0], bool) or not isinstance(found[0], int):
                raise ValueError(f"{len(found)} sub-categories named {wanted!r}")
            identifier = found[0]
        except Exception as exc:  # noqa: BLE001 — whatever went wrong, the rules are not read
            log.warning("api.tracker.v3x_publish.rules_unread", path=_TREE_PATH, error=type(exc).__name__)
        else:
            return identifier
        # Raised outside the handler, so that no ``__context__`` keeps the request and its key.
        raise RulesUnread(f"{_PROVIDER}: categories unread")

    @staticmethod
    def _nfo(publication: Publication) -> str:
        """Return the NFO v3x is sent: a video's must hold a real MediaInfo dump, the release's own rarely does.

        Args:
            publication: The sheet's content.

        Returns:
            The release's NFO as text, the main video's report after it when it holds none; the report alone when
            there is no NFO.
        """
        nfo = _text(publication.nfo)
        if not publication.mediainfo or _holds_a_report(nfo):
            return nfo
        return f"{nfo}\n{publication.mediainfo}" if nfo.strip() else publication.mediainfo

    @staticmethod
    def _medium_link(publication: Publication) -> dict[str, str]:
        """Return the field that says which medium it is: ``tmdbUrl``, its TMDB page, else its IMDb page.

        Args:
            publication: The sheet's content; it holds one of the two ids (``medium_unidentified`` otherwise).

        Returns:
            ``tmdbUrl``, which the wiki says takes a TMDB or an IMDb link (``api-upload``).
        """
        if publication.tmdb_id is not None:
            kind = "tv" if publication.category in ids.TV_CATEGORY_IDS else "movie"
            return {"tmdbUrl": f"https://www.themoviedb.org/{kind}/{publication.tmdb_id}"}
        return {"tmdbUrl": f"https://www.imdb.com/title/{publication.imdb_id}/"}
