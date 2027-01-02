"""What YouTube answers of a video: removed, there, or nothing known."""

from __future__ import annotations

import pytest
import requests

from personalscraper.api import youtube


class _YouTube:
    """Answers one status, or is silent, and counts what it was asked."""

    def __init__(self, status: int | None) -> None:
        """Hold the status; ``None`` for a silence."""
        self.status = status
        self.asked: list[str] = []

    def get(self, url: str, *, params: dict[str, str], timeout: float) -> requests.Response:
        """Answer as the oEmbed address does."""
        self.asked.append(params["url"])
        if self.status is None:
            raise requests.ConnectTimeout
        answer = requests.Response()
        answer.status_code = self.status
        return answer


@pytest.mark.parametrize(
    ("status", "gone", "asked"),
    [
        (404, True, 1),
        (200, False, 1),
        (401, False, 2),
        (403, False, 2),
        (429, False, 2),
        (503, False, 2),
        (None, False, 2),
    ],
)
def test_only_a_video_youtube_says_it_has_not_is_gone(
    monkeypatch: pytest.MonkeyPatch, status: int | None, gone: bool, asked: int
) -> None:
    """A doubt is no removal, and is asked again; an answer is kept."""
    server = _YouTube(status)
    monkeypatch.setattr(youtube.requests, "get", server.get)
    videos = youtube.VideosGone(clock=lambda: 0.0)

    assert [videos("abcDEF12345"), videos("abcDEF12345")] == [gone, gone]
    assert server.asked == ["https://www.youtube.com/watch?v=abcDEF12345"] * asked


def test_an_answer_is_asked_again_a_day_later(monkeypatch: pytest.MonkeyPatch) -> None:
    """A video removed since is seen."""
    server, now = _YouTube(200), [0.0]
    monkeypatch.setattr(youtube.requests, "get", server.get)
    videos = youtube.VideosGone(clock=lambda: now[0])
    assert videos("abcDEF12345") is False

    server.status, now[0] = 404, 86_401.0

    assert videos("abcDEF12345") is True
