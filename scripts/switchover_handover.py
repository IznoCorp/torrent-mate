"""Carry to production what the preprod holds that is kept: the switchover's handover, run by hand.

    python scripts/switchover_handover.py --since <follow id or date>            # says what it would do
    python scripts/switchover_handover.py --since <…> --apply                    # does it; run again to resume
    python scripts/switchover_handover.py --since <…> --verify                   # checks it, right after

Run with production named (``PERSONALSCRAPER_ENV``, ``PERSONALSCRAPER_CONFIG``, ``PERSONALSCRAPER_ENV_FILE``).
``--since`` is the operator's cut and has no default: what was asked from it on leaves. The dry run and
``--verify`` write nothing. ``--apply`` needs both environments' supervisors stopped. Its place in the day, and
the way back, are in ``docs/reference/operations.md``.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from dotenv import dotenv_values

from personalscraper.api.plex import PlexClient
from personalscraper.api.torrent.qbittorrent import build_client
from personalscraper.app.handover.carry import (
    Report,
    apply_handover,
    preview_handover,
    read_journal,
    verify_handover,
)
from personalscraper.app.handover.selection import HandoverRefused, Side, select
from personalscraper.app.reprise.plan import check_environment, check_supervisor_stopped, check_workers_stopped
from personalscraper.app.reprise.refusals import RepriseRefused
from personalscraper.app.reprise.target import StorePaths, open_target
from personalscraper.conf.environment import ENV_VAR, Environment, current_environment
from personalscraper.conf.loader import load_config, load_config_dir
from personalscraper.conf.plex_scope import library_settings
from personalscraper.config import get_settings
from personalscraper.i18n import t_code


def load_preprod(config_dir: Path) -> Side:
    """Load the preprod's configuration under its own name: its stores are named after its environment.

    Args:
        config_dir: Its configuration directory.

    Returns:
        The preprod.
    """
    before = os.environ.get(ENV_VAR)
    os.environ[ENV_VAR] = Environment.STAGING.value
    try:
        config = load_config_dir(config_dir)
        return Side(config, StorePaths.of(config))
    finally:
        if before is None:
            del os.environ[ENV_VAR]
        else:
            os.environ[ENV_VAR] = before


def check_stopped(side: Side) -> None:
    """Refuse while an environment's supervisor or one of its workers runs.

    Args:
        side: The environment.

    Raises:
        RepriseRefused: Something of it runs.
    """
    with open_target(side.stores) as target:
        check_supervisor_stopped(target, time.time())
        check_workers_stopped(side.config.paths.data_dir, target, time.time())


def main(argv: Sequence[str] | None = None) -> int:
    """Run the handover.

    Args:
        argv: The arguments, the command line's by default.

    Returns:
        0 when everything asked is done or holds, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", required=True, help="the cut: a preprod follow's id, or an ISO 8601 date")
    parser.add_argument("--preprod-config", type=Path, default=Path.home() / ".torrentmate" / "config-staging")
    parser.add_argument("--include", action="append", default=[], help="a folder name that leaves whatever its date")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--allow-copy", action="store_true", help="copy a folder that cannot be hard-linked")
    args = parser.parse_args(argv)

    if current_environment() is not Environment.PROD:
        print(f"refused: run with {ENV_VAR}=prod and production's configuration", file=sys.stderr)
        return 1
    report = Report()
    try:
        preprod = load_preprod(args.preprod_config)
        config = load_config()
        check_environment(config)
        prod = Side(config, StorePaths.of(config))
        if args.apply:
            check_stopped(preprod)
            check_stopped(prod)
        settings = get_settings()
        env_file = os.environ.get("PERSONALSCRAPER_ENV_FILE")
        env = {**(dotenv_values(env_file) if env_file else {}), **os.environ}
        entry = preprod.config.torrent.clients[preprod.config.torrent.active]
        client = build_client(preprod.config.torrent.active, entry, {k: v for k, v in env.items() if v is not None})
        selection = select(
            preprod, prod, since=args.since, include=args.include, moved=list(read_journal(prod)["titles"])
        )
        if args.verify:
            wrong = verify_handover(preprod, prod, selection, client=client)
            for line in wrong:
                report.problem(line)
            report.say("the handover holds" if not wrong else f"{len(wrong)} things are wrong")
        elif args.apply:
            token = library_settings(prod.config, settings).plex_token
            plex = PlexClient(settings.plex_url, token) if token else None
            apply_handover(
                preprod,
                prod,
                selection,
                client=client,
                plex=plex,
                settings=settings,
                report=report,
                allow_copy=args.allow_copy,
            )
            report.say(f"done, {len(report.problems)} not done")
        else:
            preview_handover(preprod, prod, selection, client=client, settings=settings, report=report)
            report.say("dry run: nothing was written")
    except HandoverRefused as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 1
    except RepriseRefused as refused:
        print(t_code("cli_reprise.refusal", refused.code, language=None, **refused.params), file=sys.stderr)
        return 1
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
