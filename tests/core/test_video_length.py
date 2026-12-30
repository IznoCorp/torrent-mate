"""The length read from a real file: what its header announces, and whether the file goes to that end."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from personalscraper.core.video_length import (
    Damage,
    _outlasted_as_whole,
    damage_of,
    damage_of_arrival,
    empty_part,
    outlasted_short_of,
    played_minutes,
    video_minutes,
)

pytestmark = pytest.mark.real_lengths


@pytest.fixture
def film(ffmpeg: None, tmp_path: Path) -> Path:
    """Make a real film of two minutes.

    Args:
        ffmpeg: Its maker.
        tmp_path: The test's directory.

    Returns:
        A Matroska file.
    """
    made = tmp_path / "film.mkv"
    source = "testsrc=size=64x64:rate=5:duration=120"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "mpeg4", "-g", "25", str(made)], check=True
    )
    return made


@pytest.mark.parametrize("name", ["whole.mkv", "whole.mp4", "whole.avi"])
def test_a_whole_file_plays_to_the_end_it_announces(film: Path, name: str) -> None:
    """Whatever its container."""
    copy = film.with_name(name)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(film), "-c", "copy", str(copy)], check=True)

    assert video_minutes(copy) == pytest.approx(2, abs=0.02)
    assert played_minutes(copy) == pytest.approx(2, abs=0.02)


@pytest.mark.parametrize("share", [0.1, 0.5, 0.8])
def test_a_cut_file_still_announces_its_whole_length_and_is_known_to_be_cut(film: Path, share: float) -> None:
    """A header is a promise: the last picture says what is really there."""
    cut = film.with_name("cut.mkv")
    data = film.read_bytes()
    cut.write_bytes(data[: int(len(data) * share)])

    assert video_minutes(cut) == pytest.approx(2, abs=0.02)
    assert played_minutes(cut) == 0


def _subtitled(film: Path, seconds: float, until: str) -> Path:
    """Give a film sound, subtitles to the time asked, and cut its pictures and sound before.

    Args:
        film: A film.
        seconds: Where the pictures and the sound stop.
        until: Where the last subtitle does.

    Returns:
        A whole Matroska file.
    """
    words, made = film.with_name("words.srt"), film.with_name("said.mkv")
    lines = [f"{n}\n00:0{n // 60}:{n % 60:02d},000 --> 00:0{n // 60}:{n % 60:02d},900\nOne\n" for n in range(1, 118)]
    words.write_text("\n".join([*lines, f"118\n00:01:58,000 --> {until}\nTwo\n"]), encoding="utf-8")
    end = ["-t", str(seconds)]
    sources = [*end, "-i", str(film), "-f", "lavfi", *end, "-i", "sine=frequency=440", "-i", str(words)]
    maps = ["-map", "0:v", "-map", "1:a", "-map", "2:s"]
    subprocess.run(["ffmpeg", "-v", "error", *sources, *maps, "-c:v", "copy", str(made)], check=True)
    return made


def test_a_subtitle_shown_just_past_the_last_picture_cuts_no_film(film: Path) -> None:
    """Two whole videos of the library announce the end of a subtitle: they were called cut."""
    made, cut = _subtitled(film, 120, "00:02:07,000"), film.with_name("cut.mkv")
    data = made.read_bytes()
    cut.write_bytes(data[: len(data) * 8 // 10])

    assert video_minutes(made) == pytest.approx(127 / 60, abs=0.02)
    assert played_minutes(made) == video_minutes(made)
    assert played_minutes(cut) == 0


@pytest.mark.parametrize("seconds", [60, 110])
def test_subtitles_that_go_on_long_after_the_pictures_and_the_sound_make_no_whole_film(
    film: Path, seconds: float
) -> None:
    """Half a film with all its subtitles would take the place of a whole one."""
    assert played_minutes(_subtitled(film, seconds, "00:02:00,000")) == 0


def _sounded(film: Path, name: str, pictures: float, *sounds: float) -> Path:
    """Give a film several sounds, each of its own length.

    Args:
        film: A film of two minutes.
        name: The file to make.
        pictures: Where its pictures stop, in seconds.
        sounds: Where each sound does.

    Returns:
        A whole file, no byte of which is missing.
    """
    made = film.with_name(name)
    sources = ["-t", str(pictures), "-i", str(film)]
    for one in sounds:
        sources += ["-f", "lavfi", "-t", str(one), "-i", "sine=frequency=440"]
    maps = [word for number in range(len(sounds) + 1) for word in ("-map", str(number))]
    subprocess.run(["ffmpeg", "-v", "error", *sources, *maps, "-c:v", "copy", "-c:a", "aac", str(made)], check=True)
    return made


@pytest.mark.parametrize("name", ["dubbed.mkv", "dubbed.mp4"])
def test_the_credits_of_a_dubbing_past_the_last_picture_cut_no_film(film: Path, name: str) -> None:
    """Nine whole videos of the library were called cut: the length announced is that of the longest sound."""
    made = _sounded(film, name, 110, 120, 110)

    assert (damage_of_arrival(made), damage_of(made, thorough=True)) == (None, None)
    assert played_minutes(made) == pytest.approx(2, abs=0.02)


@pytest.mark.parametrize("name", ["dubbed.mkv", "dubbed.mp4"])
@pytest.mark.parametrize("share", [0.5, 0.9, 0.97])
def test_the_same_file_with_bytes_missing_is_cut(film: Path, name: str, share: float) -> None:
    """Its credits lie at its very end: what a copy that stopped lacks first."""
    made, cut = _sounded(film, name, 110, 120, 110), film.with_name(f"cut-{name}")
    if made.suffix == ".mp4":  # its table before its pictures, as a file to stream has it
        led = made.with_name("led.mp4")
        lead = ["-c", "copy", "-map", "0", "-movflags", "+faststart"]
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(made), *lead, str(led)], check=True)
        made = led
    data = made.read_bytes()
    cut.write_bytes(data[: int(len(data) * share)])

    assert played_minutes(cut) == 0
    assert damage_of(cut) is Damage.CUT


def test_a_picture_that_stops_long_before_the_sound_asks_a_person(film: Path) -> None:
    """Nothing says whether the end of the pictures was ever there: it is not cut, nor known to be whole."""
    long, all_on = _sounded(film, "long.mp4", 100, 120), _sounded(film, "all.mkv", 110, 120, 120)

    assert (damage_of(long), damage_of(all_on)) == (Damage.OUTLASTED, Damage.OUTLASTED)
    assert (played_minutes(long), played_minutes(all_on)) == (0, 0)


def test_pictures_that_stop_before_their_own_end_are_cut(
    film: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file says of its pictures alone that they go on: no other track excuses them."""
    made = _sounded(film, "dubbed.mkv", 110, 120, 110)
    said = {"video": [120.0], "audio": [120.0, 110.0]}
    monkeypatch.setattr("personalscraper.core.video_length._track_ends", lambda _video: said)

    assert damage_of(made) is Damage.CUT


@pytest.mark.parametrize("hidden", ["tags", "size"])
def test_a_file_that_does_not_say_its_tracks_or_its_size_is_not_cut_for_it(
    film: Path, monkeypatch: pytest.MonkeyPatch, hidden: str
) -> None:
    """A whole Matroska written by another tool, its last subtitle seven seconds past the pictures, was « cut »."""
    whole, half = _subtitled(film, 120, "00:02:07,000"), film.with_name("half.mkv")
    if hidden == "tags":
        monkeypatch.setattr("personalscraper.core.video_length._track_ends", lambda _video: {})
    else:
        monkeypatch.setattr("personalscraper.core.video_length._lacks_bytes", lambda _video: None)
    whole.rename(half)

    assert (damage_of(half), played_minutes(half)) == (None, video_minutes(half))
    assert damage_of(_subtitled(film, 60, "00:02:00,000")) is Damage.OUTLASTED


def test_a_video_whose_sound_goes_on_shows_less_than_a_copy_whose_pictures_go_further(film: Path) -> None:
    """Its tracks are those of a whole one; the other copy's pictures say what they may lack."""
    dubbed = _sounded(film, "dubbed.mkv", 106, 112, 106)
    longer, same = _sounded(film, "longer.mkv", 120, 120), _sounded(film, "same.mkv", 107, 107)
    short = _sounded(film, "edition.mkv", 90, 90)

    assert damage_of(dubbed) is None
    assert (outlasted_short_of(dubbed, longer), outlasted_short_of(dubbed, same)) == (False, False)
    dubbed = _sounded(film, "credits.mkv", 106, 118, 106)
    assert (outlasted_short_of(dubbed, longer), outlasted_short_of(dubbed, same)) == (True, False)
    assert outlasted_short_of(short, longer) is False


def test_a_file_is_gone_through_once_while_it_is_not_written_again(film: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The check before the filing asks again what the check on arrival read, minutes for a heavy film."""
    asked, run = [], subprocess.run
    monkeypatch.setattr(
        "personalscraper.core.video_length.subprocess.run",
        lambda command, **how: ("-count_packets" in command and asked.append(1)) or run(command, **how),
    )
    moved = film.with_name("moved.mkv")
    assert damage_of_arrival(film, through=True) is None
    film.rename(moved)
    assert damage_of_arrival(moved, through=True) is None
    assert len(asked) == 1

    moved.write_bytes(moved.read_bytes())
    damage_of_arrival(moved, through=True)
    assert len(asked) == 2


@pytest.mark.parametrize(
    ("last", "seconds", "tracks", "whole"),
    [
        # The figures read on the library's own files.
        (2118, 2230, {"audio": [2230, 2230], "subtitle": [2096]}, True),
        (3295, 3557, {"audio": [3295, 3296], "subtitle": [3536, 3157]}, False),
        (1235, 1371, {"audio": [1371, 1236], "subtitle": [1347]}, True),
        (1311, 1574, {"audio": [1574]}, False),
        # Subtitles alone go on: a film cut, given its subtitles again. None of them widens the bounds.
        (3295, 3557, {"audio": [3295], "subtitle": [3557]}, False),
        (3295, 3557, {"audio": [3295], "subtitle": [3200, 3557]}, False),
        (7100, 7200, {"audio": [7100, 7100], "subtitle": [7098, 7200]}, False),
        (7115, 7200, {"audio": [7115], "subtitle": [7200]}, True),
        # The share alone would let the last minutes of a two-hour film be missing.
        (6800, 7200, {"audio": [7200, 6800]}, False),
        (7000, 7200, {"audio": [7200]}, False),
    ],
)
def test_by_how_much_a_track_may_outlast_the_pictures(
    last: float, seconds: float, tracks: dict[str, list[float]], whole: bool
) -> None:
    """The bounds are those of the whole files met, no wider."""
    assert _outlasted_as_whole(last, seconds, tracks) is whole


def test_what_is_wrong_with_a_library_file_is_named(film: Path) -> None:
    """A damage in the middle leaves the length, the end and the weight right: only the way through shows it."""
    data = film.read_bytes()
    cut, broken, none = (film.with_name(name) for name in ("cut.mkv", "broken.mkv", "none.mkv"))
    cut.write_bytes(data[: len(data) // 2])
    broken.write_bytes(data[: len(data) // 2] + bytes(3000) + data[len(data) // 2 + 3000 :])
    none.write_bytes(b"not a video at all" * 100)

    assert (damage_of(film), damage_of(film, thorough=True)) == (None, None)
    assert (damage_of(cut), damage_of(none)) == (Damage.CUT, Damage.NO_VIDEO)
    assert (damage_of(broken), damage_of(broken, thorough=True)) == (None, Damage.BROKEN)
    assert (damage_of_arrival(broken), damage_of_arrival(broken, through=True)) == (None, Damage.BROKEN)
    assert damage_of_arrival(film, through=True) is None
    assert damage_of(film.with_name("gone.mkv")) is Damage.UNREAD


@pytest.fixture
def heavy(film: Path) -> Path:
    """Make a film heavy enough to hold a part that never came.

    Args:
        film: A film.

    Returns:
        A Matroska file of several megabytes, of the same length.
    """
    made = film.with_name("heavy.mkv")
    source = "testsrc=size=640x360:rate=5:duration=120,noise=alls=60:allf=t"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "mpeg4", "-q:v", "3", str(made)], check=True
    )
    assert made.stat().st_size > 20 * 1024 * 1024
    return made


@pytest.mark.parametrize("share", [0.05, 0.34, 0.8])
def test_a_file_with_a_part_that_never_came_is_no_whole_video(heavy: Path, share: float) -> None:
    """Its size, its header and its last pictures are right: only what lies between is zeros."""
    assert (empty_part(heavy), played_minutes(heavy)) == (False, pytest.approx(2, abs=0.05))

    size = heavy.stat().st_size
    with heavy.open("r+b") as written:
        written.seek(int(size * 0.15))
        written.write(b"\0" * int(size * share))

    assert heavy.stat().st_size == size and video_minutes(heavy) == pytest.approx(2, abs=0.05)
    assert (empty_part(heavy), played_minutes(heavy)) == (True, 0)


@pytest.mark.parametrize("piece", [1, 4])
def test_one_piece_of_a_torrent_missing_from_a_heavy_file_is_seen(tmp_path: Path, piece: int) -> None:
    """Under a hundredth of it, wherever it lies."""
    mega, video = 1024 * 1024, tmp_path / "film.mkv"
    with video.open("wb") as written:
        for number in range(400):
            written.write((b"\0" if 137 <= number < 137 + piece else b"\7") * mega)

    assert empty_part(video) is True


@pytest.mark.parametrize(("pieces", "broken"), [(8, True), (4, True), (3, False)])
def test_many_small_pieces_missing_are_seen_and_a_few_are_not(tmp_path: Path, pieces: int, broken: bool) -> None:
    """16 KiB each, far apart: no long run of zeros, but a hundredth of the blocks read are."""
    kilo, video = 1024, tmp_path / "film.mkv"
    with video.open("wb") as written:
        for number in range(400):
            # The block read of each megabyte is at its middle.
            hole = number % 50 == 7 and number // 50 < pieces
            written.write(b"\7" * 504 * kilo + (b"\0" if hole else b"\7") * 16 * kilo + b"\7" * 504 * kilo)

    assert empty_part(video) is broken


def test_the_padding_of_a_constant_rate_is_no_missing_part(tmp_path: Path) -> None:
    """An MPEG-2 of the library has 22,158 zeros and the like at four places in 159, and plays without an error."""
    video, mega = tmp_path / "film.mkv", 1024 * 1024
    with video.open("wb") as written:
        for number in range(400):
            padded = 22_158 + number if number % 25 == 7 else 0
            written.write((b"\7" * (mega // 2 - padded // 2) + b"\0" * padded).ljust(mega, b"\7"))

    assert empty_part(video) is False


def test_the_padding_of_a_whole_file_is_no_part_missing(tmp_path: Path) -> None:
    """Zeros at its two ends, or one short run of them inside: containers write some."""
    padded = tmp_path / "film.avi"
    block = 1024 * 1024
    padded.write_bytes(b"\0" * 8192 + b"\7" * 40 * block + b"\0" * 65536 + b"\7" * 40 * block + b"\0" * 8192)

    assert empty_part(padded) is False


def test_a_file_that_cannot_be_read_says_nothing_of_its_parts(tmp_path: Path) -> None:
    """Nothing could tell, which holds nothing."""
    assert empty_part(tmp_path / "gone.mkv") is None


def test_a_cut_avi_is_as_long_as_what_is_left_of_it(film: Path) -> None:
    """Its length is read from the file itself: no second read is needed."""
    whole, cut = film.with_name("whole.avi"), film.with_name("cut.avi")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(film), "-c", "copy", str(whole)], check=True)
    data = whole.read_bytes()
    cut.write_bytes(data[: len(data) // 2])

    minutes = played_minutes(cut)
    assert minutes is not None and minutes < 1.4


def test_a_file_that_is_no_video_is_a_fact(ffmpeg: None, tmp_path: Path) -> None:
    """It is told from a length nothing could read."""
    broken = tmp_path / "broken.mkv"
    broken.write_bytes(b"not a video at all" * 100)

    assert video_minutes(broken) == 0
    assert played_minutes(broken) == 0


@pytest.mark.parametrize("failure", [FileNotFoundError("ffprobe"), subprocess.TimeoutExpired("ffprobe", 30)])
def test_a_tool_missing_or_slow_says_nothing_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    """Our failure is not a length of 0."""

    def fails(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr("personalscraper.core.video_length.subprocess.run", fails)

    assert video_minutes(tmp_path / "film.mkv") is None
    assert played_minutes(tmp_path / "film.mkv") is None


def test_a_file_that_is_gone_says_nothing(ffmpeg: None, tmp_path: Path) -> None:
    """A disk that does not answer is no broken film."""
    assert video_minutes(tmp_path / "gone.mkv") is None
