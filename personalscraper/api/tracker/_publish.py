"""The publisher's contract: what a tracker that takes uploads offers.

A publisher is a capability apart from a tracker's search client, with its own key and its own
transport. Its one irreversible act, :meth:`TorrentPublisher.send`, goes through
:meth:`~personalscraper.api.transport._http.HttpTransport.post_form_once`: one request, never
retried. What it answers is read as:

* a :class:`Published` — the tracker took it;
* :class:`Refused` — it did not, and :func:`clean_words` made its reason fit to show;
* :class:`NotSent` — nothing left, :class:`RulesUnread` when the tracker's rules could not be read;
* :class:`Unanswered` — it may be online.

A tracker that keeps drafts also offers :class:`DraftKeeper`, apart: one that has none has no such
methods, and nothing asks them. Its two writes go through
:meth:`~personalscraper.api.transport._http.HttpTransport.json_once`.

A tracker that can say whether it lists a torrent offers :class:`HashAsker`, apart too: an unanswered
sending is asked of it by hash.

C411's is :mod:`~personalscraper.api.tracker.c411_publish`, v3x's :mod:`~personalscraper.api.tracker.v3x_publish`,
digitalcore's :mod:`~personalscraper.api.tracker.digitalcore_publish`, draupnirr's
:mod:`~personalscraper.api.tracker.draupnirr_publish`.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from personalscraper.api.transport._http import FormAnswer, NotSent, Unanswered

_INFO_HASH = re.compile(r"[0-9a-fA-F]{40}")

#: Longest text kept of what a tracker wrote.
_MAX_WORDS = 300

#: Elements whose content is not words, comments included; an unterminated one runs to the end.
_UNREAD = re.compile(r"<(script|style)\b.*?(?:</\1\s*>|\Z)|<!--.*?(?:-->|\Z)", re.IGNORECASE | re.DOTALL)
#: A tag that separates words, as a browser shows it.
_BLOCK_TAG = re.compile(
    r"</?(?:address|article|blockquote|body|br|div|dd|dl|dt|footer|h[1-6]|head|header|hr|html|li|main|nav|ol|p|pre"
    r"|section|table|tbody|td|th|thead|title|tr|ul)\b[^<>]*>",
    re.IGNORECASE,
)
#: Any other tag, or the start of one cut at the end. A ``<`` followed by a space is a sentence's.
_TAG = re.compile(r"<[A-Za-z/!?][^<>]*(?:>|\Z)")
#: Anything with a scheme and ``//``, a magnet link, or a bare ``www.`` address. The lookbehind
#: starts a scheme only at the head of its run, which keeps a long unbroken word linear.
_URL = re.compile(r"(?:(?<![a-z0-9+.-])[a-z0-9+.-]*://|magnet:|\bwww\.)\S*", re.IGNORECASE)


@dataclass(frozen=True)
class PublicationRules:
    """What a tracker asks of a torrent before it looks at it.

    Attributes:
        source_tag: The ``source`` written in the torrent's ``info``: it makes the hash the
            tracker's own.
        piece_sizes: The piece length by total size, as ``(size below which, piece length)`` in
            bytes, in ascending order; the last bound is ``None``.
        max_torrent_bytes: Largest ``.torrent`` accepted.
        max_nfo_bytes: Largest NFO accepted, and largest MediaInfo report.
        seeds_first: The torrent must already be shared when it is submitted.
        description_language: The language the tracker's description is written in.
    """

    source_tag: str
    piece_sizes: tuple[tuple[int | None, int], ...]
    max_torrent_bytes: int
    max_nfo_bytes: int
    seeds_first: bool
    description_language: str = "fr"


@dataclass(frozen=True)
class AudioTrack:
    """One audio track of the release's main video, as its container names it.

    Attributes:
        lang: The container's language tag (``fr``, ``fr-FR``, ``fra``…), ``None`` when it names none.
        title: The track's title (``French (France) AD``…), ``None`` when it has none.
        codec: The codec, as MediaInfo names it (``A_EAC3``, ``E-AC-3``, ``mp4a-40-2``…).
        channels: The number of channels.
    """

    lang: str | None
    title: str | None
    codec: str | None
    channels: int | None


@dataclass(frozen=True)
class Publication:
    """Everything one publication sends: the sheet's content, then the torrent built from it.

    The sheet is checked before the files are read, so the torrent is absent until then.

    Attributes:
        title: The release's name: its original one, or the one the tracker's naming rules asked for.
        category: The library's category of the medium; the publisher maps it to the tracker's.
        language: The name's language tag (``MULTI``, ``VFF``, ``VOSTFR``…).
        source: The name's source tag (``WEB-DL``, ``BluRay``…).
        resolution: The name's resolution tag, when it has one.
        nfo: The NFO's content.
        description: The description, in the tracker's format.
        files: Each file's name and size, in the torrent's order.
        season: The season of a series, else ``None``.
        episode: The episode, ``None`` for a whole season or a film.
        torrent: The ``.torrent``. Its announce URL carries the passkey: left out of the ``repr``.
        audio: The main video's audio tracks, in the container's order, for a tracker whose naming rules
            ask what they hold.
        mediainfo: MediaInfo's text report of the main video, its folders removed; empty when it cannot be
            read. It goes beside the NFO, which is often the release's own and no technical report.
        poster_url: A direct link to the medium's poster, on a host the trackers' presentations may show; ``None``
            when the library names none. The description already shows it; a tracker's own cover field takes it too.
        tmdb_id: The medium's TMDB id as the library holds it, ``None`` when it has none; a tracker that asks a link
            to the medium's page makes it from this.
        imdb_id: The medium's IMDb id (``tt0133093``), ``None`` when the library has none.
    """

    title: str
    category: str
    language: str
    source: str
    resolution: str | None
    nfo: bytes = field(repr=False)
    description: str
    files: tuple[tuple[str, int], ...]
    season: int | None = None
    episode: int | None = None
    torrent: bytes | None = field(default=None, repr=False)
    audio: tuple[AudioTrack, ...] = ()
    mediainfo: str = field(default="", repr=False)
    poster_url: str | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None


@dataclass(frozen=True)
class Published:
    """The tracker took the torrent. Either field is ``None`` when its answer did not say.

    Attributes:
        site_id: The tracker's identifier of the torrent.
        info_hash: The hash the tracker gives it, which differs from ours when it rewrites it.
    """

    site_id: str | None = None
    info_hash: str | None = None


class Refused(Exception):
    """The tracker did not take the torrent: it is known not to be online.

    Attributes:
        words: What the tracker wrote, already through :func:`clean_words`.
    """

    def __init__(self, words: str) -> None:
        """Keep the tracker's words.

        Args:
            words: What the tracker wrote, cleaned.
        """
        super().__init__(words)
        self.words = words


class RulesUnread(NotSent):
    """The tracker's rules could not be read just before the sending, so nothing was sent."""


@runtime_checkable
class CategoryNamer(Protocol):
    """Capability — say a library category in the tracker's own words, for the sheet the person reads."""

    def category_words(self, category: str) -> str | None:
        """Return what a library category is sent as; ``None`` when the tracker takes no such category."""
        ...


@runtime_checkable
class ReleaseNamer(Protocol):
    """Capability — name a release as the tracker's naming rules ask, from what its files hold."""

    def release_name(self, publication: Publication) -> str:
        """Return the name the tracker asks for, as far as the files say it; the release's own otherwise."""
        ...


@runtime_checkable
class TorrentPublisher(Protocol):
    """Capability — publish a torrent on a tracker, in the account's name."""

    @property
    def rules(self) -> PublicationRules:
        """Return what the tracker asks of a torrent."""
        ...

    def announce_url(self) -> str:
        """Return the announce URL, passkey included. It is never logged nor stored."""
        ...

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Return the issue codes this tracker adds for a sheet; empty when it can be sent.

        It may read the tracker's rules, unless ``read_rules`` is ``False`` (the sheet is already
        blocked); it never sends anything.
        """
        ...

    def send(self, publication: Publication) -> Published:
        """Send the publication, once.

        Raises:
            Refused: The tracker did not take it.
            NotSent: Nothing left.
            Unanswered: No usable answer came back.
        """
        ...

    def fetch(self, published: Published) -> bytes:
        """Download the tracker's own ``.torrent``, for a site that rewrites it."""
        ...


@runtime_checkable
class HashAsker(Protocol):
    """Capability — ask the tracker whether it lists a torrent, by its info-hash (K7 DESIGN § 2.6)."""

    def ask_by_hash(self, info_hash: str) -> Published | None:
        """Return the tracker's sheet of that torrent, ``None`` when it says it has none.

        It is asked of a sending that had no answer: « it is there » makes the publication ``sent``. Anything
        it cannot say, a refused key, a busy site or an answer not understood, is an exception and proves nothing.

        Args:
            info_hash: The 40 hexadecimal digits of the hash, in either case.

        Returns:
            What the tracker holds of it, ``None`` when it lists nothing a person could see.

        Raises:
            ValueError: The value is not an info-hash, or the answer is not understood.
            NotSent: Nothing left.
            Exception: The tracker did not answer, or refused.
        """
        ...


@dataclass(frozen=True)
class Draft:
    """A draft a tracker keeps.

    Attributes:
        id: The tracker's identifier of it; ``None`` only when the answer to a saving gave none.
        title: Its title as the tracker holds it.
    """

    id: str | None
    title: str


@runtime_checkable
class DraftKeeper(Protocol):
    """Capability — keep a publication on a tracker as a draft, in the account's name, public to no one."""

    @property
    def max_drafts(self) -> int:
        """Return how many drafts the account may have there."""
        ...

    def drafts(self) -> tuple[Draft, ...]:
        """Return the account's drafts.

        Raises:
            Exception: The list could not be read or understood: it then proves nothing.
        """
        ...

    def save_draft(self, publication: Publication) -> Draft:
        """Save the publication as a draft, once. An empty field, or no resolution, is left out.

        Raises:
            Refused: The tracker did not take it.
            NotSent: Nothing left.
            Unanswered: No usable answer came back.
        """
        ...

    def delete_draft(self, draft_id: str) -> bool:
        """Delete one draft; ``False`` when there is no such draft.

        Raises:
            Refused: The tracker would not.
            NotSent: Nothing left.
            Unanswered: No usable answer came back.
        """
        ...

    def draft_url(self, draft_id: str | None) -> str:
        """Return the draft's page on the site, or the page of the drafts."""
        ...


def _printable(text: str) -> str:
    """Turn line breaks and tabs into spaces and drop every other control or invisible character."""
    spaced = re.sub(r"\s", " ", text)
    return "".join(char for char in spaced if not unicodedata.category(char).startswith("C"))


def clean_words(text: str, secrets: Iterable[str]) -> str:
    """Make what a tracker wrote fit to store and show.

    Markup, control characters, URLs and the known secrets are removed, in that order, so that a
    secret split by a tag or an invisible character is whole again when it is looked for. The cut
    to 300 characters comes last: it can leave no piece of what was removed.

    Args:
        text: The tracker's words, or its whole answer.
        secrets: Every secret the request carried.

    Returns:
        Plain text on one line, 300 characters at most.
    """
    # An inline tag leaves nothing behind: it may sit in the middle of a word, or of a secret.
    words = _TAG.sub("", _BLOCK_TAG.sub(" ", _UNREAD.sub(" ", html.unescape(text))))
    words = _URL.sub(" ", _printable(words))
    # Longest first: a secret inside another must not leave the rest of it behind.
    for secret in sorted(filter(None, secrets), key=len, reverse=True):
        words = re.sub(re.escape(secret), " ", words, flags=re.IGNORECASE)
    return " ".join(words.split())[:_MAX_WORDS].rstrip()


def answered_json(body: str) -> Any:
    """Decode a tracker's answer, ``None`` when it is not JSON."""
    try:
        return json.loads(body)
    except ValueError:
        return None


def said_words(body: str, keys: Iterable[str]) -> str:
    """Return what a refusal says.

    Args:
        body: The answer's body.
        keys: Where the tracker writes its sentence, the first it fills read.

    Returns:
        Its sentence, whether the answer is one or holds one; else the whole body.
    """
    answer = answered_json(body)
    if isinstance(answer, str) and answer:
        return answer
    if isinstance(answer, dict):
        for key in keys:
            said = answer.get(key)
            if isinstance(said, str) and said:
                return said
    return body


def not_taken(provider: str, answer: FormAnswer, words: str, secrets: Iterable[str | None]) -> Refused | Unanswered:
    """Say what a writing's answer that is no 2xx is: a refusal, with the tracker's words, or no usable answer.

    Args:
        provider: The transport's name.
        answer: The answer.
        words: What it says, as the tracker writes it.
        secrets: Every secret the request carried, taken out of the words.

    Returns:
        The exception to raise: a 4xx says that nothing is online, a 3xx or a 5xx does not.
    """
    if 400 <= answer.status < 500:
        return Refused(clean_words(words, [secret for secret in secrets if secret]))
    return Unanswered(f"{provider}: status {answer.status}")


def ready_to_send(provider: str, publication: Publication, issues: Iterable[str]) -> bytes:
    """Return the torrent of a publication that nothing stops.

    Args:
        provider: The transport's name.
        publication: The publication.
        issues: What stops it.

    Returns:
        The torrent.

    Raises:
        ValueError: It is not built.
        NotSent: Something stops it.
    """
    if publication.torrent is None:
        raise ValueError("the torrent is not built")
    if said := ", ".join(issues):
        raise NotSent(f"{provider}: {said}")
    return publication.torrent


def info_hash_of(value: object) -> str | None:
    """Return an info-hash in lower case, ``None`` when the value is not 40 hexadecimal digits."""
    return value.lower() if isinstance(value, str) and _INFO_HASH.fullmatch(value) else None


def nfo_text(data: bytes) -> str:
    """Read an NFO as text: UTF-8, else the DOS code page the scene's banners are drawn in."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp437", "replace")


__all__ = [
    "AudioTrack",
    "CategoryNamer",
    "Draft",
    "DraftKeeper",
    "HashAsker",
    "NotSent",
    "Publication",
    "PublicationRules",
    "Published",
    "Refused",
    "ReleaseNamer",
    "RulesUnread",
    "TorrentPublisher",
    "Unanswered",
    "answered_json",
    "clean_words",
    "info_hash_of",
    "nfo_text",
    "not_taken",
    "ready_to_send",
    "said_words",
]
