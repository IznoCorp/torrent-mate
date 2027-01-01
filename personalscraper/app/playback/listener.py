"""The one listener on the Plex server: what plays now, and the viewings it leaves.

It holds the server's stream of notifications and reads ``/status/sessions`` after each, once a second at most;
without one, every :data:`PLAYING_S` while something plays and every :data:`IDLE_S` otherwise. The history is read
at start and every hour, the people at start and every day. It asks nothing else, and only reads.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from typing import Any, Final

from personalscraper.api.plex_playback import PlexPlayback
from personalscraper.app.playback.events import PlaybackChanged, RemoteMoved, ViewingRecorded
from personalscraper.app.playback.history import PlaybackHistory, item_ids, medium_ref
from personalscraper.app.playback.recorder import Live, Recorder
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["HEARD_AT_SETTING", "IDLE_S", "PLAYING_S", "PLEX_SETTING", "PlaybackListener"]

log = get_logger("app.playback.listener")

#: When the server was last heard, among ``app_setting``.
HEARD_AT_SETTING: Final = "playback.heard_at"
#: ``heard`` or ``away``: how the last reading went, among ``app_setting``.
PLEX_SETTING: Final = "playback.plex"
#: Seconds between two readings while something plays.
PLAYING_S: Final = 30.0
#: Seconds between two readings while nothing does.
IDLE_S: Final = 300.0
#: The least between two readings.
_LEAST_S: Final = 1.0
_HOUR_S: Final = 3600.0
_DAY_S: Final = 86400.0
#: How long after an unfinished viewing the same item carries it on.
_RESUME_S: Final = 86400.0
#: The waits before the stream is opened again, then the last one for ever.
_BACKOFF_S: Final = (5.0, 15.0, 60.0)


class PlaybackListener:
    """Records what plays. One per environment, in the supervisor."""

    def __init__(
        self,
        store: AppStore,
        client: PlexPlayback,
        history: PlaybackHistory,
        event_bus: EventBus,
        *,
        keep_days: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Keep what is listened to and what is written.

        Args:
            store: The environment's ``app.db``, on a connection of the listener's own.
            client: The server's reads.
            history: Reads the people and Plex's history.
            event_bus: Where the moves are said.
            keep_days: How many days of viewings are kept; ``None`` keeps everything.
            clock: Epoch seconds.
        """
        self._store = store
        self._client = client
        self._history = history
        self._bus = event_bus
        self._keep_days = keep_days
        self._clock = clock
        self._recorder = Recorder()
        self._threshold_read = False
        #: Item → its provider, id and resolution, read once.
        self._items: dict[str, tuple[tuple[str, str] | None, str | None]] = {}
        #: Viewing → the sum and count of the rates heard.
        self._rates: dict[int, tuple[int, int]] = {}
        self._caught_up_at = 0.0
        self._people_at = 0.0
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- The thread ---------------------------------------------------------

    def start(self) -> None:
        """Listen on threads of its own; the caller's loop waits for nothing."""
        self._thread = threading.Thread(target=self._run, name="playback-listener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop listening; what is open is closed at its last save by the next start."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        """Read until stopped; a failure is logged and tried again later."""
        failures = 0
        started = False
        while not self._stop.is_set():
            try:
                if not started:
                    self.start_state()
                    started = True
                    threading.Thread(target=self._listen, name="playback-stream", daemon=True).start()
                self.keep_up(self._clock())
                playing = self.read(self._clock())
                failures = 0
                wait = PLAYING_S if playing else IDLE_S
            except Exception as exc:  # noqa: BLE001 — the listener goes on; no token-bearing frame is logged
                log.warning("playback.listener_failed", error=type(exc).__name__)
                wait = _BACKOFF_S[min(failures, len(_BACKOFF_S) - 1)]
                failures += 1
            if self._stop.wait(_LEAST_S):
                break
            self._wake.wait(wait)
            self._wake.clear()

    def _listen(self) -> None:
        """Wake the reading at each notification; open the stream again when it ends."""
        failures = 0
        while not self._stop.is_set():
            for _event in self._client.notifications():
                failures = 0
                self._wake.set()
                if self._stop.is_set():
                    return
            if self._stop.wait(_BACKOFF_S[min(failures, len(_BACKOFF_S) - 1)]):
                return
            failures += 1

    # -- What is done at each reading ---------------------------------------

    def start_state(self) -> None:
        """Close what a stopped listener left open."""
        closed = self._store.playback.close_left_open()
        if closed:
            self._bus.emit(ViewingRecorded())

    def keep_up(self, now: float) -> None:
        """Read the people once a day and the history once an hour.

        Args:
            now: Epoch seconds.
        """
        if now - self._people_at >= _DAY_S and self._history.refresh_people(now):
            self._people_at = now
        if now - self._caught_up_at >= _HOUR_S:
            self._caught_up_at = now
            if self._history.catch_up(now, keep_days=self._keep_days):
                self._bus.emit(ViewingRecorded())

    def read(self, now: float) -> bool:  # noqa: C901 — one reading, its steps in order
        """Read what plays and write it down.

        Args:
            now: Epoch seconds.

        Returns:
            Whether something plays.
        """
        if not self._threshold_read:
            threshold = self._client.played_threshold()
            if threshold:
                self._recorder.threshold_pct = threshold
                self._threshold_read = True
        sessions = self._client.sessions()
        if sessions is None:
            # Not over: unknown. Nothing is closed, and the pages say since when Plex is not heard.
            if self._store.settings.setting(PLEX_SETTING) != "away":
                self._store.settings.set_setting(PLEX_SETTING, "away")
                self._moved()
            return bool(self._recorder.live)
        back = self._store.settings.setting(PLEX_SETTING) == "away"
        # WHAT MEMORY HOLDS IS WHAT THE STORE HOLDS: a write that fails is rolled back, so what this tick changed in
        # memory is undone with it, and the next reading starts from before it.
        before, rates = self._recorder.snapshot(), dict(self._rates)
        try:
            tick = self._recorder.tick(now, sessions)
            # What asks the server is asked before the writing holds the store.
            opened = [(live, *self._item_of(live)) for live in tick.opened]
            with self._store.immediate():
                for live in tick.closed:
                    self._close(live)
                for live, ref, resolution in opened:
                    self._open(live, ref, resolution, now)
                for live in tick.saved:
                    self._save(live)
                for live in self._recorder.live.values():
                    self._show(live, now)
                self._store.settings.set_setting(HEARD_AT_SETTING, str(now))
                self._store.settings.set_setting(PLEX_SETTING, "heard")
        except BaseException:
            self._recorder.restore(before)
            self._rates = rates
            raise
        if tick.changed or back:
            self._moved()
        if tick.closed:
            self._bus.emit(ViewingRecorded())
        return bool(self._recorder.live)

    def _item_of(self, live: Live) -> tuple[tuple[str, str] | None, str | None]:
        """Read the medium and the resolution of an item that starts.

        Args:
            live: The playback.

        Returns:
            The provider and id of the film or show, and the file's resolution; ``None`` where unknown.
        """
        session = live.session
        known = self._items.get(session.rating_key)
        if known is not None:
            return known
        item = self._client.medium(session.rating_key)
        of_show = None
        if session.kind == "episode" and session.show_key:
            of_show = self._client.medium(session.show_key)
        named = of_show if session.kind == "episode" else item
        ref = None if named is None else medium_ref(session.kind, named.guids)
        key = session.show_key if session.kind == "episode" else session.rating_key
        if named is not None and key:
            self._store.playback.put_item_ids(key, item_ids(named.guids))
        found = (ref, None if item is None else item.resolution)
        if item is not None:
            self._items[session.rating_key] = found
        return found

    def _open(self, live: Live, ref: tuple[str, str] | None, resolution: str | None, now: float) -> None:
        """Write a viewing that starts, or carry on the one the same item left unfinished.

        Args:
            live: The playback.
            ref: Its medium.
            resolution: The file's.
            now: Epoch seconds.
        """
        session, playback = live.session, self._store.playback
        assert session.account_id is not None  # the recorder records no other
        person = playback.person_of(session.account_id, name=session.account_name, now=now)
        device = None
        if session.player_id:
            device = playback.put_device(
                session.player_id,
                seen_at=now,
                name=session.player_name,
                platform=session.platform,
                product=session.product,
                version=session.version,
            )
        left = playback.resumable(person, device, session.rating_key, now - _RESUME_S)
        if left is not None:
            live.viewing_id = left.id
            live.started_at = left.started_at or live.started_at
            live.watched_s += left.watched_s or 0
            playback.update_viewing(left.id, {"ended_at": None, "saved_at": now})
            return
        provider, provider_id = ref if ref is not None else (None, None)
        live.viewing_id = playback.add_viewing(
            {
                "person_id": person,
                "device_id": device,
                "source": "heard",
                "kind": session.kind,
                "provider": provider,
                "provider_id": provider_id,
                "title": session.title or None,
                "show_title": session.show_title,
                "season": session.season,
                "episode": session.episode if session.kind == "episode" else None,
                "year": session.year,
                "rating_key": session.rating_key,
                "show_key": session.show_key or None,
                "started_at": live.started_at,
                "resolution_from": resolution,
                **self._moving(live),
            }
        )

    def _moving(self, live: Live) -> dict[str, Any]:
        """Give the columns that move while it plays.

        Args:
            live: The playback.

        Returns:
            Them.
        """
        session = live.session
        return {
            "saved_at": live.ticked_at,
            "watched_s": int(live.watched_s),
            "duration_s": None if session.duration_ms is None else session.duration_ms // 1000,
            "last_position_s": session.position_ms // 1000,
            "finished": live.finished,
            "at_home": session.local,
            "delivery": session.delivery,
            "resolution_to": session.resolution_to,
        }

    def _save(self, live: Live) -> None:
        """Write where a viewing stands.

        Args:
            live: The playback.
        """
        if live.viewing_id is not None:
            self._store.playback.update_viewing(live.viewing_id, self._moving(live))

    def _show(self, live: Live, now: float) -> None:
        """Write where a playback is now, and count its rate.

        Args:
            live: The playback.
            now: Epoch seconds.
        """
        if live.viewing_id is None:
            return
        session = live.session
        if session.kbps:
            total, count = self._rates.get(live.viewing_id, (0, 0))
            self._rates[live.viewing_id] = (total + session.kbps, count + 1)
        state = session.state if session.state in ("playing", "paused", "buffering") else "playing"
        self._store.playback.put_now(
            session_key=session.session_key,
            viewing_id=live.viewing_id,
            session_id=session.session_id,
            state=state,
            position_ms=session.position_ms,
            position_at=now,
            kbps=session.kbps,
            reason=session.reason,
            play_id=secrets.token_urlsafe(12),
        )

    def _moved(self) -> None:
        """Say that what plays moved, to those who see it and to those who command."""
        self._bus.emit(PlaybackChanged())
        # The remote's reader is not told of playbacks: it reads its devices again.
        self._bus.emit(RemoteMoved())

    def _close(self, live: Live) -> None:
        """Write the end of a viewing, and join to it the row of Plex's history read before it.

        Args:
            live: The playback.
        """
        self._store.playback.drop_now(live.session.session_key)
        if live.viewing_id is None:
            return
        total, count = self._rates.pop(live.viewing_id, (0, 0))
        values = self._moving(live) | {"ended_at": live.ticked_at, "mean_kbps": total // count if count else None}
        self._store.playback.update_viewing(live.viewing_id, values)
        self._store.playback.absorb_plex_row(live.viewing_id, 600.0)
