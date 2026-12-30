"""The image of an episode, read from and given to a server that is never reached."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api.plex_images import PlexImage, PlexImages

_TOKEN = "PLEX-T0KEN-DO-NOT-LOG"


def _answer(entries: list[dict[str, Any]] | None = None, status: int = 200) -> MagicMock:
    """One answer of the server."""
    answer = MagicMock(status_code=status)
    answer.json.return_value = {"MediaContainer": {} if entries is None else {"Metadata": entries}}
    return answer


def _client(**answers: Any) -> tuple[PlexImages, MagicMock]:
    """A client over a session that answers as told, by method."""
    session = MagicMock()
    for method, answer in answers.items():
        call = getattr(session, method)
        if isinstance(answer, Exception):
            call.side_effect = answer
        else:
            call.return_value = answer
    return PlexImages("http://plex.test", _TOKEN, session=session), session


@pytest.mark.parametrize(
    ("entries", "frame"),
    [
        ([{"ratingKey": "media://a/thumb1.jpg", "selected": True}], True),
        ([{"ratingKey": "media://a/thumb1.jpg", "selected": False}], False),
        (None, False),
    ],
)
def test_a_frame_is_shown_only_when_it_is_the_selected_one(entries: list[dict[str, Any]] | None, frame: bool) -> None:
    """Read among the frames alone: the whole list has Plex ask its online sources."""
    client, session = _client(get=_answer(entries))

    assert client.shows_frame("7") is frame
    assert session.get.call_args.args == ("http://plex.test/library/metadata/7/thumbs",)


@pytest.mark.parametrize(
    ("fields", "locked"),
    [
        ([{"name": "thumb", "locked": True}], True),
        ([{"name": "title", "locked": True}], False),
        (None, False),
    ],
)
def test_the_image_s_own_lock_is_told_from_the_others(fields: list[dict[str, Any]] | None, locked: bool) -> None:
    """A title a person locked says nothing of the image."""
    client, _session = _client(get=_answer([{"ratingKey": "7", **({"Field": fields} if fields else {})}]))

    assert client.image_locked("7") is locked


@pytest.mark.parametrize("answer", [_answer([], status=404), _answer([], status=503), OSError("down")])
def test_a_server_that_does_not_say_is_never_read_as_no(answer: Any) -> None:
    """« Not read » is neither « no frame » nor « no lock »."""
    client, _session = _client(get=answer)

    assert (client.shows_frame("7"), client.images("7"), client.image_locked("7")) == (None, None, None)


def test_the_images_are_listed_with_where_they_are_from() -> None:
    """The one beside the video is told by its provider."""
    client, _session = _client(
        get=_answer([{"ratingKey": "metadata://posters/5c", "provider": "local", "selected": False}, {"key": "x"}])
    )

    assert client.images("7") == [PlexImage("metadata://posters/5c", "local", False)]


def test_an_image_is_sent_as_a_body_and_the_token_in_a_header() -> None:
    """Never by an address the server would fetch."""
    client, session = _client(post=_answer())

    assert client.send_image("7", b"jpeg") is True
    call = session.post.call_args
    assert call.args == ("http://plex.test/library/metadata/7/posters",)
    assert (call.kwargs["data"], call.kwargs["headers"]["X-Plex-Token"]) == (b"jpeg", _TOKEN)
    assert call.kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    ("answer", "there"), [(_answer(), True), (_answer(status=503), False), (OSError("down"), False)]
)
def test_whether_the_server_is_there_is_asked_each_time(answer: Any, there: bool) -> None:
    """Kept from an earlier answer, it would take a server gone since for one that fails on a single medium."""
    client, session = _client(get=answer)

    assert (client.answers(), client.answers()) == (there, there)
    assert [call.args for call in session.get.call_args_list] == [("http://plex.test/identity",)] * 2


@pytest.mark.parametrize("environment", ["dev", "staging"])
def test_a_sandbox_never_sends_an_image(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    """Plex keeps what is sent for the show, server-wide: it would be listed in production's own sections."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    client, session = _client(post=_answer())

    assert (client.may_send(), client.send_image("7", b"jpeg")) == (False, False)
    assert session.mock_calls == []


def test_an_image_is_chosen_by_its_name_and_only_the_image_is_unlocked() -> None:
    """No other field of the item is written."""
    client, session = _client(put=_answer())

    assert (client.choose_image("7", "metadata://posters/5c"), client.unlock_image("7")) == (True, True)
    assert [
        (call.args[0].removeprefix("http://plex.test"), call.kwargs["params"]) for call in session.put.mock_calls
    ] == [
        ("/library/metadata/7/poster", {"url": "metadata://posters/5c"}),
        ("/library/metadata/7", {"thumb.locked": "0"}),
    ]


@pytest.mark.parametrize("answer", [_answer(status=500), _answer(status=302), OSError(_TOKEN)])
def test_a_refusal_is_no_success_and_the_token_is_not_logged(answer: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """A redirection is not followed, and is no acceptance."""
    client, _session = _client(put=answer, post=answer)

    assert (client.send_image("7", b""), client.choose_image("7", "x"), client.unlock_image("7")) == (False,) * 3
    said = capsys.readouterr()
    assert _TOKEN not in said.out + said.err


def test_only_the_episodes_of_the_folder_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A film under the same section is none."""
    folder = "/d1/series/Show"
    entries = [
        {"ratingKey": "7", "grandparentRatingKey": "70", "Media": [{"Part": [{"file": f"{folder}/Saison 01/a.mkv"}]}]},
        {"ratingKey": "8", "Media": [{"Part": [{"file": f"{folder}/b.mkv"}]}]},
    ]
    client, _session = _client(get=_answer(entries))
    monkeypatch.setattr(client, "sections", lambda: [MagicMock(key="2", locations=["/d1/series"])])

    found = client.episodes_under(Path(folder))

    assert found is not None
    assert {item.rating_key for item in found} == {"7"}
