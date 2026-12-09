"""C411's publisher: its rules, its request and what each of its answers means.

Built from C411's guide and from TorrentMaker's notes, as ``docs/reference/c411-api.md`` holds them;
no upload was ever captured, so an answer that is not understood is never taken for a refusal.

* The key is the upload's own (``C411_UPLOAD_API_KEY``, scope « Upload de torrents »), sent in a
  header on a transport of its own: no query parameter, no retry, no breaker shared with the searches,
  and no tracker health is written whatever the answer.
* The language, quality, season and episode are named by their slugs, and their ids are the ones
  ``GET /api/categories/{id}/options`` answers. What it does not answer is never computed: the rules
  are then unread and nothing is sent. A name's tag that has no documented value is an issue.

Nothing builds this publisher yet but its tests.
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
from personalscraper.api.tracker._quality import after_title
from personalscraper.api.tracker.c411 import C411_DESCRIPTOR
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.conf import ids
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["C411_RULES", "C411Publisher"]

log = get_logger("api.tracker.c411_publish")

_UPLOAD_PATH: Final = "/api/torrents"
_OPTIONS_PATH: Final = "/api/categories/{subcategory}/options"
#: The transport's name: its breaker and its events are not the searches'.
_PROVIDER: Final = "c411-upload"

_MIB: Final = 1024**2
_GIB: Final = 1024**3

#: C411's rules (``docs/reference/c411-api.md``, « Upload » and « Moderation and content rules »).
C411_RULES: Final = PublicationRules(
    source_tag="C411",
    piece_sizes=((_GIB, _MIB), (2 * _GIB, 2 * _MIB), (3 * _GIB, 4 * _MIB), (8 * _GIB, 8 * _MIB), (None, 16 * _MIB)),
    # « 10 MB » and « 3 MB » read as the smaller of the two units.
    max_torrent_bytes=10_000_000,
    max_nfo_bytes=3_000_000,
    seeds_first=True,
    description_language="fr",
)

#: « Films & Vidéos », the one native category a video goes to.
_VIDEO_CATEGORY: Final = 1
#: The native sub-category of each library category.
_SUBCATEGORIES: Final = {
    ids.MOVIES: 6,
    ids.MOVIES_ANIMATION: 1,
    ids.MOVIES_DOCUMENTARY: 4,
    ids.STANDUP: 8,
    ids.THEATER: 8,
    ids.TV_SHOWS: 7,
    ids.TV_SHOWS_ANIMATION: 2,
    ids.ANIME: 2,
    ids.TV_SHOWS_DOCUMENTARY: 57,
    ids.TV_PROGRAMS: 5,
}
#: The names C411 gives those ids (``docs/reference/c411-api.md`` « Native ids »), shown on the sheet.
_VIDEO_CATEGORY_NAME: Final = "Films & Vidéos"  # french-ok: the tracker's own category name
_SUBCATEGORY_NAMES: Final = {
    1: "Animation",
    2: "Animation Série",  # french-ok: the tracker's own category name
    4: "Documentaire",  # french-ok: the tracker's own category name
    5: "Emission TV",  # french-ok: the tracker's own category name
    6: "Film",
    7: "Série TV",  # french-ok: the tracker's own category name
    8: "Spectacle",
    57: "Série Documentaire",  # french-ok: the tracker's own category name
}
#: The language value of each language tag but ``MULTI``. ``VO`` has none: with no French audio C411
#: takes a release only with French subtitles, which its name says by ``VOSTFR``.
_LANGUAGES: Final = {
    "VFF": "francais-vff",
    "VFI": "francais-vff",
    "VOF": "francais-vff",
    "TRUEFRENCH": "francais-vff",
    "FRENCH": "francais-vff",
    "VFQ": "quebecois-vfq",
    "VOSTFR": "vostfr",
    "SUBFRENCH": "vostfr",
}
#: The French audio tags of France: one beside ``VFQ`` makes the release a ``VF2``.
_FRANCE_TAGS: Final = frozenset({"VFF", "VFI", "VOF", "TRUEFRENCH"})
#: The quality value of a web download, by resolution; a 720p one has no documented value.
_WEB_QUALITIES: Final[Mapping[str | None, str]] = {
    "2160p": "web-dl-4k",
    "1080p": "web-dl-1080",
    "480p": "web-dl",
    None: "web-dl",
}
#: The teams whose releases C411 rejects, in lower case.
_BANNED_TEAMS: Final = frozenset({"k0re", "tfa", "firesoul64", "amen", "bouc", "bouba"})
#: The team that closes a release's name.
_TEAM: Final = re.compile(r"-\W*([^-.\s\[\]()]+)\W*$")
#: Where the tracker's words are in a refusal, first found first.
_WORD_KEYS: Final = ("message", "statusMessage", "error")


def _slug(text: str) -> str:
    """Spell a label as a slug: no accent, no case, no padding zero (``Saison 01`` → ``saison-1``)."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", "-".join(re.findall(r"[a-z0-9]+", plain)))


def _markers(title: str) -> set[str]:
    """Return the upper-case tokens after the medium's title."""
    return {token.upper() for token in re.split(r"[\W_]+", after_title(title)) if token}


def _language(publication: Publication) -> str | None:
    """Return the slug of the publication's language value, ``None`` when C411 has none for its tag."""
    if publication.language != "MULTI":
        return _LANGUAGES.get(publication.language)
    markers = _markers(publication.title)
    if "VF2" in markers or ("VFQ" in markers and markers & _FRANCE_TAGS):
        return "multi-vf2-fr-qc"
    if "VFQ" in markers:
        return "multi-qc-inclus"
    return "multi-fr-inclus"


def _quality(publication: Publication) -> str | None:
    """Return the slug of the publication's quality value, ``None`` when no documented one is sure.

    Args:
        publication: The publication; its title says ``REMUX``, ``BDMV``, ``ISO`` or ``HDLight``.

    Returns:
        The slug.
    """
    source = re.sub(r"[\W_]+", "", publication.source.lower())
    resolution = publication.resolution.lower() if publication.resolution else None
    if resolution in ("4k", "uhd"):
        resolution = "2160p"
    if source in ("web", "webdl"):
        return _WEB_QUALITIES.get(resolution)
    if source not in ("bluray", "uhdbluray"):
        return None
    markers = _markers(publication.title)
    if "REMUX" in markers:
        return "bluray-remux"
    if markers & {"BDMV", "ISO"}:
        return "bluray-full"
    if resolution == "2160p":
        return "bluray-4k"
    if resolution == "1080p" and "HDLIGHT" in markers:
        return "bluray-hdlight-1080"
    return None


def _wanted_options(publication: Publication) -> list[tuple[str, str]]:
    """Return the ``(option type, value)`` slugs a publication sends."""
    wanted = [("langue", _language(publication) or ""), ("qualite", _quality(publication) or "")]
    if publication.season is not None:
        season = f"saison-{publication.season}" if publication.season else "hors-saison"
        episode = "saison-complete" if publication.episode is None else f"episode-{publication.episode}"
        wanted += [("saison", season), ("episode", episode)]
    return wanted


def _only(entries: list[Mapping[str, Any]], label: str, slug: str) -> Mapping[str, Any]:
    """Return the one entry whose slug or *label* is *slug*.

    Args:
        entries: Option types, or the values of one.
        label: The key holding the entry's readable name.
        slug: The slug wanted.

    Returns:
        The entry.

    Raises:
        ValueError: None is, or several are.
    """
    found = [entry for entry in entries if slug in (_slug(str(entry.get("slug"))), _slug(str(entry.get(label))))]
    if len(found) != 1:
        raise ValueError(f"{len(found)} options named {slug!r}")
    return found[0]


def _decoded(body: str) -> Any:
    """Decode an answer's JSON, ``None`` when it is not JSON."""
    try:
        return json.loads(body)
    except ValueError:
        return None


def _site_id(body: str) -> str | None:
    """Return ``data.id`` of a success, the shape TorrentMaker reads, else ``None``."""
    answer = _decoded(body)
    data = answer.get("data") if isinstance(answer, dict) else None
    identifier = data.get("id") if isinstance(data, dict) else None
    return str(identifier) if isinstance(identifier, (int, str)) and identifier != "" else None


def _words(body: str) -> str:
    """Return what a refusal says: its message, else its whole body."""
    answer = _decoded(body)
    if isinstance(answer, dict):
        for key in _WORD_KEYS:
            if isinstance(answer.get(key), str) and answer[key]:
                return str(answer[key])
    return body


class C411Publisher:
    """Publish a torrent on C411, in the account's name (a ``TorrentPublisher``).

    It holds no search client and retries nothing.
    """

    def __init__(self, *, upload_key: str | None, passkey: str | None, event_bus: EventBus) -> None:
        """Keep the two secrets; a transport is built only when there is an upload key.

        Args:
            upload_key: ``C411_UPLOAD_API_KEY``, ``None`` when the environment has none.
            passkey: ``C411_PASSKEY``, ``None`` when the environment has none.
            event_bus: Event bus of the HTTP transport.
        """
        self._upload_key = upload_key
        self._passkey = passkey
        self._transport = HttpTransport(self.policy(upload_key), event_bus=event_bus) if upload_key else None

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, event_bus: EventBus) -> C411Publisher:
        """Build the publisher from the environment's optional secrets.

        Args:
            env: Secret source.
            event_bus: Event bus of the HTTP transport.

        Returns:
            The publisher, which says ``upload_key_missing`` when a secret is absent.
        """
        secrets = resolve_optional_secret("c411", env)
        return cls(
            upload_key=secrets["C411_UPLOAD_API_KEY"],
            passkey=secrets["C411_PASSKEY"],
            event_bus=event_bus,
        )

    @staticmethod
    def policy(upload_key: str) -> TransportPolicy:
        """Build the upload's transport policy: the key in a header, one attempt per request.

        Args:
            upload_key: The upload key.

        Returns:
            The policy.
        """
        return TransportPolicy(
            provider_name=_PROVIDER,
            base_url=C411_DESCRIPTOR.base_url,
            auth=ApiKeyAuth(upload_key, param="Authorization", location="header"),
            timeout_seconds=C411_DESCRIPTOR.timeout_seconds,
            retry=RetryPolicy(max_attempts=1),
            rate_limit=RateLimitPolicy(requests_per_second=0.5),
        )

    @property
    def rules(self) -> PublicationRules:
        """Return what C411 asks of a torrent."""
        return C411_RULES

    def announce_url(self) -> str:
        """Return the unsigned announce URL of a torrent made to be uploaded, passkey included.

        Raises:
            ValueError: The environment has no passkey.
        """
        if not self._passkey:
            raise ValueError("C411_PASSKEY is not set")
        return f"{C411_DESCRIPTOR.base_url}/announce/{self._passkey}"

    def category_words(self, category: str) -> str | None:
        """Return the sub-category a library category is sent as, as C411 names it.

        Args:
            category: The library's category id.

        Returns:
            « parent / sub-category », ``None`` when C411 takes no such category.
        """
        subcategory = _SUBCATEGORIES.get(category)
        return None if subcategory is None else f"{_VIDEO_CATEGORY_NAME} / {_SUBCATEGORY_NAMES[subcategory]}"

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Return the issues C411 adds for a sheet.

        The options are read last, and only when neither the caller nor this publisher already holds
        something against the sheet.

        Args:
            publication: The sheet's content; its torrent is not read.
            read_rules: ``False`` when the sheet is already blocked: C411 is then asked nothing.

        Returns:
            The issue codes, empty when it can be sent.
        """
        issues = self._issues(publication)
        if read_rules and not issues:
            try:
                self._options(publication)
            except RulesUnread:
                issues = ("rules_unread",)
        return issues

    def send(self, publication: Publication) -> Published:
        """Read the options' ids, then send the publication once.

        Args:
            publication: Everything sent, the torrent included.

        Returns:
            The site's identifier when the answer gives one; C411 documents no hash.

        Raises:
            ValueError: The torrent is not built.
            Refused: C411 answered 4xx.
            RulesUnread: The options could not be read; nothing was sent.
            NotSent: Nothing left.
            Unanswered: No usable answer came back, a 3xx or a 5xx included.
        """
        if publication.torrent is None:
            raise ValueError("the torrent is not built")
        issues = self._issues(publication)
        if issues or self._transport is None:
            raise NotSent(f"{_PROVIDER}: {', '.join(issues)}")
        fields = {
            "title": publication.title,
            "description": publication.description,
            "categoryId": str(_VIDEO_CATEGORY),
            "subcategoryId": str(_SUBCATEGORIES[publication.category]),
            "options": json.dumps(self._options(publication)),
        }
        files = {
            "torrent": (f"{publication.title}.torrent", publication.torrent, "application/x-bittorrent"),
            "nfo": (f"{publication.title}.nfo", publication.nfo, "text/plain"),
        }
        answer = self._transport.post_form_once(_UPLOAD_PATH, fields, files, header="Authorization", prefix="Bearer ")
        if 200 <= answer.status < 300:
            return Published(site_id=_site_id(answer.body))
        if 400 <= answer.status < 500:
            secrets = (self._upload_key or "", self._passkey or "")
            raise Refused(clean_words(_words(answer.body), secrets))
        raise Unanswered(f"{_PROVIDER}: status {answer.status}")

    def fetch(self, published: Published) -> bytes:
        """Fail: C411 is not known to rewrite a torrent, and its answer gives no hash to compare.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError("C411 documents no download of an uploaded torrent")

    def _issues(self, publication: Publication) -> tuple[str, ...]:
        """Return what stops a publication before C411 is asked anything."""
        team = _TEAM.search(publication.title)
        found = {
            "category_unknown": publication.category not in _SUBCATEGORIES,
            "language_unknown": _language(publication) is None,
            "quality_unknown": _quality(publication) is None,
            "banned_team": team is not None and team.group(1).lower() in _BANNED_TEAMS,
            # The passkey too: without it no torrent can be announced.
            "upload_key_missing": not (self._upload_key and self._passkey),
        }
        return tuple(code for code, present in found.items() if present)

    def _options(self, publication: Publication) -> dict[str, int | list[int]]:
        """Resolve the publication's option slugs to the ids C411 answers now.

        Args:
            publication: A publication with nothing else against it.

        Returns:
            The ``options`` field: option type id to value id, a list for a multiple type.

        Raises:
            RulesUnread: The options could not be read, or do not hold what is to be said.
        """
        transport = self._transport
        assert transport is not None  # noqa: S101 — upload_key_missing stops a publisher without one
        path = _OPTIONS_PATH.format(subcategory=_SUBCATEGORIES[publication.category])
        try:
            types = transport.get_json_with_header_key(path, header="Authorization", prefix="Bearer ")["data"]
            options: dict[str, int | list[int]] = {}
            for kind_slug, value_slug in _wanted_options(publication):
                kind = _only(types, "name", kind_slug)
                identifier = int(_only(kind["values"], "value", value_slug)["id"])
                options[str(int(kind["id"]))] = [identifier] if kind["allowsMultiple"] else identifier
        except Exception as exc:  # noqa: BLE001 — whatever went wrong, the rules are not read
            log.warning("api.tracker.c411_publish.rules_unread", path=path, error=type(exc).__name__)
        else:
            return options
        # Raised outside the handler, so that no ``__context__`` keeps the request and its key.
        raise RulesUnread(f"{_PROVIDER}: options unread")
