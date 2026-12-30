"""A worker that files a medium, and dies at the change of a file it is told: a real process, a real SIGKILL.

Run as a program, it loads the engine once, then forks a worker for each order read on its input: a file change is
counted as Python announces it (its audit events), and the worker kills itself just before the one it is told.
"""

from __future__ import annotations

import errno
import json
import os
import pickle
import signal
import subprocess
import sys
import traceback
from pathlib import Path
from pkgutil import resolve_name
from typing import Any

#: The changes counted: every one a dispatch makes itself, the start of its rsync among them.
_CHANGES = frozenset({"os.rename", "os.remove", "os.rmdir", "os.mkdir", "subprocess.Popen", "shutil.rmtree"})


def _say(order: dict[str, Any], **said: Any) -> None:
    """Append a line to what the workers of one filing said, on the disk before the next change.

    Args:
        order: The order.
        said: What to say.
    """
    with open(order["said"], "a", encoding="utf-8") as out:
        out.write(json.dumps(said) + "\n")


def _die_at(order: dict[str, Any]) -> None:
    """Have this process killed just before its Nth change of a file.

    Args:
        order: The order: ``at`` is the N, and ``under`` what a change counted touches.
    """
    met = 0

    def hook(event: str, args: tuple[object, ...]) -> None:
        nonlocal met
        if event not in _CHANGES or not any(root in f"{args[0]} {args[1:2]}" for root in order["under"]):
            return
        met += 1
        if met == order["at"]:
            with open(order["said"], "a", encoding="utf-8") as out:
                out.write(json.dumps({"killed_before": f"{event} {args[0]}"}) + "\n")
            os.kill(os.getpid(), signal.SIGKILL)

    sys.addaudithook(hook)


def _refuse_from(order: dict[str, Any]) -> None:
    """Have the disk refuse every rename from the Nth on, as one pulled out does.

    Args:
        order: The order: ``refused_from`` is the N, the first of ``under`` the disk, and ``lose`` the command that
            takes the disk away at that rename; without it the disk stays and refuses each.
    """
    real, met = os.rename, 0

    def rename(old: Any, new: Any, **kwargs: Any) -> None:
        nonlocal met
        met += str(new).startswith(order["under"][0])
        if "lose" in order:
            if met == order["refused_from"]:
                _say(order, refused=str(new))
                subprocess.run(order["lose"], check=True, stdout=subprocess.DEVNULL)
        elif met >= order["refused_from"]:
            _say(order, refused=str(new))
            raise OSError(errno.ENXIO, "Device not configured", str(new))
        real(old, new, **kwargs)

    os.rename = rename


def _file(order: dict[str, Any]) -> None:
    """File the medium as its journey's worker does.

    Args:
        order: The order; ``die_in`` names a function at whose call the worker is killed, ``rsync`` the folder of the
            ``rsync`` it runs.
    """
    from uuid import uuid4

    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus, current_correlation_id
    from personalscraper.core.sqlite import _fs_probe
    from personalscraper.dispatch import _whole, commit_record, doubles
    from personalscraper.dispatch.dispatcher import Dispatcher
    from personalscraper.dispatch.events import ItemDispatched
    from personalscraper.dispatch.media_index import MediaIndex

    config = pickle.loads(Path(order["config"]).read_bytes())
    source, bus = Path(order["source"]), EventBus()
    real, disk = _fs_probe._is_mount_root, order["under"][0]
    # The library disk is a mounted one, a folder standing in for it or not, as long as its own file is there.
    _fs_probe._is_mount_root = lambda path: Path(disk, ".here").exists() if path == disk else real(path)
    # A stand-in of a video lasts as long as it weighs.
    doubles.seconds_of = lambda video, **_: float(video.stat().st_size)
    _whole.played_minutes = _whole.video_minutes = lambda video: float(video.stat().st_size)
    current_correlation_id.set(str(uuid4()))

    notices: list[ItemDispatched] = []
    bus.subscribe(ItemDispatched, notices.append)
    index = MediaIndex(config.indexer.db_path, event_bus=bus)
    dispatcher = Dispatcher(config, Settings(_env_file=None), index, event_bus=bus)
    if order.get("rsync"):
        os.environ["PATH"] = f"{order['rsync']}{os.pathsep}{os.environ['PATH']}"
    _die_at(order)
    if order.get("refused_from"):
        _refuse_from(order)
    if "die_in" in order:
        owner, _, name = order["die_in"].rpartition(".")
        setattr(resolve_name(owner), name, lambda *args, **kwargs: os.kill(os.getpid(), signal.SIGKILL))
    # As ``open_engine_kernels`` does: the notices are sent beside the dispatch, and over before the records go.
    with commit_record.keeping_until_told(), commit_record.filing_for_journey(order["journey"]):
        commit_record.tell_untold_filings(config.paths.data_dir, bus, _saved(order).get)
        if order["journey"] not in _saved(order):
            try:
                _dispatch(order, dispatcher, source, config.paths.data_dir)
            except (commit_record.DiskAway, getattr(commit_record, "CutFilingWaits", commit_record.DiskAway)):
                _say(order, result="waits")
        for event in notices:
            _say(order, notice=event.correlation_id, action=event.action, adds=event.adds_media, arrived=event.episodes)


def _saved(order: dict[str, Any]) -> dict[str, str]:
    """The folder each journey saved, as the store of the tunnels would answer.

    Args:
        order: The order.

    Returns:
        The folders, by journey.
    """
    said = Path(order["said"])
    lines = said.read_text(encoding="utf-8").splitlines() if said.exists() else []
    return {one["journey"]: one["saved"] for one in map(json.loads, lines) if "saved" in one}


class _Chosen:
    """The last chosen wins, over the units a later choice holds."""

    def __init__(self, order: dict[str, Any]) -> None:
        """Read which are held.

        Args:
            order: The order: ``later`` names the release in place of each, by ``season x episode``, or by ``film``.
        """
        self.brought_by: dict[str, Any] = {}
        self._order = order

    def held_by(self, season: int | None, episode: int | None) -> str | None:
        """Name the later choice that holds a unit.

        Args:
            season: The season.
            episode: The episode.

        Returns:
            Its release; ``None`` for a unit none holds.
        """
        name = self._order["later"].get("film" if season is None else f"{season}x{episode}")
        return None if name is None else str(name)

    def filed(self, result: Any) -> None:
        """Say what is recorded as in place.

        Args:
            result: The filed dispatch's result.
        """
        _say(self._order, recorded=[list(one) for one in result.episodes_filed])


def _dispatch(order: dict[str, Any], dispatcher: Any, source: Path, data_dir: Path) -> None:
    """Dispatch the medium as the kernel of a tunnel does.

    Args:
        order: The order.
        dispatcher: The dispatcher.
        source: The staged medium.
        data_dir: The environment's data directory.
    """
    from personalscraper.dispatch.commit_record import cut_filing_of
    from personalscraper.dispatch.filing_signal import listening_for_complete_filing

    chosen = _Chosen(order) if order.get("later") else None
    judged = () if chosen is None else (lambda _media_type: chosen,)
    if cut_filing_of(data_dir, source, order["journey"], *judged) is None and not source.is_dir():
        _say(order, result="files_absent")
        return
    dispatch = dispatcher.dispatch_movie if order["category"] == "movies" else dispatcher.dispatch_tvshow
    with listening_for_complete_filing(lambda folder: _say(order, saved=str(folder), journey=order["journey"])):
        result = dispatch(source, order["category"], disk_lock=True, precedence=chosen)
    reason = result.step_reason
    _say(order, result=result.action, why=None if reason is None else [reason.code.value, dict(reason.params)])


def main() -> None:
    """Fork a worker for each order, and answer how it ended."""
    from personalscraper.config import Settings  # noqa: F401 — loaded once, for every worker
    from personalscraper.dispatch import commit_record, dispatcher, media_index  # noqa: F401 — idem
    from personalscraper.scraper import episode_manager  # noqa: F401 — idem

    for line in sys.stdin:
        order = json.loads(line)
        worker = os.fork()
        if worker == 0:
            status = 0
            try:
                sys.stdout = sys.stderr
                _file(order)
            except BaseException:
                traceback.print_exc()
                status = 1
            finally:
                os._exit(status)
        _pid, ended = os.waitpid(worker, 0)
        print(json.dumps(-ended if os.WIFSIGNALED(ended) else os.waitstatus_to_exitcode(ended)), flush=True)


if __name__ == "__main__":
    main()
