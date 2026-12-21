"""C411's publisher: its rules, its request and what each of its answers means.

Built from C411's guide and from TorrentMaker's notes, as ``docs/reference/c411-api.md`` holds them;
no upload was ever captured, so an answer that is not understood is never taken for a refusal.

* The key is the upload's own (``C411_UPLOAD_API_KEY``, scope « Upload de torrents »), sent in a
  header on a transport of its own: no query parameter, no retry, no breaker shared with the searches,
  and no tracker health is written whatever the answer.
* The language, quality, season and episode are named by their slugs, and their ids are the ones
  ``GET /api/categories/{id}/options`` answers. What it does not answer is never computed: the rules
  are then unread and nothing is sent. A name's tag that has no documented value is an issue.
* The name follows C411's naming rules (``c411_naming``): the publisher proposes it, with the precise
  French tag and the audio codec read from the files, and a name that still breaks them is an issue.
* The main video's MediaInfo report goes beside the NFO, under the upload page's ``mediainfo``: C411 asks a
  technical report of a video, and a release's own NFO is rarely one.

The same publisher keeps drafts (``DraftKeeper``, ``/api/user/drafts``). C411 documents those calls and
neither their body's names nor their answers, so the body is the *upload's* documented names in JSON, the
two files under the names C411's own upload page sends (the documented ``torrent`` and ``nfo`` are
accepted and kept by no one, as a real draft's read-back showed on 2026-12-09). A field that cannot be
named is left out, never defaulted (T-11).
"""

from __future__ import annotations

import base64
import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Final

from personalscraper.api._activation import resolve_optional_secret
from personalscraper.api.tracker._publish import (
    Draft,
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
from personalscraper.api.tracker.c411_naming import c411_name, name_faults
from personalscraper.api.transport._auth import ApiKeyAuth
from personalscraper.api.transport._http import FormAnswer, HttpTransport
from personalscraper.api.transport._policy import RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.conf import ids
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["C411_RULES", "C411Publisher"]

log = get_logger("api.tracker.c411_publish")

_UPLOAD_PATH: Final = "/api/torrents"
_OPTIONS_PATH: Final = "/api/categories/{subcategory}/options"
_DRAFTS_PATH: Final = "/api/user/drafts"
_DRAFT_PATH: Final = "/api/user/drafts/{id}"
#: C411's own page of the upload form, where a draft is saved and opened (no page of a single draft is documented).
_DRAFTS_PAGE: Final = f"{C411_DESCRIPTOR.base_url}/upload"
#: How many drafts an account holds at most (``docs/reference/c411-api.md`` « Drafts »).
_MAX_DRAFTS: Final = 15
#: What a draft's identifier may be: one path segment, nothing that reaches another path.
_DRAFT_ID: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")
#: The text fields of a draft that its change may name: the upload's, and the report's text the upload page keeps.
_CHANGEABLE: Final = frozenset({"title", "description", "uploaderNote", "mediainfo"})
#: The upload page's names of the MediaInfo report: a text file, and who made it (``uploader``, not the site's
#: own generator); read from its public front-end code on 2026-12-10.
_REPORT_FILE: Final = "mediainfo.txt"
_REPORT_ORIGIN: Final = "uploader"
#: « C411 Série (auto) », the site's series presentation template (``GET /api/presentation-templates``,
#: 2026-12-10). With none named the page takes the person's favourite, else the first, « C411 Film (auto) »;
#: an id the site no longer lists is ignored by the page, so a stale one costs nothing.
_SERIES_TEMPLATE: Final = 2469
#: What stops a publication that a draft leaves to the site: the person fills those in there.
_FILLED_ON_THE_SITE: Final = frozenset({"category_unknown", "language_unknown"})
#: The one option type C411's catalogue may lack (it dropped « Qualité »): then nothing is sent for it.
_DROPPABLE: Final = "qualite"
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
#: The language value of each language tag but ``MULTI``, spelt as ``GET /api/categories/{id}/options`` answered
#: on 2026-12-09 (the guide's slugs differ). ``VO`` has none: with no French audio C411
#: takes a release only with French subtitles, which its name says by ``VOSTFR``.
_LANGUAGES: Final = {
    "VFF": "francais-vff-truefrench",
    "VFI": "francais-vff-truefrench",
    "VOF": "francais-vff-truefrench",
    "TRUEFRENCH": "francais-vff-truefrench",
    "FRENCH": "francais-vff-truefrench",
    "VFQ": "quebecois-vfq-french",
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
        return "multi-vf2"
    if "VFQ" in markers:
        return "multi-quebecois-inclus"
    return "multi-francais-inclus"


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


def _wanted_options(publication: Publication, *, partial: bool = False) -> list[tuple[str, str]]:
    """Return the ``(option type, value)`` slugs a publication sends.

    Args:
        publication: The publication.
        partial: ``True`` for a draft: an option that has no value is left out; else it stays, empty,
            and the options' lookup refuses it.

    Returns:
        The slugs.
    """
    wanted = [("langue", _language(publication) or ""), ("qualite", _quality(publication) or "")]
    if partial:
        wanted = [(kind, slug) for kind, slug in wanted if slug]
    if publication.season is not None:
        season = f"saison-{publication.season}" if publication.season else "hors-saison"
        episode = "saison-complete" if publication.episode is None else f"episode-{publication.episode}"
        wanted += [("saison", season), ("episode", episode)]
    return wanted


def _named(entries: list[Mapping[str, Any]], label: str, slug: str) -> list[Mapping[str, Any]]:
    """Return the entries whose slug or *label* is *slug*.

    Args:
        entries: Option types, or the values of one.
        label: The key holding the entry's readable name.
        slug: The slug wanted.

    Returns:
        The entries, none when the catalogue has no such name.
    """
    return [entry for entry in entries if slug in (_slug(str(entry.get("slug"))), _slug(str(entry.get(label))))]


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
    found = _named(entries, label, slug)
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


def _draft_id(body: str) -> str | None:
    """Return the id a draft's creation answers: ``data.id``, else ``id``, else ``None``."""
    answer = _decoded(body)
    if not isinstance(answer, dict):
        return None
    data = answer.get("data")
    for holder in (data if isinstance(data, dict) else {}, answer):
        identifier = holder.get("id")
        if isinstance(identifier, (int, str)) and not isinstance(identifier, bool) and identifier != "":
            return str(identifier)
    return None


def _listed(body: str) -> tuple[Draft, ...]:
    """Read the list of drafts: ``data``, each entry with an ``id`` and a ``title``.

    Args:
        body: The answer's body.

    Returns:
        The drafts, empty only when the answer says the list is empty.

    Raises:
        ValueError: The answer is not that: an unread list is never an empty one. The message holds
            nothing of the answer, which may carry a passkey.
    """
    answer = _decoded(body)
    data = answer.get("data") if isinstance(answer, dict) else None
    drafts: list[Draft] = []
    for entry in data if isinstance(data, list) else [None]:
        identifier = entry.get("id") if isinstance(entry, dict) else None
        title = entry.get("title") if isinstance(entry, dict) else None
        if not (
            isinstance(identifier, (int, str))
            and not isinstance(identifier, bool)
            and identifier != ""
            and isinstance(title, str)
            and title
        ):
            raise ValueError(f"{_PROVIDER}: the list of drafts is not understood")
        drafts.append(Draft(str(identifier), title))
    return tuple(drafts)


def _words(body: str) -> str:
    """Return what a refusal says: its message, else its whole body."""
    answer = _decoded(body)
    if isinstance(answer, dict):
        for key in _WORD_KEYS:
            if isinstance(answer.get(key), str) and answer[key]:
                return str(answer[key])
    return body


def _checked_id(draft_id: str) -> str:
    """Return a draft id that is one path segment.

    Args:
        draft_id: The id.

    Returns:
        The same id.

    Raises:
        ValueError: It could reach another path.
    """
    if not _DRAFT_ID.fullmatch(draft_id):
        raise ValueError("a draft id is one path segment of letters, digits, hyphens and underscores")
    return draft_id


class QualityUnknown(NotSent):
    """The catalogue offers a quality type and the publication's source has no value in it."""


class C411Publisher:
    """Publish a torrent on C411, or keep it there as a draft, in the account's name.

    A ``TorrentPublisher`` and a ``DraftKeeper``. It holds no search client and retries nothing.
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

    def release_name(self, publication: Publication) -> str:
        """Return the name C411's naming rules ask for, the precise French tag and the audio codec in it.

        Args:
            publication: The sheet's content; its audio tracks say what is written.

        Returns:
            The name with what the tracks say written in; what they do not say stays as it was, an issue.
        """
        return c411_name(publication.title, publication.audio)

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
        # The name C411 would refuse: its French tag is not a precise one, or it names no audio codec.
        faults = name_faults(publication.title)
        issues = tuple(dict.fromkeys(self._issues(publication) + faults))
        if read_rules and not issues:
            try:
                self._options(publication)
            except QualityUnknown:
                issues = ("quality_unknown",)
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
        if publication.mediainfo:
            fields["mediainfoOrigin"] = _REPORT_ORIGIN
            files["mediainfo"] = (_REPORT_FILE, publication.mediainfo.encode("utf-8", "replace"), "text/plain")
        if publication.poster_url:
            # The page's second way to give the cover when no TMDB record is attached: a direct link to an image.
            fields["customPosterUrl"] = publication.poster_url
        answer = self._transport.post_form_once(_UPLOAD_PATH, fields, files, header="Authorization", prefix="Bearer ")
        if 200 <= answer.status < 300:
            return Published(site_id=_site_id(answer.body))
        if 400 <= answer.status < 500:
            secrets = (self._upload_key or "", self._passkey or "")
            raise Refused(clean_words(_words(answer.body), secrets))
        raise Unanswered(f"{_PROVIDER}: status {answer.status}")

    @property
    def max_drafts(self) -> int:
        """Return how many drafts C411 keeps for an account."""
        return _MAX_DRAFTS

    def drafts(self) -> tuple[Draft, ...]:
        """Read the account's drafts, one GET.

        Returns:
            Each draft's id and title; empty only when C411 says there is none.

        Raises:
            NotSent: There is no upload key.
            ValueError: The answer is not a 2xx list: it proves nothing, so it is not read as an empty one.
            Unanswered: No answer came back.
        """
        answer = self._call("GET", _DRAFTS_PATH)
        if not 200 <= answer.status < 300:
            raise ValueError(f"{_PROVIDER}: the list of drafts answered {answer.status}")
        return _listed(answer.body)

    def save_draft(self, publication: Publication) -> Draft:
        """Save the publication as a draft, once.

        The body is the upload's documented names for the fields and, for the two files and the MediaInfo report,
        the names C411's own upload page sends (``torrentFileName``, ``torrentFileData``, ``nfoFileName``,
        ``nfoFileData``, ``mediainfo``); a series names the site's series template (``templateId``).
        A field C411 has no value for (the category, the language, the quality) is absent from it, as is an empty
        description, NFO or report; the person fills them in on the site.

        Args:
            publication: Everything kept, the torrent included.

        Returns:
            The draft; its ``id`` is ``None`` when the answer did not give one.

        Raises:
            ValueError: The torrent is not built.
            Refused: C411 answered 4xx, the sixteenth draft included.
            RulesUnread: The options could not be read; nothing was sent.
            NotSent: Nothing left.
            Unanswered: No usable answer came back, a 3xx or a 5xx included.
        """
        if publication.torrent is None:
            raise ValueError("the torrent is not built")
        issues = tuple(code for code in self._issues(publication) if code not in _FILLED_ON_THE_SITE)
        if issues or self._transport is None:
            raise NotSent(f"{_PROVIDER}: {', '.join(issues)}")
        body: dict[str, Any] = {"name": publication.title, "title": publication.title}
        if publication.description:
            body["description"] = publication.description
        if publication.category in _SUBCATEGORIES:
            body["categoryId"] = _VIDEO_CATEGORY
            body["subcategoryId"] = _SUBCATEGORIES[publication.category]
            options = self._options(publication, partial=True)
            if options:
                body["options"] = options
        template = self.template_id(publication)
        if template is not None:
            body["templateId"] = template
        # The names C411's own upload page sends for the files: the documented ``torrent``/``nfo`` are kept by no one.
        body["torrentFileName"] = f"{publication.title}.torrent"
        body["torrentFileData"] = base64.b64encode(publication.torrent).decode("ascii")
        if publication.nfo:
            body["nfoFileName"] = f"{publication.title}.nfo"
            body["nfoFileData"] = base64.b64encode(publication.nfo).decode("ascii")
        if publication.mediainfo:
            body["mediainfo"] = publication.mediainfo
        answer = self._call("POST", _DRAFTS_PATH, body)
        if 200 <= answer.status < 300:
            return Draft(id=_draft_id(answer.body), title=publication.title)
        raise self._failed(answer)

    def delete_draft(self, draft_id: str) -> bool:
        """Delete one draft, by the id it was given.

        Args:
            draft_id: The id of a draft TorrentMate saved.

        Returns:
            ``False`` when there is no such draft (404).

        Raises:
            ValueError: The id is not one path segment.
            Refused: C411 would not.
            NotSent: Nothing left.
            Unanswered: No usable answer came back.
        """
        answer = self._call("DELETE", _DRAFT_PATH.format(id=_checked_id(draft_id)))
        return self._settled(answer)

    def change_draft(
        self,
        draft_id: str,
        fields: Mapping[str, str],
        *,
        torrent: tuple[str, bytes] | None = None,
        nfo: tuple[str, bytes] | None = None,
        template_id: int | None = None,
    ) -> bool:
        """Change text fields of a draft, its ``.torrent``, its NFO or its template, one PATCH.

        A renamed release sends its NFO again under the new name: the draft keeps the name it was given.

        Args:
            draft_id: The id of a draft TorrentMate saved.
            fields: The names of the fields to change and their new text; only ``title``, ``description``,
                ``uploaderNote`` and ``mediainfo`` (the report's text) are known.
            torrent: The new ``.torrent``'s file name and bytes, sent under the names C411's upload page
                sends (``torrentFileName``, ``torrentFileData``); ``None`` leaves the draft's own.
            nfo: The NFO's file name and bytes, under the page's ``nfoFileName`` and ``nfoFileData``;
                ``None`` leaves the draft's own.
            template_id: The presentation template the page shows, ``None`` leaves the draft's own.

        Returns:
            ``False`` when there is no such draft (404).

        Raises:
            ValueError: The id is not one path segment, a field is not one of those, or nothing is to change.
            Refused: C411 would not.
            NotSent: Nothing left.
            Unanswered: No usable answer came back.
        """
        unknown = sorted(set(fields) - _CHANGEABLE)
        if unknown or not (fields or torrent or nfo or template_id is not None):
            raise ValueError(f"no such field to change: {', '.join(unknown) or 'none given'}")
        body: dict[str, Any] = dict(fields)
        if torrent is not None:
            body["torrentFileName"] = torrent[0]
            body["torrentFileData"] = base64.b64encode(torrent[1]).decode("ascii")
        if nfo is not None:
            body["nfoFileName"] = nfo[0]
            body["nfoFileData"] = base64.b64encode(nfo[1]).decode("ascii")
        if template_id is not None:
            body["templateId"] = template_id
        answer = self._call("PATCH", _DRAFT_PATH.format(id=_checked_id(draft_id)), body)
        return self._settled(answer)

    def template_id(self, publication: Publication) -> int | None:
        """Return the presentation template a draft of the publication names.

        Args:
            publication: The publication; its library category says whether it is a series.

        Returns:
            The site's series template for a series; ``None`` otherwise, the site's own choice left.
        """
        return _SERIES_TEMPLATE if publication.category in ids.TV_CATEGORY_IDS else None

    def draft_url(self, draft_id: str | None) -> str:
        """Return the page where a draft is read on C411.

        Args:
            draft_id: The draft's id, ``None`` when the saving gave none.

        Returns:
            The upload page, which lists the drafts; C411 documents no page of a single draft.
        """
        return _DRAFTS_PAGE

    def _settled(self, answer: FormAnswer) -> bool:
        """Read the answer to a deletion or a change: done, gone, or an error.

        Args:
            answer: What C411 answered.

        Returns:
            ``True`` for a 2xx, ``False`` for a 404.

        Raises:
            Refused: Another 4xx.
            Unanswered: A 3xx or a 5xx.
        """
        if 200 <= answer.status < 300:
            return True
        if answer.status == 404:
            return False
        raise self._failed(answer)

    def _failed(self, answer: FormAnswer) -> Refused | Unanswered:
        """Return what a failed write's answer is: a refusal with C411's words, or no usable answer.

        Args:
            answer: A write's answer that was not a 2xx.

        Returns:
            The exception to raise.
        """
        if 400 <= answer.status < 500:
            secrets = (self._upload_key or "", self._passkey or "")
            return Refused(clean_words(_words(answer.body), secrets))
        return Unanswered(f"{_PROVIDER}: status {answer.status}")

    def _call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> FormAnswer:
        """Make one call that is never repeated; a draft's answer may hold a passkey, so it is never logged.

        Args:
            method: The HTTP method.
            path: The path under C411's address.
            body: The JSON object sent, ``None`` for none.

        Returns:
            The status and the body.

        Raises:
            NotSent: There is no upload key, or the connection was never made.
            Unanswered: No answer came back.
        """
        if self._transport is None:
            raise NotSent(f"{_PROVIDER}: upload_key_missing")
        return self._transport.json_once(method, path, body, header="Authorization", prefix="Bearer ")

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
            "banned_team": team is not None and team.group(1).lower() in _BANNED_TEAMS,
            # The passkey too: without it no torrent can be announced.
            "upload_key_missing": not (self._upload_key and self._passkey),
        }
        return tuple(code for code, present in found.items() if present)

    def _options(self, publication: Publication, *, partial: bool = False) -> dict[str, int | list[int]]:
        """Resolve the publication's option slugs to the ids C411 answers now.

        Args:
            publication: A publication with nothing else against it.
            partial: ``True`` for a draft: an option with no value is left out.

        Returns:
            The ``options`` field: option type id to value id, a list for a multiple type.

        Raises:
            RulesUnread: The options could not be read, or do not hold what is to be said.
            QualityUnknown: The catalogue offers a quality type, and the source has no value in it.
        """
        transport = self._transport
        assert transport is not None  # noqa: S101 — upload_key_missing stops a publisher without one
        path = _OPTIONS_PATH.format(subcategory=_SUBCATEGORIES[publication.category])
        try:
            types = transport.get_json_with_header_key(path, header="Authorization", prefix="Bearer ")["data"]
            options: dict[str, int | list[int]] = {}
            quality_unknown = False
            for kind_slug, value_slug in _wanted_options(publication, partial=partial):
                offered = bool(_named(types, "name", kind_slug))
                # C411 dropped the « Qualité » type: what the catalogue no longer offers is not sent, and
                # what it still offers needs a value, else the quality is unknown.
                if kind_slug == _DROPPABLE and not offered:
                    continue
                if kind_slug == _DROPPABLE and not value_slug and not partial:
                    quality_unknown = True
                    continue
                # A draft names only what the catalogue holds; the rest is left to the person on the site.
                if partial and not (offered and _named(_only(types, "name", kind_slug)["values"], "value", value_slug)):
                    continue
                kind = _only(types, "name", kind_slug)
                identifier = int(_only(kind["values"], "value", value_slug)["id"])
                options[str(int(kind["id"]))] = [identifier] if kind["allowsMultiple"] else identifier
        except Exception as exc:  # noqa: BLE001 — whatever went wrong, the rules are not read
            log.warning("api.tracker.c411_publish.rules_unread", path=path, error=type(exc).__name__)
        else:
            if quality_unknown:
                raise QualityUnknown(f"{_PROVIDER}: quality_unknown")
            return options
        # Raised outside the handler, so that no ``__context__`` keeps the request and its key.
        raise RulesUnread(f"{_PROVIDER}: options unread")
