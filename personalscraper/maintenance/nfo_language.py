"""Rewrite the texts an old fault left in another language in the shows' NFO files.

The TVDB client once read a locale such as ``fr-FR`` as English and wrote English titles and summaries over the
library's language. This pass finds them and puts the provider's text in the configured language
(``scraper.language``) in their place.

NEVER A PERSON'S OWN WORDS. A text is known as the fault's only when it equals what the provider gives in another
language; any other that differs from the library's is taken for a person's edit, left and listed. NOTHING BUT THE
TEXT: the title and summary elements are rewritten in place, every other byte stays, no file is moved or renamed,
no id is touched. The former bytes are kept (``<data_dir>/nfo_language/``, a line per file) before a file is written,
so that the last run can be taken back, and stay until the file has them again or is there and changed by somebody
else. A provider that does not answer leaves its show unread, and it is said.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import time
import xml.parsers.expat
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final, Protocol

import requests

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._tvdb_parsers import map_language
from personalscraper.api.metadata._tvdb_texts import EpisodeText, ProviderText
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.sqlite import SqliteLockError, is_mounted
from personalscraper.core.unread import Unread, UnreadReason
from personalscraper.io_utils import atomic_write_bytes, sync_folder
from personalscraper.lock import library_folder_lock
from personalscraper.logger import get_logger
from personalscraper.maintenance.subtitle_names import _media_of
from personalscraper.scraper.nfo_generator import _strip_title_year
from personalscraper.text_utils import holds_double_encoding

log = get_logger("maintenance.nfo_language")

#: Where each run keeps the former bytes of what it rewrote, under the data folder.
RECORDS_DIR: Final = "nfo_language"
#: The language the fault wrote, whatever the configuration says of a fallback.
_FAULT_LANGUAGE: Final = "eng"
_SHOW_FILE: Final = "tvshow.nfo"

_PROLOG: Final = re.compile(rb"\A(\xef\xbb\xbf)?\s*(<\?xml\s[^>]*\?>)?")
_ENCODING: Final = re.compile(rb"""encoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")
#: The end of the last root: an address a person or a tool wrote after it is no XML, and stays where it is.
_LAST_ROOT: Final = re.compile(rb"\A.*</(?:tvshow|episodedetails)\s*>", re.DOTALL)
#: A whole start tag, quoted attributes and all.
_START_TAG: Final = re.compile(rb"""<[^>"']*(?:(?:"[^"]*"|'[^']*')[^>"']*)*>""")
_WRAPPER: Final = b"<w>"


class Catalogue(Protocol):
    """What the pass asks of TVDB."""

    def series_text(self, series_id: int, language: str | None) -> ProviderText:
        """A series' title and synopsis in one language.

        Args:
            series_id: Its id.
            language: 3-letter code; ``None`` for its default.
        """
        ...

    def episode_texts(self, series_id: int, language: str | None) -> list[EpisodeText]:
        """Its episodes' titles and synopses in one language.

        Args:
            series_id: The series' id.
            language: 3-letter code; ``None`` for its default.
        """
        ...


class Element(StrEnum):
    """The elements whose text is looked at, and no other."""

    TITLE = "title"
    SHOWTITLE = "showtitle"
    PLOT = "plot"
    OUTLINE = "outline"


class NotRewritten(StrEnum):
    """Why a folder or a file keeps what it holds."""

    BUSY = "busy"
    REFUSED = "refused"
    CHANGED = "changed"
    MISSING = "missing"
    UNMOUNTED = "unmounted"


@dataclass(frozen=True)
class NfoText:
    """One text of one NFO.

    Attributes:
        file: The NFO, below its show's folder.
        element: The element.
    """

    file: str
    element: str


@dataclass
class ShowTexts:
    """What becomes of one show's texts.

    Attributes:
        folder: Its folder.
        rewritten: The fault's texts, rewritten or to be.
        left: Those that differ from the library's language and are not the fault's.
        kept: Why the show's files were not written; ``None`` when they were, or would be.
    """

    folder: Path
    rewritten: list[NfoText] = field(default_factory=list)
    left: list[NfoText] = field(default_factory=list)
    kept: NotRewritten | None = None


@dataclass
class NfoLanguage:
    """What a pass found, and did.

    Attributes:
        shows: The shows with a text rewritten, to rewrite or left.
        looked_at: How many shows were compared with the provider.
        without_id: How many name no TVDB id, and were not compared.
        unread: What could not be read: a disk, a folder, an NFO, or a show the provider did not answer for.
    """

    shows: list[ShowTexts] = field(default_factory=list)
    looked_at: int = 0
    without_id: int = 0
    unread: list[Unread] = field(default_factory=list)

    def count(self) -> int:
        """How many texts are, or would be, rewritten.

        Returns:
            The count.
        """
        return sum(len(show.rewritten) for show in self.shows)


@dataclass(frozen=True)
class KeptFile:
    """A file the taking back leaves as it is.

    Attributes:
        file: It.
        why: Why.
    """

    file: Path
    why: NotRewritten


@dataclass
class Undone:
    """What taking the last run back found, and did.

    Attributes:
        restored: The files given their former bytes, or to be given them.
        kept: Those left.
        nothing: Whether there is no run to take back.
    """

    restored: list[Path] = field(default_factory=list)
    kept: list[KeptFile] = field(default_factory=list)
    nothing: bool = False


class _Unreadable(ValueError):
    """An NFO that is not XML this pass can rewrite in place."""


@dataclass
class _Root:
    """One root element of an NFO.

    Attributes:
        tag: Its name.
        texts: Its children's texts by tag, first occurrence, with where their content lies in the file.
        ids: The ids its ``<uniqueid>`` rows name, by provider.
    """

    tag: str
    texts: dict[str, tuple[str, int, int]] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)

    def text(self, tag: str) -> str:
        """A child's text.

        Args:
            tag: Its name.

        Returns:
            It, trimmed; ``""`` when absent.
        """
        return self.texts[tag][0].strip() if tag in self.texts else ""


def _read_roots(data: bytes) -> tuple[str, list[_Root]]:
    """Read an NFO's roots, and where each child's text lies in its bytes.

    Args:
        data: The file.

    Returns:
        Its encoding, and its roots.

    Raises:
        _Unreadable: Not XML, or in an encoding whose bytes cannot be edited in place.
    """
    prolog = _PROLOG.match(data)
    assert prolog is not None, "every part of the prolog is optional"
    start = prolog.end()
    declared = _ENCODING.search(prolog.group(2) or b"")
    encoding = declared.group(1).decode("ascii") if declared else "utf-8"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or encoding.lower().startswith(("utf-16", "utf-32")):
        raise _Unreadable(encoding)
    if declared is None:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            encoding = "iso-8859-1"
    body = data[start:]
    last = _LAST_ROOT.match(body)
    if last is not None:
        body = last.group(0)
    wrapped = _WRAPPER + body + b"</w>"
    offset = start - len(_WRAPPER)

    roots: list[_Root] = []
    stack: list[tuple[str, int, Mapping[str, str]]] = []
    chunks: list[str] = []
    nested = [False]
    parser = xml.parsers.expat.ParserCreate(encoding)

    def begin(tag: str, attributes: dict[str, str]) -> None:
        if len(stack) == 1:
            roots.append(_Root(tag))
        elif len(stack) == 2:
            chunks.clear()
            nested[0] = False
        else:
            nested[0] = True
        stack.append((tag, parser.CurrentByteIndex, attributes))

    def end(tag: str) -> None:
        _, opened_at, attributes = stack.pop()
        if len(stack) != 2:
            return
        root = roots[-1]
        value = "".join(chunks)
        if tag == "uniqueid" and value.strip():
            root.ids.setdefault(attributes.get("type", "").lower(), value.strip())
        opening = _START_TAG.match(wrapped, opened_at)
        if nested[0] or opening is None or opening.group(0).endswith(b"/>"):
            return
        root.texts.setdefault(tag, (value, opening.end() + offset, parser.CurrentByteIndex + offset))

    def characters(value: str) -> None:
        if len(stack) == 3:
            chunks.append(value)

    parser.StartElementHandler = begin
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    try:
        parser.Parse(wrapped, True)
    except (xml.parsers.expat.ExpatError, LookupError, ValueError) as exc:
        raise _Unreadable(str(exc)) from exc
    return encoding, roots


def _read(path: Path) -> tuple[bytes, str, list[_Root]]:
    """Read one NFO.

    Args:
        path: The file.

    Returns:
        Its bytes, its encoding and its roots.

    Raises:
        _Unreadable: It cannot be read, is a link, or is not XML to edit in place.
    """
    try:
        if path.is_symlink():
            raise _Unreadable("a link")
        data = path.read_bytes()
    except OSError as exc:
        raise _Unreadable(str(exc)) from exc
    return (data, *_read_roots(data))


def _edited(data: bytes, encoding: str, edits: list[tuple[int, int, str]]) -> bytes:
    """Replace the content of some elements, every other byte kept.

    Args:
        data: The file.
        encoding: Its encoding.
        edits: ``(start, end, new text)`` of each content.

    Returns:
        The file's new bytes.
    """
    line_end = "\r\n" if b"\r\n" in data else "\n"
    for start, end, text in sorted(edits, reverse=True):
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", line_end)
        data = data[:start] + escaped.encode(encoding, "xmlcharrefreplace") + data[end:]
    return data


@dataclass
class _Provider:
    """What TVDB holds of one series, in the library's language and in the others.

    Attributes:
        series: The series' texts by language, the library's first.
        episodes: The episodes' texts by language, the library's first.
    """

    series: list[ProviderText]
    episodes: list[list[EpisodeText]] = field(default_factory=list)


def _sheet_wants(root: _Root, provider: _Provider, year: str) -> Iterator[tuple[str, str, set[str]]]:
    """What one root's texts are to be, and what the fault may have written in them.

    Args:
        root: The root.
        provider: TVDB's texts.
        year: The show's year, which a title is written without.

    Yields:
        ``(element, the library's text, the other languages' texts)``.
    """

    def titles(texts: list[ProviderText]) -> tuple[str, set[str]]:
        bare = [_strip_title_year(one.name, year) for one in texts]
        return bare[0], {*bare[1:], *(one.name for one in texts[1:])}

    if root.tag == "tvshow":
        yield (Element.TITLE, *titles(provider.series))
        texts = provider.series
    elif root.tag == "episodedetails":
        found = _episode(root, provider)
        if found is not None:
            yield Element.TITLE, found[0].name, {one.name for one in found[1:]}
        yield (Element.SHOWTITLE, *titles(provider.series))
        if found is None:
            return
        texts = found
    else:
        return
    for element in (Element.PLOT, Element.OUTLINE):
        yield element, texts[0].overview, {one.overview for one in texts[1:]}


def _episode(root: _Root, provider: _Provider) -> list[ProviderText] | None:
    """The texts of the episode a root is about, by its TVDB id, else by its numbers.

    Args:
        root: The root.
        provider: TVDB's texts.

    Returns:
        Them, language by language; ``None`` when TVDB lists no such episode.
    """
    episode_id = root.ids.get("tvdb", "")
    season, number = root.text("season"), root.text("episode")
    if not episode_id:
        episode_id = next(
            (
                one.episode_id
                for languages in provider.episodes
                for one in languages
                if (str(one.season), str(one.number)) == (season, number)
            ),
            "",
        )
    if not episode_id:
        return None
    found = [
        next((one.text for one in language if one.episode_id == episode_id), ProviderText())
        for language in provider.episodes
    ]
    return found if any(one.name or one.overview for one in found) else None


def _nfo_files(show: Path, unread: list[Unread]) -> Iterator[Path]:
    """Every NFO of a show, its own first.

    Args:
        show: The folder.
        unread: Receives the folders that could not be listed.

    Yields:
        Them.
    """

    def failed(error: OSError) -> None:
        log.warning("nfo_language.unlisted", path=str(error.filename), error=str(error))
        unread.append(Unread(show.name, UnreadReason.FOLDER))

    yield show / _SHOW_FILE
    for folder, folders, files in os.walk(show, onerror=failed):
        folders[:] = sorted(one for one in folders if not one.startswith("."))
        for name in sorted(files):
            path = Path(folder, name)
            if name.lower().endswith(".nfo") and not name.startswith(".") and path != show / _SHOW_FILE:
                yield path


def _series_id(show: Path, unread: list[Unread]) -> tuple[int, str] | None:
    """The TVDB id and the year a show's own NFO names.

    Args:
        show: The folder.
        unread: Receives the NFO when it cannot be read.

    Returns:
        ``(id, year)``; ``None`` when there is no NFO or none names an id.
    """
    path = show / _SHOW_FILE
    if not path.exists():
        return None
    try:
        _, _, roots = _read(path)
    except _Unreadable as exc:
        log.warning("nfo_language.unreadable", path=str(path), error=str(exc))
        unread.append(Unread(str(PurePath(show.name, path.name)), UnreadReason.NFO))
        return None
    for root in roots:
        named = root.ids.get("tvdb") or root.text("tvdbid")
        if root.tag == "tvshow" and named.isdigit():
            return int(named), (root.text("premiered") or root.text("year"))[:4]
    return None


def _ask(catalogue: Catalogue, series_id: int, config: Config, *, episodes: bool) -> _Provider:
    """Read what TVDB holds of a series in the library's language and in those the fault could have written.

    Args:
        catalogue: TVDB.
        series_id: The series.
        config: The configuration.
        episodes: Whether the show has episodes' NFOs.

    Returns:
        The texts.
    """
    library = map_language(config.scraper.language)
    others = dict.fromkeys([None, _FAULT_LANGUAGE, map_language(config.scraper.fallback_language)])
    languages = [library, *(one for one in others if one != library)]
    return _Provider(
        [catalogue.series_text(series_id, one) for one in languages],
        [catalogue.episode_texts(series_id, one) for one in languages] if episodes else [],
    )


class _Record:
    """The former bytes of what one run rewrites, a line per file, on the disk before that file is written."""

    def __init__(self, data_dir: Path) -> None:
        """Name the run's record; nothing is written until a file is.

        Args:
            data_dir: The environment's data folder.
        """
        self._path = data_dir / RECORDS_DIR / f"{time.time_ns()}.jsonl"

    def keep(self, path: Path, former: bytes, new: bytes) -> None:
        """Keep a file's bytes before it takes new ones.

        Args:
            path: The file.
            former: What it holds.
            new: What it is about to hold.
        """
        first = not self._path.exists()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        line = _line(str(path), {"former": base64.b64encode(former).decode("ascii"), "new": _digest(new)})
        fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            remaining = memoryview(line)
            while remaining:
                remaining = remaining[os.write(fd, remaining) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        if first:
            sync_folder(self._path.parent)


def _line(name: str, entry: Mapping[str, str]) -> bytes:
    """One file's line in a record.

    Args:
        name: The file.
        entry: Its former bytes and the mark of its new ones.

    Returns:
        The line, its end included.
    """
    return json.dumps({"path": name, **entry}).encode("utf-8") + b"\n"


def _entries(record: Path) -> dict[str, dict[str, str]]:
    """What a record keeps, by file.

    A last line with no end was cut by a kill before its file was written: it is read as absent.

    Args:
        record: The record.

    Returns:
        ``{file: entry}``.
    """
    found: dict[str, dict[str, str]] = {}
    for line in record.read_bytes().split(b"\n")[:-1]:
        entry = json.loads(line)
        found[entry.pop("path")] = entry
    return found


def _digest(data: bytes) -> str:
    """A content's mark.

    Args:
        data: The content.

    Returns:
        Its SHA-256.
    """
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes) -> None:
    """Put a file's new bytes in its place, whole or not at all, with the rights it had.

    Args:
        path: The file.
        data: Its bytes.
    """
    atomic_write_bytes(path, data, mode=stat.S_IMODE(path.stat().st_mode))


def _show_pass(show: ShowTexts, provider: _Provider, year: str, record: _Record | None, unread: list[Unread]) -> None:
    """Compare every NFO of a show with the provider, and rewrite when there is a record to keep what goes.

    Args:
        show: What becomes of the show, filled here.
        provider: TVDB's texts.
        year: The show's year.
        record: Where the former bytes go; ``None`` for a trial.
        unread: Receives what could not be read.
    """
    for path in _nfo_files(show.folder, unread):
        name = str(path.relative_to(show.folder))
        try:
            data, encoding, roots = _read(path)
        except _Unreadable as exc:
            log.warning("nfo_language.unreadable", path=str(path), error=str(exc))
            unread.append(Unread(str(PurePath(show.folder.name, name)), UnreadReason.NFO))
            continue
        edits: list[tuple[int, int, str]] = []
        rewritten: list[NfoText] = []
        for root in roots:
            for element, wanted, others in _sheet_wants(root, provider, year):
                held = root.text(element)
                # Nothing held is nothing to correct, and a text the provider has no better than is left: a
                # double-encoded one is no better.
                if not held or not wanted or holds_double_encoding(wanted) or held.replace("\r\n", "\n") == wanted:
                    continue
                if held.replace("\r\n", "\n") in others:
                    _, start, end = root.texts[element]
                    edits.append((start, end, wanted))
                    rewritten.append(NfoText(name, element))
                else:
                    show.left.append(NfoText(name, element))
        if not edits:
            continue
        if record is not None:
            new = _edited(data, encoding, edits)
            record.keep(path, data, new)
            try:
                _write(path, new)
            except OSError as exc:
                log.warning("nfo_language.refused", path=str(path), error=str(exc))
                show.kept = NotRewritten.REFUSED
                continue
            log.info("nfo_language.rewritten", path=str(path), elements=[one.element for one in rewritten])
        show.rewritten += rewritten


def repair_nfo_language(
    config: Config, *, apply: bool, catalogue: Catalogue, on_written: Callable[[Path], None]
) -> NfoLanguage:
    """Find the shows' texts the fault wrote in another language, and with ``apply`` rewrite them.

    Args:
        config: The configuration.
        apply: Rewrite them; the default only lists them.
        catalogue: TVDB.
        on_written: Called with each folder a file was written in, once the folder is free again.

    Returns:
        What was found and done, show by show.
    """
    found = NfoLanguage()
    record = _Record(Path(config.paths.data_dir)) if apply else None
    for folder, is_show in _media_of(config, found.unread):
        if not is_show:
            continue
        before = len(found.unread)
        named = _series_id(folder, found.unread)
        if named is None:
            found.without_id += len(found.unread) == before
            continue
        series_id, year = named
        try:
            provider = _ask(
                catalogue, series_id, config, episodes=any(one.name != _SHOW_FILE for one in _nfo_files(folder, []))
            )
        except (ApiError, CircuitOpenError, requests.RequestException, TypeError) as exc:
            log.warning("nfo_language.catalogue_unread", series_id=series_id, error=str(exc))
            found.unread.append(Unread(folder.name, UnreadReason.CATALOGUE))
            continue
        found.looked_at += 1
        show = ShowTexts(folder)
        if record is None:
            _show_pass(show, provider, year, None, found.unread)
        else:
            try:
                assert_all_within_sandbox(config, folder)
                with library_folder_lock(folder, config.paths.data_dir, timeout=0):
                    _show_pass(show, provider, year, record, found.unread)
            except SqliteLockError:
                show.kept = NotRewritten.BUSY
            except SandboxGuardError as exc:
                log.error("nfo_language.outside_sandbox", path=str(folder), error=str(exc))
                show.kept = NotRewritten.REFUSED
        if show.rewritten or show.left or show.kept:
            found.shows.append(show)
        if record is not None and show.rewritten:
            on_written(folder)
    return found


def _show_of(config: Config, path: Path) -> Path | None:
    """The show's folder a recorded file lies in.

    Args:
        config: The configuration.
        path: The file.

    Returns:
        ``<disk>/<category>/<show>``; ``None`` for a file on no configured disk.
    """
    for disk in config.disks:
        if path.is_relative_to(disk.path):
            parts = path.relative_to(disk.path).parts
            if len(parts) > 2:
                return Path(disk.path, *parts[:2])
    return None


def _disk_away(config: Config, path: Path) -> bool:
    """Whether the disk a recorded file lies on is not mounted.

    Args:
        config: The configuration.
        path: The file.

    Returns:
        Whether it is not.
    """
    return any(path.is_relative_to(disk.path) and not is_mounted(disk.path) for disk in config.disks)


def _give_back(path: Path, entry: Mapping[str, str], *, apply: bool, undone: Undone) -> bool:
    """Give one file its former bytes, unless it changed since.

    Args:
        path: The file.
        entry: What the record keeps of it.
        apply: Write; else only say.
        undone: Where it is said.

    Returns:
        Whether the record has nothing more to keep for it: it has its former bytes, or it is there and proved
        changed by somebody else. A file that is missing, or cannot be read or written, keeps them.
    """
    former = base64.b64decode(entry["former"])
    try:
        held = path.read_bytes()
        if held == former:
            return True
        if _digest(held) != entry["new"]:
            undone.kept.append(KeptFile(path, NotRewritten.CHANGED))
            return True
        if apply:
            _write(path, former)
    except FileNotFoundError:
        undone.kept.append(KeptFile(path, NotRewritten.MISSING))
        return False
    except OSError as exc:
        log.warning("nfo_language.undo_refused", path=str(path), error=str(exc))
        undone.kept.append(KeptFile(path, NotRewritten.REFUSED))
        return False
    undone.restored.append(path)
    return True


def undo_nfo_language(config: Config, *, apply: bool, on_written: Callable[[Path], None]) -> Undone:
    """Take the last run back: each file it wrote, and unchanged since, gets its former bytes.

    A file that could not be given them (its disk away, missing, unreadable, held by another operation) stays in
    the record, for the next taking back.

    Args:
        config: The configuration.
        apply: Write them back; the default only lists them.
        on_written: Called with each folder a file was written in.

    Returns:
        What was found and done.
    """
    records = sorted((Path(config.paths.data_dir) / RECORDS_DIR).glob("*.jsonl"), reverse=True)
    record, files = next(((one, found) for one in records if (found := _entries(one))), (None, {}))
    if record is None:
        return Undone(nothing=True)
    by_show: dict[Path | None, list[Path]] = {}
    for name in files:
        by_show.setdefault(_show_of(config, Path(name)), []).append(Path(name))
    undone = Undone()
    remaining = dict(files)
    for folder, paths in by_show.items():
        if folder is None:
            undone.kept += [KeptFile(path, NotRewritten.REFUSED) for path in paths]
            continue
        if _disk_away(config, folder):
            undone.kept += [KeptFile(path, NotRewritten.UNMOUNTED) for path in paths]
            continue
        written = len(undone.restored)
        if not apply:
            for path in paths:
                _give_back(path, files[str(path)], apply=False, undone=undone)
            continue
        try:
            assert_all_within_sandbox(config, folder)
            with library_folder_lock(folder, config.paths.data_dir, timeout=0):
                for path in paths:
                    if _give_back(path, files[str(path)], apply=True, undone=undone):
                        del remaining[str(path)]
        except SqliteLockError:
            undone.kept += [KeptFile(path, NotRewritten.BUSY) for path in paths]
        except SandboxGuardError as exc:
            log.error("nfo_language.outside_sandbox", path=str(folder), error=str(exc))
            undone.kept += [KeptFile(path, NotRewritten.REFUSED) for path in paths]
        if len(undone.restored) > written:
            on_written(folder)
    if apply:
        if remaining:
            atomic_write_bytes(record, b"".join(_line(name, entry) for name, entry in remaining.items()))
        else:
            record.unlink()
    return undone
