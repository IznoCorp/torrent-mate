"""CLI command: ``personalscraper grab`` — batch acquisition run (RP5b).

Drives ``AcquisitionService.run()`` over the requests a search found a release for.
``--dry-run`` searches + filters + ranks for the same ones, but never fetches, adds nor tells anyone.
``--limit N`` caps the number of items attempted in one run.

Registered against the shared Typer ``app`` (imported side-effect in cli.py).
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

import typer
from rich.console import Console

from personalscraper import cli_helpers
from personalscraper.app.notifications.wiring import push_replaced
from personalscraper.app.supervisor.acquisition_execution import grab_counts, refused_error
from personalscraper.app.supervisor.model import JobKind
from personalscraper.cli_app import command_with_telemetry
from personalscraper.cli_helpers import (
    handle_cli_errors,
    per_step_boundary,
)
from personalscraper.cli_state import state
from personalscraper.commands import acquisition_queue
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.commands.acquisition_surroundings import blind_error
from personalscraper.commands.acquisition_surroundings import reconcile_before_run as _reconcile_before_run
from personalscraper.commands.acquisition_surroundings import reswitch_before_run as _reswitch_before_run
from personalscraper.commands.acquisition_surroundings import tell_replaced as _tell_replaced
from personalscraper.i18n import t
from personalscraper.subscribers.redis_stream import build_redis_publisher

if TYPE_CHECKING:
    from collections.abc import Mapping

    from personalscraper.acquire._filters import Screened
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.cost_limits import AskLimits, CostLimits
    from personalscraper.acquire.desired import QualityProfile
    from personalscraper.acquire.service import AcquisitionService
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.conf.models.api_config import TrackerProviderConfig


@command_with_telemetry("grab", help=t("cli_acquisition.grab.help"))
@handle_cli_errors
def grab(
    ctx: typer.Context,
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help=t("cli_acquisition.grab.dry_run_help"),
    ),
    limit: int | None = typer.Option(
        None,
        "--limit",
        "-n",
        help=t("cli_acquisition.grab.limit_help"),
    ),
    followed_id: int | None = typer.Option(
        None,
        "--followed-id",
        help=t("cli_acquisition.grab.followed_id_help"),
    ),
) -> None:
    """Run the grab loop — search trackers and add top-ranked torrents.

    While a supervisor's lease is live the pass is asked through the queue and followed instead
    (:mod:`personalscraper.commands.acquisition_queue`); ``--dry-run`` always runs here.
    """
    config = ctx.obj.config
    assert config is not None  # guaranteed by callback
    console = state["console"]

    if not dry_run and acquisition_queue.supervised(config, console):
        acquisition_queue.queue_pass(config, console, JobKind.GRAB, followed_id=followed_id, limit=limit)
        return

    settings = cli_helpers.get_settings()
    with (
        cli_run_row(config, "grab", dry_run=dry_run, followed_id=followed_id) as run_rec,
        per_step_boundary(config, settings, build_torrent_client=not dry_run, trial=dry_run) as app_context,
    ):
        redis_publisher = None if dry_run else build_redis_publisher(app_context.event_bus, config.web, origin="cli")
        try:
            acquire = app_context.acquire
            if acquire is None:
                msg = t("cli_acquisition.grab.no_context")
                console.print("[red]" + msg + "[/red]")
                raise typer.Exit(1)

            if dry_run:
                from personalscraper.acquire import build_search_service  # noqa: PLC0415 — only for a preview
                from personalscraper.acquire.cost_limits import cost_limits_of  # noqa: PLC0415 — likewise
                from personalscraper.acquire.general_profile import general_profile  # noqa: PLC0415 — likewise

                if acquire.store is None:
                    console.print("[yellow]" + t("cli_acquisition.grab.dry_run_no_store") + "[/yellow]")
                    return
                _run_dry(
                    acquire,
                    build_search_service(acquire, config, app_context.event_bus),
                    console,
                    limit=limit,
                    followed_id=followed_id,
                    tracker_providers=config.tracker.providers,
                    accepted_audio=frozenset(config.acquire.accepted_audio),
                    cost_limits=cost_limits_of(config.acquire),
                    general=general_profile(config.acquire),
                )
            else:
                grab_core = acquire.grab
                if grab_core is None:
                    msg = t("cli_acquisition.grab.no_client")
                    console.print("[red]" + msg + "[/red]")
                    raise typer.Exit(1)

                # P0-B.3 — reconcile grabbed rows BEFORE searching: rows whose
                # work the library owns close ``done``; rows whose torrent
                # vanished from the client (and are unowned) requeue pending
                # and re-enter this very run's queue.
                from personalscraper.app.tunnels.closures import VanishedTunnels  # noqa: PLC0415 — only for a real grab

                # K4b P10 — with the tunnels on, a vanished torrent closes its tunnel first and its
                # hash is remembered as tried, so the requeued row seeks another release (O-5 A).
                with VanishedTunnels.for_environment(config, app_context.event_bus) as vanished:
                    reconcile = _reconcile_before_run(
                        acquire,
                        app_context.event_bus,
                        console,
                        scope=config.torrent.active_scope(),
                        vanished=vanished,
                    )
                if reconcile.blind:
                    # The sweep could not read the library (it said so): no grab on a blind library. The row
                    # carries the code, not the bare « 1 » of the exit.
                    run_rec.finalize(error=blind_error(reconcile))
                    raise typer.Exit(1)

                # reswitch #342 — AFTER reconcile (review ordering note): reconcile
                # closes library-owned rows to ``done`` first, so reswitch only
                # acts on rows that are genuinely still downloading. For each
                # dead-stalled grab (dead swarm / broken / stuck past the deadline)
                # the dead torrent is removed and the row requeued with the failed
                # hash remembered, so the next search+grab picks a DIFFERENT
                # release. A vanished torrent is left to reconcile.
                switched = _reswitch_before_run(
                    acquire, app_context.event_bus, console, config.app_db_path, scope=config.torrent.active_scope()
                )

                summary = grab_core.service.run(limit=limit, followed_id=followed_id, run_uid=run_rec.run_uid)
                replaced = _tell_replaced(acquire, switched, partial(push_replaced, config, settings))
                if summary.refused is not None:
                    # The scope refused the whole pass: no « complete » line over zeros, no success row.
                    run_rec.record_counts(grab_counts(summary, reconcile), reasons=replaced)
                    run_rec.finalize(error=refused_error(summary.refused))
                    console.print("[red]" + t("cli_acquisition.grab.pass_refused", reason=summary.refused) + "[/red]")
                    raise typer.Exit(1)
                counts = t(
                    "cli_acquisition.grab.complete_counts",
                    grabbed=summary.grabbed,
                    retried=summary.retried,
                    abandoned=summary.abandoned,
                    absorbed=summary.absorbed,
                    skipped=summary.skipped,
                )
                console.print("[green]" + t("cli_acquisition.grab.complete_label") + "[/green] " + counts)
                # §5 « résultat chiffré »: persist the run's numbers on its
                # pipeline_run row (self-owned for cron/CLI; the web runner's
                # row when spawned by POST /followed/{id}/search).
                run_rec.record_counts(grab_counts(summary, reconcile), reasons=replaced)
        finally:
            if redis_publisher is not None:
                redis_publisher.close()


def _refused_line(screened: Screened, cost_limits: AskLimits) -> str | None:
    """Word what the hard filters refused, cause by cause, for the preview.

    Each cause is printed by its code and its count; the size cause adds the ceiling, the
    freeleech cause the trackers that refused.

    Args:
        screened: The hard filters' answer over the releases the preview ranks.
        cost_limits: The cost limits of what is asked.

    Returns:
        ``language: 2, over_size: 1 (1.5 GB), not_freeleech: 1 (c411)``; ``None`` when no
        filter refused a release.
    """
    from personalscraper.acquire.refusals import RefusalCause  # noqa: PLC0415

    if not screened.refusals:
        return None
    details = {
        RefusalCause.OVER_SIZE: ""
        if cost_limits.max_size_gb is None
        else t("cli_acquisition.grab.ceiling", size=f"{cost_limits.max_size_gb:g}"),
        RefusalCause.NOT_FREELEECH: ", ".join(sorted(screened.not_freeleech_on)),
    }
    parts: list[str] = []
    for cause, count in screened.refusals.items():
        detail = details.get(cause, "")
        parts.append(f"{cause.value}: {count} ({detail})" if detail else f"{cause.value}: {count}")
    return ", ".join(parts)


def _run_dry(
    acquire: AcquireContext,
    service: AcquisitionService,
    console: Console,
    *,
    limit: int | None,
    followed_id: int | None = None,
    tracker_providers: Mapping[str, TrackerProviderConfig] | None = None,
    accepted_audio: frozenset[str] | None = None,
    cost_limits: CostLimits | None = None,
    general: QualityProfile | None = None,
) -> None:
    """Dry-run: search + filter + dedup + rank, print top candidates. No add.

    THE REQUESTS ARE THE ONES THE GRAB WOULD ASK FOR, read by its own queue: what a search found a release for. It
    used to search every request still waiting, which a grab never does.

    Under the same hard filters as the grab, cost limits included; it prints how many releases
    each filter refused, with the ceiling and the trackers of the cost refusals.

    Args:
        acquire: :class:`~personalscraper.acquire.context.AcquireContext`.
        service: The acquisition service, whose queue the grab walks.
        console: Rich Console for output.
        limit: Max items to inspect.
        followed_id: When set, restrict the dry-run to one followed series'
            items (mirrors the real run's OBJ3 per-series scoping).
        tracker_providers: The configured trackers (``config.tracker.providers``), whose
            ``economy`` blocks give each tracker's ratio standing, as the real grab reads it
            (F4). ``None`` or empty leaves every standing ``None``.
        accepted_audio: The overlay's ``acquire.accepted_audio``, as the real grab reads it
            (F4, row 857); ``None`` is French alone, the default.
        cost_limits: The overlay's size ceilings and freeleech-only trackers, as the real grab
            reads them (F4); ``None`` is no limit, the default.
        general: The general quality profile, which each follow's choices lie over, as the real grab reads it;
            ``None`` refuses nothing, the default.
    """
    from personalscraper.api._contracts import MediaType  # noqa: PLC0415

    store = acquire.store
    assert store is not None  # the caller checked
    preview = service.preview(limit=limit, followed_id=followed_id)
    for item in preview.absorbed:
        item_line = f"{item.media_ref} ({item.kind})"
        console.print("\n[bold]" + t("cli_acquisition.grab.dry_run_absorbed") + "[/bold] " + item_line)
    for item in preview.falling_back:
        item_line = f"{item.media_ref} ({item.kind})"
        console.print("\n[bold]" + t("cli_acquisition.grab.dry_run_fall_back") + "[/bold] " + item_line)
    if not preview.asked:
        unsearched = [one for one in store.wanted.list_pending() if followed_id in (None, one.followed_id)]
        msg = t("cli_acquisition.grab.dry_run_empty", waiting=len(unsearched))
        console.print("[yellow]" + msg + "[/yellow]")
        return

    from personalscraper.acquire._filters import screen, takeable_films  # noqa: PLC0415
    from personalscraper.acquire.cost_limits import NO_COST_LIMITS  # noqa: PLC0415
    from personalscraper.acquire.cost_order import order_by_cost  # noqa: PLC0415
    from personalscraper.acquire.desired import asked_resolution_of, held_copy_of  # noqa: PLC0415
    from personalscraper.acquire.held_copy import is_held_release, serving_trackers  # noqa: PLC0415
    from personalscraper.acquire.namesake_shows import ShowJudge  # noqa: PLC0415
    from personalscraper.acquire.orchestrator import (  # noqa: PLC0415
        DEFAULT_ACCEPTED_AUDIO,
        light_ones,
        may_be_another,
        rank_candidates,
        search_spellings,
        season_year_window,
        sure_first,
        taken_before,
    )
    from personalscraper.acquire.refusals import SearchRefusals  # noqa: PLC0415
    from personalscraper.acquire.standing import RatioStanding, seed_time_resolver, tracker_economies  # noqa: PLC0415
    from personalscraper.core._contracts import CircuitOpenError  # noqa: PLC0415

    if cost_limits is None:
        cost_limits = NO_COST_LIMITS

    economies = tracker_economies(tracker_providers or {})
    standing = RatioStanding(store.tracker_observations, economies)
    from personalscraper.acquire.desired import QualityProfile as Profile  # noqa: PLC0415 — only for a preview

    floorless = Profile()
    accepted = DEFAULT_ACCEPTED_AUDIO if accepted_audio is None else accepted_audio
    registry = acquire.tracker_registry
    for item in preview.asked:
        item_line = f"{item.media_ref} ({item.kind})"
        console.print("\n[bold]" + t("cli_acquisition.grab.item_label") + "[/bold] " + item_line)
        # A `season` row is TV too — it was classified as MOVIE here while the
        # orchestrator (orchestrator.py) says `in ("episode", "season")`. The
        # preview therefore hit the movie endpoint AND, once the year stopped
        # being appended to TV queries, kept appending it to season queries:
        # exactly the « … S01 2025 » → 0 result that stranded Pan Am 103.
        media_type = MediaType.TV if item.kind in ("episode", "season") else MediaType.MOVIE
        # Follow D3: same title + year resolution as the real grab (see
        # build_search_query) so the preview reflects the ACTUAL query the
        # trackers receive — for a movie that means « {title} {year} » (#28,
        # review F4: a preview that ranks a different film than the grab is a lie).
        title = None
        year: int | None = None
        original_title = None
        original_language = None
        row = store.follow.get(item.followed_id)
        if row is not None:
            title = row.title
            year = row.year
            original_title = row.original_title
            original_language = row.original_language
        # Mirror the real grab's other-series guard (row 798): a spin-off's release is not in the Top.
        catalogue = getattr(acquire, "other_series", None)
        other_series = (
            (lambda release_title, ref=row.media_ref, ask=catalogue: ask(ref, release_title))
            if row is not None and catalogue is not None
            else None
        )
        ask_titles = getattr(acquire, "known_titles", None)
        kind_followed = "movie" if item.kind == "movie" else "show"
        other_titles = (
            (lambda row=row, kind=kind_followed, ask=ask_titles: ask(row.media_ref, kind, row.title))
            if row is not None and ask_titles is not None
            else None
        )
        # Mirror the real grab: a show whose title carries its year is told from the others of the title.
        ask_shows = getattr(acquire, "namesake_shows", None)
        namesakes = (
            partial(ask_shows, row.media_ref, (row.title, row.original_title), item.season)
            if row is not None and ask_shows is not None and item.season is not None
            else None
        )
        judge = ShowJudge(item, (title, original_title), namesakes)
        # The releases whose longer title the catalogue could not judge.
        unread: set[str] = set()
        ask_film = getattr(acquire, "other_film_named", None)
        other_film = (
            (lambda release_title, ref=row.media_ref, ask=ask_film: ask(ref, release_title))
            if row is not None and row.media_ref.tmdb_id is not None and ask_film is not None
            else None
        )
        # #435 — mirror the real grab's original-title retry: a fruitless
        # display-title query replays once in the original language, so the
        # preview reflects the SAME candidates the grab would rank (review F4:
        # a preview that diverges from the run is a lie).
        # Prod audit 2026-12-12 — mirror the real grab's season-year guard: the
        # preview must not show a release of another season the run would drop.
        year_window: tuple[int, int] | None = None
        if item.season is not None and item.kind in ("episode", "season"):
            year_window = season_year_window(store.catalogue.followed(item.followed_id).episodes, item.season)
        # Resolve the SAME effective profile the real grab uses (series
        # quality_profile_json overlaid with item criteria) and pass the
        # media_ref for TMDB-identity parity — otherwise the preview's Top can
        # diverge from the real run for a series with a custom profile
        # (exclude_3d=False, min_resolution, required_audio).
        from personalscraper.acquire.service import resolve_effective_profile  # noqa: PLC0415

        profile = resolve_effective_profile(store, item, floorless if general is None else general)
        # The spellings the real grab sends, and to the same trackers: the next one only to those that hold
        # nothing to take yet.
        labels = {
            "first": t("cli_acquisition.grab.attempt_search"),
            "original_title": t("cli_acquisition.grab.attempt_retry"),
            "dated": t("cli_acquisition.grab.attempt_retry_dated"),
            "glued": t("cli_acquisition.grab.attempt_retry_glued"),
        }
        spellings = search_spellings(item, title, original_title, year, other_titles=other_titles)
        queries = [(labels[kind], query) for kind, query in spellings]
        # What this row's grab failed on before: the grab ranks without them, and searches on past them.
        tried = frozenset() if item.id is None else frozenset(store.wanted.list_tried_hashes(item.id))
        takeable = takeable_films(item.kind, registry.ranking.min_seeders, tried)
        limits = cost_limits.asked(item.kind)
        served: set[str] = set()
        answered: set[str] = set()
        results: list[TrackerResult] | None = None
        circuit_open = False
        for label, attempt_query in queries:
            waiting = answered - served
            if served and not waiting:
                break
            try:
                outcome = (
                    registry.search_candidates(attempt_query, media_type, year, only=waiting)
                    if served
                    else registry.search_candidates(attempt_query, media_type, year)
                )
            except CircuitOpenError:
                # A dead tracker's OPEN circuit must not crash the preview (the
                # real grab already catches this in the orchestrator).
                console.print("  [yellow]" + t("cli_acquisition.grab.circuit_open") + "[/yellow]")
                circuit_open = True
                break
            attempt = t(
                "cli_acquisition.grab.attempt_line",
                label=label,
                results=len(outcome.results),
                queried=outcome.trackers_queried,
                errored=outcome.trackers_errored,
            )
            console.print("  " + attempt)
            answered |= set(outcome.queried_names) - set(outcome.errored_names)
            if not outcome.results:
                continue

            # Episode-exactness: mirror the real grab so the preview's Top is
            # the actual episode, not a fuzzy same-show match.
            narrowed = outcome.results
            if item.kind == "episode" and item.season is not None and item.episode is not None:
                from personalscraper.acquire.orchestrator import filter_to_episode  # noqa: PLC0415

                narrowed = filter_to_episode(
                    narrowed,
                    item.season,
                    item.episode,
                    titles=[title, original_title],
                    year_window=year_window,
                    other_series=other_series,
                    other_titles=other_titles,
                )
            elif item.kind == "season" and item.season is not None:
                # Mirror the real grab's season narrowing (#489 identity guard
                # + F4 coverage): a wrong-show pack must not green-light in the
                # preview while the run would drop it — the same lie F4 is about.
                from personalscraper.acquire.domain import aired_of_season  # noqa: PLC0415
                from personalscraper.acquire.orchestrator import filter_to_season  # noqa: PLC0415

                aired = store.catalogue.followed(item.followed_id).episodes
                expected_count = len(aired_of_season(aired, item.season)) or None
                narrowed = filter_to_season(
                    narrowed,
                    item.season,
                    expected_count=expected_count,
                    titles=[title, original_title],
                    year_window=year_window,
                    other_series=other_series,
                    other_titles=other_titles,
                )
            elif item.kind == "movie" and title is not None:
                # #28 (review F4) — mirror the real grab's movie identity filter
                # so the preview's Top is the SAME film the grab would take, not
                # a higher-seeded « Wicker* » of a different year. Every known
                # title (#435): a release named in the original language must
                # survive here exactly as it does in the real grab.
                from personalscraper.acquire.orchestrator import filter_to_movie, without_shows  # noqa: PLC0415

                narrowed = filter_to_movie(
                    without_shows(narrowed, [title, original_title]),
                    [title, original_title],
                    year,
                    other_titles=other_titles,
                    other_film=other_film,
                    unread=unread,
                )
            narrowed = judge.without_another_s(narrowed)
            if narrowed:
                known = {(one.provider, one.tracker_id, one.title) for one in results or []}
                results = [
                    *(results or []),
                    *(one for one in narrowed if (one.provider, one.tracker_id, one.title) not in known),
                ]
                served |= serving_trackers(
                    screen(
                        judge.own(narrowed),
                        profile,
                        item.media_ref,
                        original_language=original_language,
                        accepted_audio=accepted,
                        cost_limits=limits,
                        takeable=takeable,
                    ).survivors,
                    held_copy_of(item.criteria_json),
                    registry.ranking,
                    asked=asked_resolution_of(item.criteria_json),
                    exclude_hashes=tried,
                )
        if circuit_open:
            continue
        if not results:
            console.print("  [yellow]" + t("cli_acquisition.grab.no_match") + "[/yellow]")
            continue

        # F4: run the SAME hard-filter → dedup → rank tail the real grab runs
        # (rank_candidates), with the SAME ranking source (config.ranking, held
        # by the registry). The old preview printed dedup[0] — the UNRANKED first
        # candidate — so the operator validated a decision the real run would
        # never make (a lower-seeder / wrong-variant release); the dry-run-first
        # rule needs the Top to be the actual ranked winner, rank[0].
        # The SAME standing the real grab's orchestrator reads (``RatioStanding`` over the
        # same tracker economies): without it a criterion on ``tracker_ratio_state`` would
        # score 0 here and the Top could differ.
        representatives, ranked = rank_candidates(
            results,
            profile,
            item.media_ref,
            registry.ranking,
            exclude_hashes=tried,
            media_kind=item.kind,
            tracker_ratio_state_of=standing.of,
            seed_time_of=seed_time_resolver(economies),
            original_language=original_language,
            accepted_audio=accepted,
            cost_limits=limits,
        )
        screened = screen(
            results,
            profile,
            item.media_ref,
            original_language=original_language,
            accepted_audio=accepted,
            cost_limits=limits,
            takeable=takeable,
        )
        refused = _refused_line(screened, limits)
        if refused is not None:
            console.print("  " + t("cli_acquisition.grab.refused_line", causes=refused))
        console.print("  " + t("cli_acquisition.grab.after_filter", candidates=len(representatives)))
        held = held_copy_of(item.criteria_json)
        others = [one for one in screened.survivors if held is None or not is_held_release(one, held)]
        starved = any(one.seeders < registry.ranking.min_seeders for one in others)
        taken = SearchRefusals(raw=len(results), causes=taken_before(item, others, tried))
        if not ranked and not starved and taken.causes:
            removed = taken.only_removed
            said = t("cli_acquisition.grab.only_removed") if removed else t("cli_acquisition.grab.already_tried")
            console.print("  [yellow]" + said + "[/yellow]")
            continue
        if not representatives:
            console.print("  [yellow]" + t("cli_acquisition.grab.all_filtered") + "[/yellow]")
            continue
        if not ranked:
            # Survivors exist but none meets min_seeders — the real grab returns
            # no_seeders (retryable), so there is no candidate to act on today.
            console.print("  [yellow]" + t("cli_acquisition.grab.no_seeders") + "[/yellow]")
            continue
        # Mirror the real grab: a release too light for the length of what it is to hold is left, and never taken alone.
        ask_length = getattr(acquire, "film_length" if item.kind == "movie" else "show_length", None)
        if row is not None and ask_length is not None:
            season = () if item.kind == "movie" else (item.season,)
            aired_count = None
            if item.kind == "season" and item.season is not None:
                from personalscraper.acquire.domain import aired_of_season  # noqa: PLC0415

                aired_count = (
                    len(aired_of_season(store.catalogue.followed(item.followed_id).episodes, item.season)) or None
                )
            light = light_ones(ranked, item.kind, partial(ask_length, row.media_ref, *season), aired_count)
            if light is None or len(light) == len(ranked):
                unknown = light is None
                said = t("cli_acquisition.grab.length_unread") if unknown else t("cli_acquisition.grab.undersized")
                console.print("  [yellow]" + said + "[/yellow]")
                continue
            ranked = [pair for pair in ranked if pair not in light]
        # Mirror the real grab: one that may be another film's, the catalogue silent, is never taken for sure.
        if unjudged := may_be_another(ranked, item, unread):
            ranked = [pair for pair in ranked if pair not in unjudged]
            if not ranked:
                console.print("  [yellow]" + t("cli_acquisition.grab.film_unread") + "[/yellow]")
                continue
        # Mirror the real grab: a film's release whose name states a year goes first, and where none does the engine
        # takes none for a title another film bears (``RefusalCause.YEAR``).
        ranked, sure = sure_first(ranked, item, (title, original_title))
        if item.kind != "movie":
            ranked, sure, of_the_title = judge.own_first(ranked)
            if of_the_title is not False:
                key = "cli_acquisition.grab.no_year" if of_the_title else "cli_acquisition.grab.namesake_unread"
                console.print("  [yellow]" + t(key) + "[/yellow]")
                continue
        # Mirror the real grab: cost orders last, once nothing more moves a release.
        ranked = order_by_cost(ranked, sure, standing_of=standing.of)
        ask_namesake = getattr(acquire, "other_film", None)
        if item.kind == "movie" and not sure and row is not None and ask_namesake is not None:
            namesake = ask_namesake(row.media_ref, (title, original_title), year)
            if namesake is not False:
                said = t("cli_acquisition.grab.no_year") if namesake else t("cli_acquisition.grab.namesake_unread")
                console.print("  [yellow]" + said + "[/yellow]")
                continue
        top, _score = ranked[0]
        top_line = t(
            "cli_acquisition.grab.top_line",
            provider=top.provider,
            title=top.title,
            seeders=top.seeders,
            resolution=str(top.resolution),
        )
        console.print("  [green]" + t("cli_acquisition.grab.top_label") + "[/green] " + top_line)
