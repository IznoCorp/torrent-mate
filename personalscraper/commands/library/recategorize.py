"""List the filed media today's rules would file in another category, and move the ones named.

Without a selection it only lists. ``--only <provider:id>`` selects, ``--apply`` moves: the folder is renamed on its
disk, with the seeding records, the journeys, the index and Plex following it. Nothing is copied, merged or deleted.
A move cut half way is finished by the next ``--apply``. ``--undo`` takes the last move back.

Examples:
    personalscraper library-recategorize
    personalscraper library-recategorize --only tvdb:12345
    personalscraper library-recategorize --only tvdb:12345 --only tmdb:603 --apply
    personalscraper library-recategorize --undo --apply
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from personalscraper.cli_app import app
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_helpers.output import emit, for_interface, print_payload
from personalscraper.i18n import format_decimal, t, t_code
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.library.misfiled import AskCountries, Listing, Misfiled, Why
    from personalscraper.app.library.refiling import Move, Refiling
    from personalscraper.conf.models.config import Config

log = get_logger("commands.library.recategorize")


@app.command("library-recategorize", help=t("cli_library.recategorize.command_help"))
@handle_cli_errors
def library_recategorize(
    ctx: typer.Context,
    only: list[str] | None = typer.Option(None, "--only", help=t("cli_library.recategorize.only_help")),
    apply: bool = typer.Option(False, "--apply", help=t("cli_library.recategorize.apply_help")),
    undo: bool = typer.Option(False, "--undo", help=t("cli_library.recategorize.undo_help")),
) -> None:
    """List the misfiled media, or with a selection say, and with ``--apply`` make, their moves.

    Args:
        ctx: Typer context carrying the loaded configuration.
        only: The media selected, ``<provider>:<id>``, repeated or comma-separated.
        apply: Move them; the default only says what would be done.
        undo: Take the last move back instead.

    Raises:
        typer.Exit: Code 1 when a selected move is refused or was stopped.
    """
    from personalscraper.app.library.misfiled import Why  # noqa: PLC0415
    from personalscraper.app.library.refiling import Refused  # noqa: PLC0415

    config = ctx.obj.config
    selected = [one.strip() for typed in only or [] for one in typed.split(",") if one.strip()]
    done: list[str] = []
    refused: list[str] = []
    listing: Listing | None = None
    if undo and selected:
        refused.append(_refusal("", Why.UNDO_TAKES_NO_SELECTION))
    else:
        try:
            with _refiling(config) as refiling:
                pending = _finish_pending(config, refiling, apply=apply, done=done, refused=refused)
                if undo:
                    _undo(config, refiling, pending, apply=apply, done=done, refused=refused)
                else:
                    listing = _listing(config)
                    _move(config, refiling, listing, selected, pending, apply=apply, done=done, refused=refused)
        except Refused as exc:
            refused.append(_refusal("", exc.code, exc.params))

    payload: dict[str, Any] = {
        "apply": apply,
        "media_moved" if apply else "media_to_move": len(done),
        "media_refused": len(refused),
        "media_not_judged": len(listing.unjudged) if listing else 0,
        "misfiled_groups": _groups(config, listing, done, refused, selected=bool(selected) or undo),
    }
    emit(payload, rich_renderer=lambda: _print(payload))
    if refused:
        raise typer.Exit(code=1)


def _finish_pending(
    config: Config, refiling: Refiling, *, apply: bool, done: list[str], refused: list[str]
) -> list[Move]:
    """Bring the moves a cut left to their end, or say there are some.

    Args:
        config: The configuration.
        refiling: The act.
        apply: Finish them; else only say them.
        done: Where the finished ones are said.
        refused: Where those that cannot be are said.

    Returns:
        Those still under way.
    """
    from personalscraper.app.library.misfiled import Why  # noqa: PLC0415
    from personalscraper.app.library.refiling import MOVING, Refused, read_moves  # noqa: PLC0415

    left = []
    for move in read_moves(Path(config.paths.data_dir)):
        if move.state != MOVING:
            continue
        if not apply:
            left.append(move)
            refused.append(_refusal(_named(move), Why.PENDING))
            continue
        try:
            made = refiling.finish(move)
        except Refused as exc:
            left.append(move)
            refused.append(_refusal(_named(move), exc.code, exc.params))
        except (OSError, sqlite3.Error) as exc:
            log.error("library_recategorize.stopped", move=move.id, error=str(exc))
            left.append(move)
            refused.append(_refusal(_named(move), Why.STOPPED))
        else:
            if made:
                done.append(t("cli_library.recategorize.finished_line", name=_named(move)))
    return left


def _move(
    config: Config,
    refiling: Refiling,
    listing: Listing,
    selected: Sequence[str],
    pending: Sequence[Move],
    *,
    apply: bool,
    done: list[str],
    refused: list[str],
) -> None:
    """Say, or make, the move of each medium selected.

    Args:
        config: The configuration.
        refiling: The act.
        listing: What today's rules say of the library.
        selected: The names typed.
        pending: The moves still under way, whose media are not moved again.
        apply: Move.
        done: Where the moves are said.
        refused: Where the refusals are said.
    """
    from personalscraper.app.library.misfiled import Why  # noqa: PLC0415
    from personalscraper.app.library.refiling import Refused, move_of  # noqa: PLC0415

    seen: set[int] = set()
    for ref in selected:
        found = [one for one in listing.misfiled if one.medium.named(ref)]
        unjudged = [one for one in listing.unjudged if one.medium.named(ref)]
        if len(found) + len(unjudged) > 1:
            refused.append(_refusal(ref, Why.AMBIGUOUS))
            continue
        if unjudged:
            refused.append(_refusal(unjudged[0].medium.title, unjudged[0].why))
            continue
        if not found:
            refused.append(_refusal(ref, Why.NOT_MISFILED))
            continue
        medium = found[0].medium
        if medium.item_id in seen:
            continue
        seen.add(medium.item_id)
        try:
            if any(move.item_id == medium.item_id for move in pending):
                raise Refused(Why.PENDING)
            move = move_of(config, found[0])
            if apply:
                refiling.make(move)
            else:
                refiling.check(move)
        except Refused as exc:
            refused.append(_refusal(medium.title, exc.code, exc.params))
        except (OSError, sqlite3.Error) as exc:
            log.error("library_recategorize.stopped", item_id=medium.item_id, error=str(exc))
            refused.append(_refusal(medium.title, Why.STOPPED))
        else:
            done.append(t("cli_library.recategorize.move_line", name=medium.title, old=move.old, new=move.new))


def _undo(
    config: Config,
    refiling: Refiling,
    pending: Sequence[Move],
    *,
    apply: bool,
    done: list[str],
    refused: list[str],
) -> None:
    """Say, or take, the last move back.

    Args:
        config: The configuration.
        refiling: The act.
        pending: The moves still under way, which come first.
        apply: Take it back.
        done: Where the move is said.
        refused: Where the refusal is said.
    """
    from personalscraper.app.library.misfiled import Why  # noqa: PLC0415
    from personalscraper.app.library.refiling import Refused, last_move, way_back  # noqa: PLC0415

    if pending:
        return  # said already: which move was the last is not settled while one is cut
    last = last_move(Path(config.paths.data_dir))
    if last is None:
        refused.append(_refusal("", Why.NOTHING_TO_UNDO))
        return
    back = way_back(last)
    try:
        if apply:
            refiling.make(back)
        else:
            refiling.check(back)
    except Refused as exc:
        refused.append(_refusal(last.title, exc.code, exc.params))
    except (OSError, sqlite3.Error) as exc:
        log.error("library_recategorize.stopped", move=back.id, error=str(exc))
        refused.append(_refusal(last.title, Why.STOPPED))
    else:
        done.append(t("cli_library.recategorize.move_line", name=last.title, old=back.old, new=back.new))


def _named(move: Move) -> str:
    """How a move under way is said.

    Args:
        move: The move.

    Returns:
        Its title and its two places.
    """
    return t("cli_library.recategorize.move_line", name=move.title, old=move.old, new=move.new)


def _refusal(name: str, code: Why, params: Mapping[str, Any] | None = None) -> str:
    """One refusal, in words.

    Args:
        name: What was refused; empty for the whole run.
        code: Why.
        params: What the words name.

    Returns:
        The sentence.
    """
    named: dict[str, Any] = dict(params or {})
    why = t_code("cli_library.recategorize.refused", code, **named)
    return t("cli_library.recategorize.refused_line", name=name, reason=why) if name else why


def _groups(
    config: Config,
    listing: Listing | None,
    done: Sequence[str],
    refused: Sequence[str],
    *,
    selected: bool,
) -> list[dict[str, Any]]:
    """The result as titled lists: the listing by « from → to », or what was selected.

    Args:
        config: The configuration.
        listing: The library against today's rules, when it was read.
        done: The moves said.
        refused: The refusals.
        selected: Whether some were selected: the listing is then not repeated.

    Returns:
        The groups.
    """
    groups = []
    for title, notes in (
        (t("cli_library.recategorize.done_title"), done),
        (t("cli_library.recategorize.refused_title"), refused),
    ):
        if notes:
            groups.append({"title": title, "notes": list(notes)})
    if listing is None or selected:
        return groups
    by_way: dict[tuple[str, str], list[Any]] = {}
    for one in listing.misfiled:
        here = one.medium.folder.split("/")[0]
        by_way.setdefault((here, config.category(one.target).folder_name), []).append(one)
    for (old, new), found in sorted(by_way.items()):
        notes = [_medium_line(one) for one in found]
        total = _size(sum(one.medium.size_bytes for one in found))
        heading = t("cli_library.recategorize.way", old=old, new=new, media=len(found), size=total)
        groups.append({"title": heading, "notes": notes})
    if listing.unjudged:
        notes = [
            t(
                "cli_library.recategorize.unjudged_line",
                ref=one.medium.ref,
                name=one.medium.title,
                reason=t_code("cli_library.recategorize.refused", one.why),
            )
            for one in listing.unjudged
        ]
        groups.append({"title": t("cli_library.recategorize.unjudged_title"), "notes": notes})
    return groups


def _medium_line(one: Misfiled) -> str:
    """One misfiled medium in the listing.

    Args:
        one: It.

    Returns:
        Its id, title, size and disk, saying when it cannot be moved or is filed by default.
    """
    named: dict[str, Any] = {
        "ref": one.medium.ref,
        "name": one.medium.title,
        "size": _size(one.medium.size_bytes),
        "disk": one.medium.disk_label,
    }
    line = (
        t("cli_library.recategorize.medium_line", **named)
        if one.same_disk
        else t("cli_library.recategorize.other_disk_line", **named)
    )
    return f"{line} {t('cli_library.recategorize.by_default')}" if one.by_default else line


def _size(size_bytes: int) -> str:
    """A size in gigabytes.

    Args:
        size_bytes: The size.

    Returns:
        It, with its unit.
    """
    return f"{format_decimal(size_bytes / 1024**3)} {t('units.gb')}"


def _print(payload: Mapping[str, Any]) -> None:
    """Print the result: as facts the interface words, or as a terminal's lines.

    Args:
        payload: The result.
    """
    if for_interface():
        print_payload(dict(payload))
        return
    # ``typer.echo``, not the Rich console: a folder such as ``Title [UNCUT]`` is not markup.
    for group in payload["misfiled_groups"]:
        typer.echo(group["title"])
        for note in group["notes"]:
            typer.echo("  " + note)
    counts: dict[str, Any] = {
        "moved": payload.get("media_moved", payload.get("media_to_move")),
        "refused": payload["media_refused"],
        "unjudged": payload["media_not_judged"],
    }
    typer.echo(
        t("cli_library.recategorize.summary_applied", **counts)
        if payload["apply"]
        else t("cli_library.recategorize.summary_dry", **counts)
    )


def _listing(config: Config) -> Listing:
    """Judge the library against today's rules.

    Args:
        config: The configuration.

    Returns:
        The listing.
    """
    from personalscraper.app.library.misfiled import list_misfiled  # noqa: PLC0415

    assert config.indexer.db_path is not None, "indexer.db_path is resolved at load"
    return list_misfiled(config, config.indexer.db_path, _countries_asker(config))


def _countries_asker(config: Config) -> AskCountries:
    """Ask TVDB, then TMDB, where a medium comes from; the providers are built at the first question.

    Args:
        config: The configuration.

    Returns:
        The asker: the two-letter codes, or ``None`` when no provider says.
    """
    built: list[Any] = []

    def ask(kind: str, ids: Mapping[str, int | str]) -> tuple[str, ...] | None:
        from personalscraper.app.composition import build_provider_registry  # noqa: PLC0415
        from personalscraper.cli_helpers import get_settings  # noqa: PLC0415
        from personalscraper.core.event_bus import EventBus  # noqa: PLC0415

        try:
            if not built:
                built.append(build_provider_registry(config, get_settings(), event_bus=EventBus()))
        except Exception as exc:  # noqa: BLE001 — no provider: the medium is said not judged
            log.warning("library_recategorize.providers_unbuilt", error=str(exc))
            return None
        for provider in ("tvdb", "tmdb"):
            if provider not in ids:
                continue
            try:
                client = built[0].get(provider)
                details = (client.get_tv if kind == "show" else client.get_movie)(ids[provider])
            except Exception as exc:  # noqa: BLE001 — whatever the client raises: ask the other
                log.warning("library_recategorize.country_unread", provider=provider, error=str(exc))
                continue
            countries = tuple(details.origin_countries or details.production_countries)
            if countries:
                return countries
        return None

    return ask


def _torrents_of(config: Config) -> Callable[[], Sequence[Any]] | None:
    """How the client's torrents are listed.

    Args:
        config: The configuration.

    Returns:
        The lister; ``None`` when no client is configured.
    """
    from personalscraper.app.tunnels.facts import SharedTorrentClient  # noqa: PLC0415

    return SharedTorrentClient(config.torrent).every if config.torrent.active else None


@contextmanager
def _refiling(config: Config) -> Iterator[Refiling]:
    """Build the act over the environment's stores, client and Plex.

    Args:
        config: The configuration.

    Yields:
        The act.
    """
    from contextlib import closing  # noqa: PLC0415

    from personalscraper import cli_helpers  # noqa: PLC0415
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415
    from personalscraper.api.plex import PlexClient  # noqa: PLC0415
    from personalscraper.app.library.plex_gone import PlexGone  # noqa: PLC0415
    from personalscraper.app.library.refiling import Refiling  # noqa: PLC0415
    from personalscraper.app.store.store import AppStore  # noqa: PLC0415
    from personalscraper.conf.environment import StoreName, store_path  # noqa: PLC0415
    from personalscraper.conf.plex_scope import library_settings  # noqa: PLC0415
    from personalscraper.core.app_store import ensure_app_schema  # noqa: PLC0415
    from personalscraper.core.filing_port import JourneysToo  # noqa: PLC0415
    from personalscraper.indexer.destructive_journal import AppDestructionJournal  # noqa: PLC0415
    from personalscraper.indexer.library_view import LibraryIndex  # noqa: PLC0415

    settings = cli_helpers.get_settings()
    server = library_settings(config, settings)
    assert config.indexer.db_path is not None, "indexer.db_path is resolved at load"
    ensure_app_schema(config.app_db_path)

    @contextmanager
    def records() -> Iterator[Any]:
        with closing(build_acquire_store(config.acquire)) as store:
            yield JourneysToo(store.seed, config.app_db_path)

    app_store = AppStore(store_path(Path(config.paths.data_dir), StoreName.APP))
    try:
        plex = None
        if server.plex_token:
            plex = PlexGone(
                PlexClient(server.plex_url, server.plex_token),
                LibraryIndex(config.indexer.db_path),
                store=app_store,
                config=config,
            )
        yield Refiling(
            config,
            records=records,
            torrents=_torrents_of(config),
            journal=AppDestructionJournal(config.app_db_path),
            plex=plex,
        )
    finally:
        app_store.close()
