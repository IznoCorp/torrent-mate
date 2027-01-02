"""The ``coherence-check`` job: the two checks of what the screens say, run each night.

Each check is the script a person runs by hand (``scripts/check-acquisition-coherence.py`` and
``scripts/check-library-coherence.py``), loaded from the checkout. Both only read: the stores, the
torrent client and the staging area. No library disk is read at night, so the library's rules about
files and filed folders stay with the run by hand.

What is found is no failure: the run closes ``warned``. A silent torrent client is what could not be
read: ``incomplete``, never an anomaly.
"""

from __future__ import annotations

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from personalscraper.app.jobs.base import JobResult
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus

log = get_logger(__name__)

_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"

#: How many titles are named for one rule.
_TITLES_NAMED = 3

#: The title the acquisition check gives a request with no follow: no title to name.
_NO_TITLE = "(no follow)"


def script(name: str) -> ModuleType:
    """Load one of the checks' scripts, once a process.

    Args:
        name: The script's file name, without its suffix.

    Returns:
        The module.
    """
    module_name = name.replace("-", "_")
    loaded = sys.modules.get(module_name)
    if loaded is not None:
        return loaded
    spec = spec_from_file_location(module_name, _SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    # Before it runs: its dataclasses look their own module up.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _facts(found: list[Any], *, client_read: bool) -> dict[str, str | int]:
    """What the checks found, as the facts the run is worded from.

    Args:
        found: The counted anomalies of both checks.
        client_read: Whether the torrent client answered.

    Returns:
        ``count``, ``client_unread`` (``1``) when it did not answer, and for each rule found its count and
        ``<rule>_titles``, the first titles it is about.
    """
    facts: dict[str, str | int] = {"count": len(found)}
    if not client_read:
        facts["client_unread"] = 1
    titles: dict[str, dict[str, None]] = {}
    for one in found:
        facts[one.rule] = int(facts.get(one.rule, 0)) + 1
        named = titles.setdefault(one.rule, {})
        if one.title != _NO_TITLE:
            named[one.title] = None
    for rule, named in titles.items():
        if named:
            said = ", ".join(list(named)[:_TITLES_NAMED])
            facts[f"{rule}_titles"] = said + ("…" if len(named) > _TITLES_NAMED else "")
    return facts


def run(config: Config, settings: Settings, *, event_bus: EventBus, row: RunRecorder | None) -> JobResult:
    """Run both checks, read-only.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Unused: a check says nothing while it runs.
        row: Unused: the worker records the result.

    Returns:
        Code ``0``, with what was found as facts and its lines; ``warned`` when something was found,
        ``incomplete`` when nothing was and the torrent client did not answer.

    Raises:
        Exception: A store is not there or cannot be read: the job failed.
    """
    acquisition, client_read = script("check-acquisition-coherence").gather(config)
    library, _staged = script("check-library-coherence").gather(config, read_disks=False)
    found = [one for one in (*acquisition, *library) if one.counted]
    log.info("coherence_checked", anomalies=len(found), client_read=client_read)
    return JobResult(
        0,
        warned=bool(found),
        incomplete=not found and not client_read,
        error_code=RunErrorCode.COHERENCE_CHECKED,
        error_params=_facts(found, client_read=client_read),
        error="\n".join(one.line() for one in found) or None,
    )
