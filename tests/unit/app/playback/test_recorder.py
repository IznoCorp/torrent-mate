"""Playback ticks in, viewings out: each rule of the recording, on invented ticks."""

from __future__ import annotations

from personalscraper.app.playback.recorder import Recorder
from tests.unit.app.playback.sessions import session


def test_a_session_seen_for_the_first_time_opens_a_viewing() -> None:
    """One viewing per session."""
    recorder = Recorder()

    first = recorder.tick(100.0, [session(position_ms=5000)])
    assert (first.opened[0].started_at, first.opened[0].watched_s) == (100.0, 0.0)
    again = recorder.tick(110.0, [session(position_ms=15000)])

    assert [one.session.rating_key for one in first.opened] == ["901"]
    assert (first.changed, again.changed, again.opened) == (True, False, [])


def test_time_watched_grows_only_while_it_plays_and_by_thirty_seconds_a_gap() -> None:
    """A pause adds nothing; a long silence adds thirty seconds, no more."""
    recorder = Recorder()
    [live] = recorder.tick(0.0, [session()]).opened

    recorder.tick(10.0, [session(position_ms=10000)])
    recorder.tick(20.0, [session(position_ms=20000, state="paused")])
    recorder.tick(30.0, [session(position_ms=20000, state="paused")])
    recorder.tick(500.0, [session(position_ms=20000)])
    recorder.tick(900.0, [session(position_ms=420000)])

    assert live.watched_s == 20.0 + 30.0


def test_it_is_finished_at_the_server_s_own_threshold() -> None:
    """The percentage is Plex's setting."""
    recorder = Recorder(threshold_pct=85)
    [live] = recorder.tick(0.0, [session(position_ms=840_000)]).opened
    assert live.finished is False

    recorder.tick(10.0, [session(position_ms=850_000)])
    assert live.finished is True
    # Seeking back does not unwatch.
    recorder.tick(20.0, [session(position_ms=0)])
    assert live.finished is True


def test_a_new_item_in_the_same_session_closes_one_viewing_and_opens_the_next() -> None:
    """The next episode is a viewing of its own."""
    recorder = Recorder()
    [first] = recorder.tick(0.0, [session()]).opened

    tick = recorder.tick(10.0, [session(rating_key="902")])

    assert tick.closed == [first]
    assert [one.session.rating_key for one in tick.opened] == ["902"]


def test_a_session_gone_closes_its_viewing() -> None:
    """Closed as it was last seen, the gap added no further than it was heard."""
    recorder = Recorder()
    [live] = recorder.tick(0.0, [session()]).opened
    recorder.tick(10.0, [session(position_ms=10000)])

    tick = recorder.tick(400.0, [])

    assert (tick.closed, tick.changed, live.ticked_at) == ([live], True, 10.0)
    assert recorder.tick(410.0, []).changed is False


def test_it_is_saved_at_each_change_of_state_and_every_minute() -> None:
    """A crash loses one minute."""
    recorder = Recorder()
    recorder.tick(0.0, [session()])

    assert recorder.tick(10.0, [session(position_ms=10000)]).saved == []
    assert len(recorder.tick(20.0, [session(position_ms=20000, state="paused")]).saved) == 1
    assert recorder.tick(70.0, [session(position_ms=20000, state="paused")]).saved == []
    assert len(recorder.tick(80.0, [session(position_ms=20000, state="paused")]).saved) == 1


def test_a_jump_and_a_change_of_delivery_are_changes_and_a_plain_tick_is_not() -> None:
    """What the pages are told of: not each tick."""
    recorder = Recorder()
    recorder.tick(0.0, [session()])

    assert recorder.tick(10.0, [session(position_ms=12000)]).changed is False
    assert recorder.tick(20.0, [session(position_ms=400_000)]).changed is True
    assert recorder.tick(30.0, [session(position_ms=410_000, delivery="converted")]).changed is True


def test_trailers_music_and_unknown_people_are_not_recorded() -> None:
    """Films and episodes of a known account alone."""
    recorder = Recorder()

    tick = recorder.tick(
        0.0,
        [session(session_key="2", kind="clip"), session(session_key="3", kind="track"), session(account_id=None)],
    )

    assert (tick.opened, tick.changed) == ([], False)
