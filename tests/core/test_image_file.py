"""The two judges of an image: its structure, read without any library, and ``ffmpeg``."""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.core import image_file
from personalscraper.core.image_file import (
    ImageState,
    PlaceKept,
    UndecodableImage,
    drop_image,
    fits,
    image_state,
    judged,
    place_image,
    write_image,
)
from tests._images import SAMPLES, jpeg, stand_in

_READ = {name: one for name, one in SAMPLES.items() if name not in ("animated.webp", "other.gif")}
_NONE = {
    "empty": b"",
    "a-page": b"<!DOCTYPE html><html><body>404 not found</body></html>",
    "jpeg-start-alone": b"\xff\xd8\xff",
    "png-start-alone": b"\x89PNG\r\n\x1a\n",
    "webp-start-alone": b"RIFF\xff\xff\xff\xffWEBP",
    "jpeg-without-a-picture": b"\xff\xd8\xff\xd9",
    "endless-segment": b"\xff\xd8\xff\xe0\xff\xff" + b"a" * 20,
    "no-length": b"\xff\xd8" + b"\xff\xe0\x00\x00" * 50,
    "huge-chunk": SAMPLES["poster.png"][:8] + b"\xff\xff\xff\xffIHDR" + b"\x00" * 40,
}
_needs_ffmpeg = pytest.mark.usefixtures("ffmpeg")


def _state(folder: Path, content: bytes, *, decode: bool = False, name: str = "poster.jpg") -> ImageState:
    """Judge a file.

    Args:
        folder: Where to write it.
        content: Its bytes.
        decode: Whether ``ffmpeg`` is asked.
        name: Its name.

    Returns:
        Its state.
    """
    (folder / name).write_bytes(content)
    return image_state(folder / name, decode=decode)


def _answer(monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    """Stub ``ffmpeg``.

    Args:
        monkeypatch: Pytest's patcher.
        answer: What it returns, or raises.
    """

    def run(*_: object, **__: object) -> object:
        """Answer."""
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(image_file.subprocess, "run", run)


# ── the structure ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "trailing", [b"", b"\x00" * 40, b"\xff\xd8 a phone's second picture"], ids=["", "zeros", "more"]
)
@pytest.mark.parametrize("name", _READ)
def test_a_whole_image_is_one_whatever_follows_it(tmp_path: Path, name: str, trailing: bytes) -> None:
    """A camera and a server add bytes after the end, and a WebP is often named ``.jpg``: it is no defect."""
    assert _state(tmp_path, _READ[name] + trailing) is ImageState.REAL


@pytest.mark.parametrize("name", _READ)
def test_an_image_cut_anywhere_is_broken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Every cut, down to the last byte: a viewer shows such a JPEG, grey from the cut on. ``ffmpeg`` is stubbed."""
    monkeypatch.setattr(image_file, "_decoded", lambda *_: False)
    whole = _READ[name]

    seen = {_state(tmp_path, whole[:end]) for end in range(len(whole))}

    assert seen == {ImageState.BROKEN}


@pytest.mark.parametrize("content", _NONE.values(), ids=_NONE)
def test_what_is_no_image_is_broken(tmp_path: Path, content: bytes) -> None:
    """A page, an empty file, lengths that lie: nothing is raised, and nothing loops."""
    assert _state(tmp_path, content) is ImageState.BROKEN


@pytest.mark.parametrize("name", _READ)
def test_a_corrupted_byte_raises_nothing(tmp_path: Path, name: str) -> None:
    """Whatever a disk gives back, the sheet that reads it answers."""
    for at in range(len(_READ[name])):
        content = bytearray(_READ[name])
        content[at] ^= 0xFF
        assert _state(tmp_path, bytes(content)) in ImageState
        assert fits(bytes(content), upright=True) in (True, False)


@pytest.mark.parametrize("name", ["other.gif", "animated.webp"])
def test_a_format_not_read_here_is_not_called_broken(tmp_path: Path, name: str) -> None:
    """A person may have put one: nothing is known of it, and it stays."""
    assert _state(tmp_path, SAMPLES[name]) is ImageState.UNREAD


def test_a_file_too_heavy_to_be_an_image_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What is read of a file is bounded."""
    monkeypatch.setattr(image_file, "_MOST_BYTES", 100)

    assert _state(tmp_path, jpeg()) is ImageState.UNREAD


@pytest.mark.parametrize("name", [name for name in _READ if name != "banner.jpg"])
def test_the_size_is_read_in_the_header(name: str) -> None:
    """Every sample is 30 by 45: a poster's shape, no landscape's."""
    assert (fits(_READ[name], upright=True), fits(_READ[name], upright=False)) == (True, False)


def test_a_banner_fits_nowhere() -> None:
    """758 by 140, as a provider listed one among a season's posters."""
    assert not fits(_READ["banner.jpg"], upright=True)
    assert not fits(_READ["banner.jpg"], upright=False)


# ── the decoder ──────────────────────────────────────────────────────────────


@_needs_ffmpeg
@pytest.mark.parametrize("content", [*_READ.values(), jpeg(), jpeg(255), jpeg(0, (1920, 1080)), stand_in()])
def test_the_decoder_shows_every_whole_image(tmp_path: Path, content: bytes) -> None:
    """The structure's « whole » is confirmed by ``ffmpeg``, trailing bytes included."""
    for one in (content, content + b"\x00" * 40):
        structure = image_file._structure(one)
        assert structure is not None
        assert image_file._decoded(one, structure) is True


@pytest.mark.parametrize("shown", [True, False, None], ids=["shown", "refused", "not-built-for-it"])
@pytest.mark.parametrize("name", ["other.gif", "animated.webp"])
def test_a_format_not_read_here_is_unread_whatever_the_decoder_knows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, shown: bool | None
) -> None:
    """One ``ffmpeg`` shows an animated WebP, another was built without it: the answer is the same on both."""
    monkeypatch.setattr(image_file, "_decoded", lambda *_: shown)

    assert _state(tmp_path, SAMPLES[name], decode=True) is ImageState.UNREAD


# ── a JPEG with no end marker ────────────────────────────────────────────────


@_needs_ffmpeg
@pytest.mark.parametrize("decode", [True, False], ids=["to-replace", "to-say"])
@pytest.mark.parametrize("name", ["baseline.jpg", "progressive.jpg"])
def test_a_jpeg_that_lacks_only_its_end_is_real(tmp_path: Path, name: str, decode: bool) -> None:
    """Every viewer shows it whole: a person's, however its tool ended it."""
    content = SAMPLES[name]
    assert content.endswith(b"\xff\xd9")

    assert _state(tmp_path, content[:-2], decode=decode) is ImageState.REAL


@_needs_ffmpeg
@pytest.mark.parametrize("filled", [b"", b"\x00" * 4000], ids=["cut", "cut-in-a-file-already-sized"])
@pytest.mark.parametrize("name", ["baseline.jpg", "progressive.jpg"])
def test_a_jpeg_cut_in_its_data_stays_broken(tmp_path: Path, name: str, filled: bytes) -> None:
    """Its picture does not decode whole: a download cut short, zeros after it or not."""
    whole = SAMPLES[name]
    scan = whole.rindex(b"\xff\xda")

    assert _state(tmp_path, whole[: scan + (len(whole) - scan) // 2] + filled) is ImageState.BROKEN


def test_a_jpeg_with_no_end_nothing_could_decode_is_unread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ``ffmpeg`` it is not known: it stays."""
    monkeypatch.setattr(image_file, "_decoded", lambda *_: None)

    assert _state(tmp_path, jpeg()[:-2]) is ImageState.UNREAD


def test_our_own_image_with_no_end_is_broken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The application writes the end: without it, its writing was cut."""
    monkeypatch.setattr(image_file, "_decoded", lambda *_: True)

    assert _state(tmp_path, stand_in()[:-2]) is ImageState.BROKEN


# ── the place, judged again at the last moment ───────────────────────────────


@pytest.fixture
def _shows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every whole image decode.

    Args:
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setattr(image_file, "_decoded", lambda *asked: asked[2:] != (True,))


@pytest.mark.usefixtures("_shows")
@pytest.mark.parametrize("was", [None, stand_in()], ids=["free", "of-the-video"])
def test_an_image_that_came_since_the_place_was_judged_stays(tmp_path: Path, was: bytes | None) -> None:
    """A person drops one while the new one downloads: it is judged again, right before the rename."""
    place = tmp_path / "poster.jpg"
    if was is not None:
        place.write_bytes(was)
    known = judged(place)
    place.write_bytes(jpeg(10))

    with pytest.raises(PlaceKept) as kept:
        place_image(place, jpeg(200), known=known)

    assert kept.value.state is ImageState.REAL
    assert [(one.name, one.read_bytes()) for one in tmp_path.iterdir()] == [("poster.jpg", jpeg(10))]


@pytest.mark.usefixtures("_shows")
@pytest.mark.parametrize("target", [None, b"<html>"], ids=["away", "no-image"])
def test_a_link_is_never_written_over(tmp_path: Path, target: bytes | None) -> None:
    """Its disk may only be unplugged: the link is a person's, whatever it leads to today."""
    place = tmp_path / "poster.jpg"
    if target is not None:
        (tmp_path / "elsewhere.jpg").write_bytes(target)
    place.symlink_to(tmp_path / "elsewhere.jpg")

    assert image_state(place) is ImageState.UNREAD
    with pytest.raises(PlaceKept):
        write_image(place, jpeg())

    assert place.is_symlink()


@pytest.mark.usefixtures("_shows")
def test_an_image_changed_while_it_is_looked_at_stays(tmp_path: Path) -> None:
    """The look itself lasts: what came during it is not what was judged."""
    place = tmp_path / "poster.jpg"
    place.write_bytes(stand_in())

    def look(there: Path) -> ImageState:
        """Judge it as ours, a person's coming the very moment after."""
        there.write_bytes(jpeg(10, (300, 450)))
        return ImageState.STAND_IN

    with pytest.raises(PlaceKept):
        place_image(place, jpeg(200), judge=look)

    assert place.read_bytes() == jpeg(10, (300, 450))


@pytest.mark.usefixtures("_shows")
def test_an_image_given_up_goes_only_if_it_is_still_the_one_judged(tmp_path: Path) -> None:
    """What gives way to another is removed under the same rule as what is written over."""
    place = tmp_path / "poster.jpg"
    place.write_bytes(stand_in())
    known = judged(place)
    place.write_bytes(jpeg(10))

    assert not drop_image(place, known)
    assert not drop_image(place, judged(place))
    assert place.read_bytes() == jpeg(10)


@_needs_ffmpeg
@pytest.mark.parametrize("name", _READ)
def test_what_the_decoder_refuses_the_structure_refused(name: str) -> None:
    """The structure is the stricter of the two: ``ffmpeg`` shows a JPEG cut short, never the other way round."""
    whole = _READ[name]
    kind = image_file._structure(whole)
    assert kind is not None
    for end in (0, 20, len(whole) // 4, len(whole) // 2, len(whole) * 9 // 10, len(whole)):
        refused = image_file._decoded(whole[:end], kind) is False
        assert not (refused and image_file._structure(whole[:end]))


@_needs_ffmpeg
def test_an_image_whole_by_its_structure_alone_is_broken_once_decoded(tmp_path: Path) -> None:
    """Its header and its end are there, its picture is noise."""
    png = SAMPLES["poster.png"]
    data = png.index(b"IDAT") + 4
    length = struct.unpack_from(">I", png, data - 8)[0]
    noise = png[:data] + b"\xaa" * length + png[data + length :]

    assert _state(tmp_path, noise) is ImageState.REAL
    assert _state(tmp_path, noise, decode=True) is ImageState.BROKEN
    with pytest.raises(UndecodableImage):
        write_image(tmp_path / "other.jpg", noise)


# ── nothing is replaced on a doubt ───────────────────────────────────────────

_UNABLE = {
    "not-installed": FileNotFoundError("ffmpeg"),
    "too-long": subprocess.TimeoutExpired("ffmpeg", 30),
    "killed": SimpleNamespace(returncode=-9, stdout=b"", stderr=b""),
    "built-without": SimpleNamespace(returncode=1, stdout=b"", stderr=b"but no decoder found for: webp"),
}


@pytest.mark.parametrize("answer", _UNABLE.values(), ids=_UNABLE)
def test_an_image_the_decoder_could_not_judge_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: object
) -> None:
    """Unknown is not broken: it is never replaced, and what is unknown replaces nothing but fills an empty place."""
    _answer(monkeypatch, answer)
    held = tmp_path / "held.jpg"
    held.write_bytes(stand_in())

    state = _state(tmp_path, jpeg(), decode=True)
    with pytest.raises(UndecodableImage):
        write_image(held, jpeg())
    write_image(tmp_path / "free.jpg", jpeg())

    assert (state, state.replaceable, held.read_bytes()) == (ImageState.UNREAD, False, stand_in())


def test_an_image_the_decoder_refuses_is_broken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``ffmpeg`` ran and gave no picture."""
    _answer(monkeypatch, SimpleNamespace(returncode=69, stdout=b"#tb 0: 1/25\n", stderr=b"Invalid data"))

    assert _state(tmp_path, jpeg(), decode=True) is ImageState.BROKEN


def test_an_image_of_unread_size_is_never_judged_broken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A format this module does not read may be one ``ffmpeg`` cannot take from a pipe."""
    _answer(monkeypatch, SimpleNamespace(returncode=69, stdout=b"", stderr=b"Invalid data"))

    assert _state(tmp_path, SAMPLES["other.gif"], decode=True) is ImageState.UNREAD
