#!/usr/bin/env python3
"""Probe C411's upload drafts and record their shape — run by the operator, never by a session.

C411 documents the five draft calls, and neither the names of their body nor their answers
(``docs/reference/c411-api.md`` « Drafts »). This script reads them with the operator's upload key,
which no agent ever sees, and records what a client needs to be written from.

**What it writes**, one file per answer: the field names, each value's type and length, and the
few values on an allow-list (the title the probe itself uses, category and option ids, the
description's format, a status, dates, the public catalogue of options, the site's words on a
refusal). No file's content, no account's identity, no passkey. Of a ``.torrent`` it says its
info-hash, ``private``, ``source`` and whether an announce is there. A key may be a map's, and so an
identity: it is written only when it is made of the words of field names (:data:`_FIELD_WORDS`), is an
option type's number under ``options``, or is a name given on the command line; any other, and one
that is a dropped value, reads ``DROPPED_KEY<n>``.

**The final scan** is ``capture-tracker-sample.py``'s: every known secret, and every announce met
in a ``.torrent``, is redacted then looked for again, as written and decoded; a dropped value that
reappears in a kept one refuses the same way. A refusal writes nothing at all.

**What it asks.** The key travels in a header, never in an address and never on screen. Only the
drafts (``/api/user/drafts``) and one sub-category's options are called, never the upload.

- ``--read``: the list, the draft titled :data:`HIS_TITLE`, the options of its sub-category.
  ``GET`` only. With ``--draft-id`` and a draft that is gone, it records what that answers.
- ``--round-trip``: two copies of that draft under other titles, one whole and one without the
  names given by ``--without``. Each is read back, compared field by field, then deleted by the id
  its own creation gave. The draft that was read is never changed nor deleted.

**Whatever ends a round trip** once a creation may have left (Ctrl-C, a termination, a closed
terminal, a lost answer, a fault): the copy is deleted by the id its creation gave, else « CHECK THE
SITE » says which title to look for; and what was recorded is still written.

**No name is guessed**: a copy sends the names given by ``--send``, which must be in the draft as
read, and those given by ``--set`` or ``--set-file``, taken from what the site's own page sends.
A dotted name (``nfo.name``) is a field inside a field.

Usage (his hand only):
    python scripts/probe-c411-drafts.py --env <path of .env> --read [--draft-id <id>]
    python scripts/probe-c411-drafts.py --env <path of .env> --round-trip --send <names> --without <names>
        [--set <name>=<text>] [--set-file <name>=<path>]
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import copy
import importlib.util
import json
import re
import signal
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from personalscraper.api.torrent._base import _bencode_end, _bencode_info_hash, _bencode_int, _bencode_str
from personalscraper.api.tracker._publish import clean_words


def _capture_script() -> Any:
    """Loads ``capture-tracker-sample.py``, whose redaction and final scan this probe shares.

    Returns:
        The loaded module.
    """
    path = Path(__file__).with_name("capture-tracker-sample.py")
    spec = importlib.util.spec_from_file_location("capture_tracker_sample_for_probe", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while the class is built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


capture = _capture_script()

BASE_URL = "https://c411.org"
KEY_ENV = "C411_UPLOAD_API_KEY"
#: The title the operator gives the draft he makes by hand, and how the probe finds it.
HIS_TITLE = "TEST BROUILLON TORRENTMATE"  # french-ok: the title the operator types on the site
#: The whole copy's title.
COPY_TITLE = f"{HIS_TITLE} COPIE"  # french-ok: a title the operator looks for on the site
#: The title of the copy without category, language and quality.
BARE_TITLE = f"{HIS_TITLE} SANS CHOIX"  # french-ok: a title the operator looks for on the site
#: How many entries of a list are written: the catalogue has thousands of episode values.
LIST_KEPT = 40
SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "reference" / "_samples" / "c411"

_DRAFTS = "/api/user/drafts"
_ONE = "/api/user/drafts/{id}"
_OPTIONS = "/api/categories/{subcategory}/options"
#: « Film », the sub-category asked when the draft names none (``docs/reference/c411-api.md``).
_FILM = 6
_TIMEOUT: tuple[float, float] = (5.0, 60.0)
#: What a draft identifier may be: one path segment, nothing that reaches another path.
_DRAFT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
#: What a field name looks like.
_FIELD_NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
#: The words of a name written in camel case or with separators.
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
#: The words field names are made of. A key with any other word may be a person's, and is not written.
_FIELD_WORDS = frozenset(
    """
    allows announce anonymous at author avatar base bbcode binary blocked body by cat categories category
    certified code content count created current data date deleted description display download draft drafts
    encoded episode error errors expires field fields file filename files first form format genre genres group
    has hash html id ids image imdb info is items json justification kind label language last length level
    limit list media message meta mime modified more multiple name next nfo note of offset option options order
    original owner page pages pagination payload per poster presentation prev private quality raw rawg required
    result results role season size slot slug sort source standard status string sub subcategory success tags
    team template text title tmdb torrent tpdb total type updated upload uploaded uploader url user username
    value values version year
    """.split()
)
_DATE_NAME = re.compile(r"(?:created|updated|modified|expires|deleted)_?(?:at)?|date", re.IGNORECASE)
_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?")
_NUMBER_NAMES = frozenset({"categoryId", "subcategoryId", "total", "count", "page", "limit"})
_TEXT_NAMES = frozenset({"descriptionFormat", "status"})
_REFUSAL_NAMES = frozenset({"statusCode", "statusMessage", "message", "error", "code"})
#: The public catalogue of options: nothing of an account is in it.
_CATALOGUE_NAMES = frozenset({"id", "name", "slug", "value", "allowsMultiple", "isRequired", "sortOrder"})
_OPAQUE = re.compile(r"[A-Za-z0-9]{16,}")
_PROBE_TITLES = frozenset({HIS_TITLE, COPY_TITLE, BARE_TITLE})
_ABSENT = object()


@dataclass(frozen=True)
class _Answer:
    """One answer of the site.

    Attributes:
        status: The HTTP status.
        content_type: The ``Content-Type`` header.
        body: The parsed JSON, ``None`` for an empty body, a placeholder for one that is not JSON.
    """

    status: int
    content_type: str
    body: Any

    @property
    def ok(self) -> bool:
        """Says whether the status is a success."""
        return 200 <= self.status < 300


def _torrent_bytes(text: str) -> bytes | None:
    """Decodes a text that holds a ``.torrent`` in base64, with or without a ``data:`` head.

    Args:
        text: A value of an answer or of a body.

    Returns:
        The torrent's bytes, ``None`` when the text holds none.
    """
    payload = text.split(",", 1)[1] if text.startswith("data:") and "," in text else text
    try:
        data = base64.b64decode("".join(payload.split()), validate=True)
        _bencode_info_hash(data)
    except Exception:  # noqa: BLE001 — anything that does not read as a torrent is a plain text
        return None
    return data


def _entries(data: bytes, pos: int) -> list[tuple[bytes, int]]:
    """Lists a bencoded dictionary's keys and where each value starts.

    Args:
        data: The bencode.
        pos: Where the dictionary starts.

    Returns:
        ``(key, value's position)`` pairs.
    """
    entries: list[tuple[bytes, int]] = []
    pos += 1
    while pos < len(data) and data[pos : pos + 1] != b"e":
        key, value = _bencode_str(data, pos)
        entries.append((key, value))
        pos = _bencode_end(data, value)
    return entries


def _strings(data: bytes, pos: int) -> list[str]:
    """Collects every string of a bencoded value, lists walked.

    Args:
        data: The bencode.
        pos: Where the value starts.

    Returns:
        The strings.
    """
    if data[pos : pos + 1] != b"l":
        return [_bencode_str(data, pos)[0].decode(errors="replace")]
    found: list[str] = []
    pos += 1
    while data[pos : pos + 1] != b"e":
        found += _strings(data, pos)
        pos = _bencode_end(data, pos)
    return found


def _torrent_facts(data: bytes) -> tuple[dict[str, Any], list[str]]:
    """Says what may be said of a ``.torrent``, and names what of it is secret.

    Args:
        data: The torrent.

    Returns:
        Its info-hash, ``private``, ``source`` and whether an announce is there; then the announce
        addresses and their opaque segments, which carry a passkey.
    """
    top = dict(_entries(data, 0))
    info = dict(_entries(data, top[b"info"]))
    announces = [url for key in (b"announce", b"announce-list") if key in top for url in _strings(data, top[key])]
    facts = {
        "info_hash": _bencode_info_hash(data),
        "private": b"private" in info and _bencode_int(data, info[b"private"])[0] == 1,
        "source": _bencode_str(data, info[b"source"])[0].decode(errors="replace") if b"source" in info else None,
        "announce": any(announces),
    }
    secrets = [part for url in announces if url for part in (url, *_OPAQUE.findall(url))]
    return facts, secrets


def _is_field_name(name: str, given: frozenset[str] | set[str]) -> bool:
    """Says whether a key may be written: a name that cannot hold an identity.

    Args:
        name: The key.
        given: The names given on the command line.

    Returns:
        ``True`` when it was given, or every word of it is a word of field names.
    """
    if not _FIELD_NAME.fullmatch(name):
        return False
    if name in given:
        return True
    words = [word.lower() for word in _WORD.findall(name)]
    # A number alone is an identifier; « base64 » is the only one a name carries.
    return any(word.isalpha() for word in words) and all(word in _FIELD_WORDS or word == "64" for word in words)


class _Shape:
    """Reduces one JSON value to names, types, lengths and allow-listed values."""

    def __init__(self, secrets: list[str], given: set[str], *, catalogue: bool = False, refusal: bool = False) -> None:
        """Starts an empty reduction.

        Args:
            secrets: Every known secret; an announce met in a torrent is added to it.
            given: The names given on the command line.
            catalogue: The value is the public catalogue of options.
            refusal: The value is the site's words on a refusal.
        """
        self.secrets = secrets
        self.given = given
        self.catalogue = catalogue
        self.refusal = refusal
        #: Each kept text with the name that holds it.
        self.kept: list[tuple[str, str]] = []
        self.dropped: set[str] = set()

    def reduce(self, body: Any) -> Any:
        """Reduces a whole body, then hides the keys that may not be written.

        Args:
            body: A parsed JSON value.

        Returns:
            The same structure with what may be written.
        """
        return self._hide(self._walk(body, ()), ())

    def _hide(self, node: Any, path: tuple[str, ...]) -> Any:
        """Renames each key that may hold an identity, or that is a dropped value.

        Args:
            node: A reduced value.
            path: Its key path.

        Returns:
            The node, each such key ``DROPPED_KEY<n>``.
        """
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for key, value in node.items():
                # Under ``options``, a short number is an option type of the public catalogue.
                option = "options" in path and key.isdigit() and len(key) <= 6
                written = (option or _is_field_name(key, self.given)) and key not in self.dropped
                out[key if written else f"DROPPED_KEY{len(out)}"] = self._hide(value, (*path, key))
            return out
        if isinstance(node, list):
            return [self._hide(value, path) for value in node]
        return node

    def _allowed(self, path: tuple[str, ...], value: str | int | float) -> bool:
        """Says whether a leaf is on the allow-list.

        Args:
            path: The key path, list positions left out.
            value: The leaf.

        Returns:
            ``True`` when it may be written.
        """
        name = path[-1] if path else ""
        number = not isinstance(value, str) or value.isdigit()
        if self.catalogue:
            return name in _CATALOGUE_NAMES
        if "options" in path and number:
            return True
        if name in _NUMBER_NAMES:
            return number
        if _DATE_NAME.fullmatch(name):
            return number or bool(_DATE_TEXT.fullmatch(str(value)))
        if self.refusal and name in _REFUSAL_NAMES:
            return True
        return name in _TEXT_NAMES

    def _walk(self, node: Any, path: tuple[str, ...]) -> Any:
        """Reduces one node.

        Args:
            node: A parsed JSON value.
            path: Its key path.

        Returns:
            The reduced node.
        """
        if node is None or isinstance(node, bool):
            return node
        if isinstance(node, dict):
            return {str(key): self._walk(value, (*path, str(key))) for key, value in node.items()}
        if isinstance(node, list):
            kept = [self._walk(value, path) for value in node[:LIST_KEPT]]
            return kept + ([f"<{len(node) - LIST_KEPT} more>"] if len(node) > LIST_KEPT else [])
        if isinstance(node, str):
            return self._text(node, path)
        if self._allowed(path, node):
            return node
        return f"<{type(node).__name__}:{len(str(node))}>"

    def _text(self, text: str, path: tuple[str, ...]) -> Any:
        """Reduces a text: a torrent to its facts, a JSON text to its shape, else its length.

        Args:
            text: The leaf.
            path: Its key path.

        Returns:
            What may be written of it.
        """
        if text in _PROBE_TITLES:
            return text
        torrent = _torrent_bytes(text)
        if torrent is not None:
            facts, secrets = _torrent_facts(torrent)
            self.secrets += secrets
            if facts["source"]:
                self.kept.append(("source", facts["source"]))
            return {"base64": len(text), "torrent": facts}
        if text[:1] in ("{", "["):
            try:
                parsed = json.loads(text)
            except ValueError:
                pass
            else:
                return {"json_text": self._walk(parsed, path)}
        if self._allowed(path, text):
            words = clean_words(text, self.secrets) if self.refusal else text
            self.kept.append((path[-1], words))
            return words
        if len(text) >= capture._MIN_DROPPED_SCAN:
            self.dropped.add(text)
        return f"<str:{len(text)}>"


def _value_at(node: Any, name: str) -> Any:
    """Reads a dotted name in a JSON object.

    Args:
        node: The object.
        name: The name.

    Returns:
        The value, ``_ABSENT`` when there is none.
    """
    for part in name.split("."):
        if not isinstance(node, dict) or part not in node:
            return _ABSENT
        node = node[part]
    return node


def _put(body: dict[str, Any], name: str, value: Any) -> None:
    """Writes a dotted name in a JSON object.

    Args:
        body: The object.
        name: The name.
        value: The value.
    """
    *parents, last = name.split(".")
    for part in parents:
        body = body.setdefault(part, {})
    body[last] = value


def _drop(body: dict[str, Any], name: str) -> None:
    """Removes a dotted name from a JSON object.

    Args:
        body: The object.
        name: A name that is in it.
    """
    *parents, last = name.split(".")
    for part in parents:
        body = body[part]
    body.pop(last, None)


def _same(sent: Any, read: Any) -> bool:
    """Compares one field sent with the one read back; torrents by their bytes.

    Args:
        sent: What the copy sent.
        read: What the site gave back.

    Returns:
        ``True`` when they are the same.
    """
    if isinstance(sent, str) and isinstance(read, str):
        first, second = _torrent_bytes(sent), _torrent_bytes(read)
        if first is not None and second is not None:
            return first == second
    return bool(sent == read)


def _draft_object(body: Any) -> dict[str, Any]:
    """Returns the object that holds a draft's fields, inside ``data`` when there is one.

    Args:
        body: An answer's body.

    Returns:
        The object, empty when the body has none.
    """
    if not isinstance(body, dict):
        return {}
    data = body.get("data")
    return data if isinstance(data, dict) else body


def _objects(node: Any) -> list[dict[str, Any]]:
    """Lists every object of a JSON value.

    Args:
        node: The value.

    Returns:
        The objects.
    """
    if isinstance(node, dict):
        return [node, *(found for value in node.values() for found in _objects(value))]
    if isinstance(node, list):
        return [found for value in node for found in _objects(value)]
    return []


def _identifier(value: Any) -> str | None:
    """Reads a draft identifier fit to be a path segment.

    Args:
        value: What an answer gave as an id.

    Returns:
        Its text, ``None`` when it is not one.
    """
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    return str(value) if _DRAFT_ID.fullmatch(str(value)) else None


class _Probe:
    """One run: the calls made, and what will be written of their answers."""

    def __init__(self, env: Mapping[str, str | None], session: Any, say: Callable[[str], None]) -> None:
        """Takes the key from the env file's values.

        Args:
            env: The values of the ``.env`` named on the command line.
            session: The HTTP session (a stub in tests).
            say: Where progress goes; it never receives a value of an answer.

        Raises:
            capture.CaptureError: The upload key is not set.
        """
        key = env.get(KEY_ENV)
        if not key:
            raise capture.CaptureError(f"{KEY_ENV} is not set in the env file")
        self.key = key
        self.secrets = [key, *(env.get(name) or "" for name in sorted(capture.secret_envs()))]
        self.session = session
        self.say = say
        #: The names given on the command line, which may be written as they are.
        self.given: set[str] = set()
        #: What each file will hold, rendered at the end so that every secret met is looked for.
        self.records: list[tuple[str, Callable[[], tuple[dict[str, Any], list[_Shape]]]]] = []

    def call(self, method: str, template: str, *, body: Any = None, **segments: Any) -> _Answer:
        """Makes one request, redirects refused.

        Args:
            method: The HTTP method.
            template: One of the three paths.
            body: A JSON body.
            **segments: The path's segments.

        Returns:
            The answer.

        Raises:
            capture.CaptureError: No answer; the key-bearing exception is not chained.
        """
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.key}"}
        try:
            response = self.session.request(
                method,
                BASE_URL + template.format(**segments),
                headers=headers,
                json=body,
                timeout=_TIMEOUT,
                allow_redirects=False,
            )
        except Exception as exc:  # noqa: BLE001 — a key-bearing frame must not escape
            raise capture.CaptureError(f"{method} {template} got no answer: {type(exc).__name__}") from None
        self.say(f"{method} {template}: {response.status_code}")
        try:
            parsed = json.loads(response.text) if response.text.strip() else None
        except ValueError:
            parsed = f"<not JSON, {len(response.text)} characters>"
        return _Answer(response.status_code, response.headers.get("Content-Type", ""), parsed)

    def record(self, name: str, request: str, answer: _Answer, *, catalogue: bool = False, **extra: Any) -> None:
        """Keeps one answer to be written.

        Args:
            name: The file's stem.
            request: The method and the path's template.
            answer: The answer.
            catalogue: The body is the public catalogue of options.
            **extra: Other entries of the file, made of names only.
        """

        def render() -> tuple[dict[str, Any], list[_Shape]]:
            shape = _Shape(self.secrets, self.given, catalogue=catalogue and answer.ok, refusal=not answer.ok)
            head = {"request": request, "status": answer.status, "content_type": answer.content_type}
            return {**head, **extra, "body": shape.reduce(answer.body)}, [shape]

        self.records.append((f"{name}.json", render))

    def record_sent(self, name: str, body: dict[str, Any]) -> None:
        """Keeps the shape of a body about to be sent.

        Args:
            name: The file's stem.
            body: The body.
        """
        held = copy.deepcopy(body)

        def render() -> tuple[dict[str, Any], list[_Shape]]:
            shape = _Shape(self.secrets, self.given)
            return {"request": f"POST {_DRAFTS}", "body": shape.reduce(held)}, [shape]

        self.records.append((f"{name}.json", render))

    def record_compared(self, name: str, sent: dict[str, Any], names: Sequence[str], read: dict[str, Any]) -> None:
        """Keeps what a copy read back says of each field sent.

        Args:
            name: The file's stem.
            sent: The body sent.
            names: The dotted names it sent.
            read: The draft's object as read back.
        """
        fields = {
            one: "absent"
            if _value_at(read, one) is _ABSENT
            else "same"
            if _same(_value_at(sent, one), _value_at(read, one))
            else "differs"
            for one in names
        }
        sent_roots = {one.split(".")[0] for one in names}
        added = sorted(key for key in read if key not in sent_roots and _is_field_name(key, self.given))
        self.records.append((f"{name}.json", lambda: ({"fields": fields, "not_sent": added}, [])))

    def write(self, out_dir: Path) -> None:
        """Renders, scans, then writes every record: all of them, or none.

        Args:
            out_dir: The samples' directory.

        Raises:
            capture.RedactionLeak: A secret or a dropped value survived; nothing is written.
        """
        rendered = [(name, *render()) for name, render in self.records]
        files: list[tuple[str, str]] = []
        for name, content, shapes in rendered:
            text = capture.redact(json.dumps(content, indent=2, ensure_ascii=False) + "\n", self.secrets)
            capture.check(text, self.secrets, name)
            for shape in shapes:
                for field, kept in shape.kept:
                    if any(dropped in view for dropped in shape.dropped for view in capture._views(kept)):
                        raise capture.RedactionLeak(
                            f"a dropped value reappears at « {field} » in {name}; nothing written"
                        )
            files.append((name, text))
        if not files:
            return
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, text in files:
            (out_dir / name).write_text(text, encoding="utf-8")
        self.say(f"recorded {len(files)} files in {out_dir}")

    # -- the two modes ------------------------------------------------------

    def listing(self, name: str) -> _Answer:
        """Reads and records the list of drafts.

        Args:
            name: The file's stem.

        Returns:
            The answer.

        Raises:
            capture.CaptureError: The list was refused.
        """
        answer = self.call("GET", _DRAFTS)
        self.record(name, f"GET {_DRAFTS}", answer)
        if not answer.ok:
            raise capture.CaptureError(f"the list was refused with {answer.status}")
        return answer

    def find(self, listed: _Answer) -> str:
        """Finds the draft titled :data:`HIS_TITLE` in the list.

        Args:
            listed: The list's answer.

        Returns:
            Its identifier.

        Raises:
            capture.CaptureError: There is not exactly one, or it has no ``id``.
        """
        found = [one for one in _objects(listed.body) if HIS_TITLE in one.values()]
        identifier = _identifier(found[0].get("id")) if len(found) == 1 else None
        if identifier is None:
            raise capture.CaptureError(
                f"{len(found)} drafts titled « {HIS_TITLE} » with an id wanted exactly one; give --draft-id"
            )
        return identifier

    def read(self, draft_id: str | None, subcategory: int | None) -> int:
        """Reads the list, the draft and its sub-category's options.

        Args:
            draft_id: The draft's identifier, found by its title when ``None``.
            subcategory: The sub-category whose options are asked, the draft's when ``None``.

        Returns:
            The exit code.
        """
        listed = self.listing("drafts-list")
        identifier = draft_id or self.find(listed)
        answer = self.call("GET", _ONE, id=identifier)
        if answer.status == 404:
            # The draft is gone: kept apart from what a draft that is there answered.
            self.records = [("drafts-list-gone.json", self.records[0][1])]
            self.record("drafts-gone", f"GET {_ONE}", answer)
            return 0
        self.record("drafts-read", f"GET {_ONE}", answer)
        if not answer.ok:
            raise capture.CaptureError(f"the draft was refused with {answer.status}")
        named = _identifier(_draft_object(answer.body).get("subcategoryId"))
        wanted = subcategory or (int(named) if named and named.isdigit() else _FILM)
        options = self.call("GET", _OPTIONS, subcategory=wanted)
        self.record("drafts-options", f"GET {_OPTIONS}", options, catalogue=True)
        return 0

    def round_trip(
        self,
        send: Sequence[str],
        without: Sequence[str],
        set_texts: Mapping[str, str],
        set_files: Mapping[str, Path],
        draft_id: str | None,
    ) -> int:
        """Creates two copies of the draft, reads each back, compares and deletes it.

        Args:
            send: The names copied from the draft as read.
            without: The names the second copy leaves out.
            set_texts: Names the read does not give, with their text.
            set_files: Names the read does not give, with the file whose bytes they carry.
            draft_id: The draft's identifier, found by its title when ``None``.

        Returns:
            The exit code.

        Raises:
            capture.CaptureError: A name nobody gave, or anything that may have left a copy.
        """
        self.given = {part for name in (*send, *set_texts, *set_files) for part in name.split(".")}
        listed = self.listing("drafts-list-before")
        before = {_identifier(one.get("id")) for one in _objects(listed.body)}
        titles = {value for one in _objects(listed.body) for value in one.values() if isinstance(value, str)}
        if titles & {COPY_TITLE, BARE_TITLE}:
            raise capture.CaptureError("a copy of an earlier run is still there: delete it on the site first")
        identifier = draft_id or self.find(listed)
        answer = self.call("GET", _ONE, id=identifier)
        draft = _draft_object(answer.body)
        if not answer.ok:
            raise capture.CaptureError(f"the draft was refused with {answer.status}")

        unknown = [one for one in send if _value_at(draft, one) is _ABSENT]
        if unknown:
            raise capture.CaptureError(f"not in the draft as read: {', '.join(unknown)}")
        title_names = [one for one in send if _value_at(draft, one) == HIS_TITLE]
        if not title_names:
            raise capture.CaptureError(f"no name of --send holds the title « {HIS_TITLE} »")
        names = [*send, *set_texts, *set_files]
        stray = [one for one in without if one not in names or one in title_names]
        if stray:
            raise capture.CaptureError(f"--without names what is not sent, or the title: {', '.join(stray)}")

        whole: dict[str, Any] = {}
        for one in send:
            _put(whole, one, copy.deepcopy(_value_at(draft, one)))
        for one, text in set_texts.items():
            _put(whole, one, text)
        for one, path in set_files.items():
            _put(whole, one, base64.b64encode(path.read_bytes()).decode())

        bare = copy.deepcopy(whole)
        for one in without:
            _drop(bare, one)
        never = before | {identifier}
        for label, title, body, sent in (
            ("copy", COPY_TITLE, whole, names),
            ("bare", BARE_TITLE, bare, [one for one in names if one not in without]),
        ):
            for one in title_names:
                _put(body, one, title)
            self._one_copy(label, title, body, sent, never)

        after = self.call("GET", _DRAFTS)
        left = sorted(
            {value for one in _objects(after.body) for value in one.values() if value in (COPY_TITLE, BARE_TITLE)}
        )
        self.record("drafts-list-after", f"GET {_DRAFTS}", after, left=left)
        if left or not after.ok:
            self.say(f"CHECK THE SITE: the list still holds {', '.join(left) or 'nothing readable'}")
            return 1
        return 0

    def _one_copy(
        self, label: str, title: str, body: dict[str, Any], names: Sequence[str], never: set[str | None]
    ) -> None:
        """Creates one copy, reads it back and deletes it by the id its creation gave.

        Args:
            label: The files' middle name.
            title: The copy's title.
            body: What is sent.
            names: The dotted names sent.
            never: Identifiers that were there before: none of them is ever deleted.

        Raises:
            capture.CaptureError: The copy may be left on the site; nothing else is created.
        """
        left = f"CHECK THE SITE: a draft titled « {title} » may be on C411: delete it on the site"
        self.record_sent(f"drafts-{label}-sent", body)
        created: _Answer | None = None
        try:
            created = self.call("POST", _DRAFTS, body=body)
            self.record(f"drafts-{label}-create", f"POST {_DRAFTS}", created)
            if 400 <= created.status < 500:
                return
            identifier = _own_identifier(created, never)
            if identifier is None:
                raise capture.CaptureError(f"the creation answered {created.status} and no id of its own to delete")
            back = self.call("GET", _ONE, id=identifier)
            self.record(f"drafts-{label}-read", f"GET {_ONE}", back)
            if back.ok:
                self.record_compared(f"drafts-{label}-compare", body, names, _draft_object(back.body))
        finally:
            # From the POST on, a copy may be on the site: whatever ends this, it is deleted or said.
            if created is None or not 400 <= created.status < 500:
                held = None if created is None else _own_identifier(created, never)
                if held is None:
                    self.say(left)
                else:
                    self._delete(label, held, left)

    def _delete(self, label: str, identifier: str, left: str) -> None:
        """Deletes one copy by its id; an interrupted deletion is asked once more.

        Args:
            label: The files' middle name.
            identifier: The copy's id.
            left: What to say when it may still be there.

        Raises:
            capture.CaptureError: The deletion was refused or got no answer.
        """

        def ask() -> None:
            deleted = self.call("DELETE", _ONE, id=identifier)
            self.record(f"drafts-{label}-delete", f"DELETE {_ONE}", deleted)
            if not deleted.ok:
                raise capture.CaptureError(f"the deletion was refused with {deleted.status}")

        try:
            ask()
        except capture.CaptureError:
            self.say(left)
            raise
        except BaseException:
            # Interrupted: the request may never have left.
            try:
                ask()
            except BaseException:
                self.say(left)
                raise
            raise


def _own_identifier(created: _Answer, never: set[str | None]) -> str | None:
    """Reads the id a creation gave its own draft.

    Args:
        created: The creation's answer.
        never: Identifiers that were there before.

    Returns:
        The id, ``None`` when the creation did not succeed, or gave none of its own.
    """
    identifier = _identifier(_draft_object(created.body).get("id"))
    return identifier if created.ok and identifier not in never else None


def _unbroken(say: Callable[[str], None]) -> Callable[[str], None]:
    """Keeps a closed pipe or a gone terminal from stopping what the run still has to delete.

    Args:
        say: Where the lines go.

    Returns:
        The same, silent when it cannot be written to.
    """

    def said(line: str) -> None:
        with contextlib.suppress(OSError):
            say(line)

    return said


@contextlib.contextmanager
def _terminations_interrupt() -> Iterator[None]:
    """Makes a termination and a closed terminal end the run as Ctrl-C does, through its cleanup.

    Yields:
        Nothing; the previous handlers are put back after.
    """

    def interrupt(_number: int, _frame: object) -> None:
        raise KeyboardInterrupt

    previous = {number: signal.signal(number, interrupt) for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _run(
    env: Mapping[str, str | None],
    session: Any,
    out_dir: Path,
    say: Callable[[str], None],
    act: Callable[[_Probe], int],
) -> int:
    """Runs one mode, then writes what was recorded, whatever ended it.

    Args:
        env: The env file's values.
        session: The HTTP session.
        out_dir: The samples' directory.
        say: Where progress and failures go.
        act: The mode.

    Returns:
        The exit code.
    """
    say = _unbroken(say)
    try:
        probe = _Probe(env, session, say)
    except capture.CaptureError as exc:
        say(f"probe failed: {exc}")
        return 1
    code = 1
    try:
        code = act(probe)
    except capture.CaptureError as exc:
        say(f"probe failed: {exc}")
    except KeyboardInterrupt:
        say("probe interrupted")
    finally:
        try:
            probe.write(out_dir)
        except capture.RedactionLeak as exc:
            say(f"probe failed: {exc}")
            code = 1
    return code


def _wrong_id(draft_id: str | None, say: Callable[[str], None]) -> bool:
    """Refuses a ``--draft-id`` that is not one, before anything is asked.

    Args:
        draft_id: The argument.
        say: Where the refusal goes.

    Returns:
        ``True`` when it was refused.
    """
    if draft_id is None or _DRAFT_ID.fullmatch(draft_id):
        return False
    say("probe failed: --draft-id is the identifier at the end of the draft page's address, nothing else")
    return True


def read(
    env: Mapping[str, str | None],
    *,
    session: Any,
    out_dir: Path,
    draft_id: str | None = None,
    subcategory: int | None = None,
    say: Callable[[str], None] = print,
) -> int:
    """``--read``: the list, the draft and the options. Nothing is written on the site.

    Args:
        env: The env file's values.
        session: The HTTP session.
        out_dir: The samples' directory.
        draft_id: The draft's identifier, found by its title when ``None``.
        subcategory: The sub-category whose options are asked.
        say: Where progress goes.

    Returns:
        The exit code.
    """
    if _wrong_id(draft_id, say):
        return 1
    return _run(env, session, out_dir, say, lambda probe: probe.read(draft_id, subcategory))


def round_trip(
    env: Mapping[str, str | None],
    *,
    session: Any,
    out_dir: Path,
    send: Sequence[str],
    without: Sequence[str],
    set_texts: Mapping[str, str] | None = None,
    set_files: Mapping[str, Path] | None = None,
    draft_id: str | None = None,
    say: Callable[[str], None] = print,
) -> int:
    """``--round-trip``: two copies, each read back, compared and deleted.

    Args:
        env: The env file's values.
        session: The HTTP session.
        out_dir: The samples' directory.
        send: The names copied from the draft as read.
        without: The names the second copy leaves out.
        set_texts: Names the read does not give, with their text.
        set_files: Names the read does not give, with their file.
        draft_id: The draft's identifier, found by its title when ``None``.
        say: Where progress goes.

    Returns:
        The exit code.
    """
    if _wrong_id(draft_id, say):
        return 1
    return _run(
        env,
        session,
        out_dir,
        say,
        lambda probe: probe.round_trip(send, without, set_texts or {}, set_files or {}, draft_id),
    )


def _pairs(parser: argparse.ArgumentParser, values: Sequence[str]) -> dict[str, str]:
    """Splits ``name=value`` arguments.

    Args:
        parser: Whose error ends the run.
        values: The arguments.

    Returns:
        Each name's value.
    """
    split = [value.split("=", 1) for value in values]
    if any(len(one) != 2 or not one[0] for one in split):
        parser.error("--set and --set-file take name=value")
    return {name: value for name, value in split}


def main(argv: list[str] | None = None, *, session: Any = None) -> int:
    """Parses the arguments and runs one mode.

    Args:
        argv: The arguments (``sys.argv[1:]`` when None).
        session: The HTTP session; a real one when None.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", type=Path, required=True, help=f"the .env holding {KEY_ENV}")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--read", action="store_true", help="read the drafts, write nothing on the site")
    mode.add_argument("--round-trip", action="store_true", help="create two copies and delete them")
    parser.add_argument("--draft-id", help="the draft's identifier, when its title does not find it")
    parser.add_argument("--subcategory", type=int, help="whose options --read asks (the draft's by default)")
    parser.add_argument("--send", help="--round-trip: the names copied from the draft, comma-separated")
    parser.add_argument("--without", help="--round-trip: the names the second copy leaves out")
    parser.add_argument("--set", action="append", default=[], help="--round-trip: name=text")
    parser.add_argument("--set-file", action="append", default=[], help="--round-trip: name=path")
    parser.add_argument("--out", type=Path, default=SAMPLES, help="where the records go")
    args = parser.parse_args(argv)
    if args.round_trip and not (args.send and args.without):
        parser.error("--round-trip needs --send and --without")
    set_texts = _pairs(parser, args.set)
    set_files = {name: Path(path) for name, path in _pairs(parser, args.set_file).items()}

    if not args.env.is_file():
        print(f"probe failed: no env file at {args.env}", file=sys.stderr)
        return 1
    missing = [str(path) for path in set_files.values() if not path.is_file()]
    if missing:
        print(f"probe failed: no file at {', '.join(missing)}", file=sys.stderr)
        return 1
    from dotenv import dotenv_values

    env = dotenv_values(args.env, interpolate=False)
    with _terminations_interrupt(), requests.Session() as real:
        used = real if session is None else session
        if args.read:
            return read(env, session=used, out_dir=args.out, draft_id=args.draft_id, subcategory=args.subcategory)
        return round_trip(
            env,
            session=used,
            out_dir=args.out,
            send=args.send.split(","),
            without=args.without.split(","),
            set_texts=set_texts,
            set_files=set_files,
            draft_id=args.draft_id,
        )


if __name__ == "__main__":
    sys.exit(main())
