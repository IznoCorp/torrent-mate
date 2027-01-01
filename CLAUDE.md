# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Purpose

A **media triage pipeline**: downloaded media land in the staging area, get renamed, cleaned of
junk, scraped for metadata (TMDB/TVDB, MediaElch as manual fallback), then moved to permanent
storage on one of the configured disks. Package `personalscraper`; CLI `torrentmate` (alias
`personalscraper`), same Typer app. All storage paths, the staging layout and the categories are
config-driven, never hardcoded (`personalscraper init-config` seeds `config/` from
`config.example/`). Layout: `docs/reference/config-overlay-layout.md`; module map:
`docs/reference/architecture.md`.

## Setup (per clone)

```bash
uv sync --locked --extra dev   # .venv from uv.lock; activate it, or prefix commands with `uv run`
./hooks/install.sh   # one-time per clone — sets core.hooksPath to hooks/ (never ~/.gitconfig)
```

## How we work

One page, BINDING: `docs/reference/method.md`. The orchestrator-and-auditor method, its dispatch
record and its review rounds are ENDED (the operator, 2026-12-25): do not resume them, whatever an
older note, memory or skill says. The work is driven by the main journeys working on the real
application; `BUGS.md` is the one list of what is known broken; few large pull requests by area; CI is
the gate; a formal review for every diff that can delete, move or rename a file or write seeding
obligations, whatever its title.
Where the product stands and what comes next: `IMPLEMENTATION.md`. The operator's principles and
rulings, verbatim: `docs/reference/operator-method.md` (§ 1 and § 3 are amended by him alone).

## Gates

- **Before a push**: `make lint`; `cd webui/design && npm run typecheck && npm test`; pytest of
  the touched modules.
- **Before a pull request**: `make check`.

The pytest runs in CI (`.github/workflows/ci.yml`), not on this machine. A
pull request runs only the Python tests in relation with its diff (`scripts/choose-tests.py`, the map
in `docs/reference/testing.md`); the whole suite runs on every push to `develop` whose tree no pull request run
tested whole, in eight shards, and
on a pull request into `prod` or carrying the label `full-suite`; a nightly run tests everything and keeps the
shards' seconds (`docs/reference/testing.md` « The nightly run »).

## Authority — the operator's word (BINDING)

- `docs/reference/product-intent.md` is the product constitution: an implementation that conflicts
  with it is wrong. A web PR cites the §§ it serves; a pure conversion (nothing observable changes)
  cites none.
- The maquette `webui/design/` is the v1 frontend and REPLACES the shipped app; it is not
  transposed into the app surface by surface. Its design reference is the tokens and the component
  catalogue: `design/src/styles/theme.css`, `design/src/styles/base.css`, and the `variants.ts` of
  `design/src/ui/` and of each surface.
- **One development, front and back together**, the client-server separation kept:
  - **tm-design is the development environment.** It serves `develop`: the interface, with the real
    v1 server behind it for every operation v1 serves (the whole contract today) and the mocks for
    any it does not yet. `staging` (preprod) and `prod` move by hand.
  - **What checks the interface**: vitest and the guards, `tests/app_e2e` in CI (the built app
    against a real v1 server, every main screen at 390 px), and a reading on tm-design.
  - **The contract (`contract/openapi.json`) is the reference between front and
    back**: an operation exists when the contract describes it, and the mock simulates it until the
    server serves it.
  - **v0 is gone from `develop`** (`frontend/src`, v0's `personalscraper/web/` routes and models, and
    their tests were deleted whole, K9 P16). Production still runs it (`prod` is v0 until the
    switchover, `IMPLEMENTATION.md` § 1): a production fix is a hotfix cut from `prod` (git flow below),
    never a change on `develop`.
- **Every screen is redrawn.** No surface is out of scope — a production screen with no maquette page
  is a page still to draw; `/control` and `/pipeline` are owed. What the maquette already holds is
  VALIDATED; do not relitigate it. An interface change shows on tm-design before it goes to
  production.
- **One behaviour, one part, on every page**: `docs/reference/interface-behaviours.md` (BINDING, the operator,
  2027-01-01). Read it before drawing: a page reuses the existing lists, filters, sorts, cards, posters and panels; a
  duplicate is refused by `features/one-behaviour.test.ts`. Every interface brief names it.
- What the v1 frontend must become technically, and the lot order:
  `docs/reference/frontend-architecture.md` (BINDING). Developer reference of the prototype:
  `webui/README.md`.

## The machine

- `rg` ALWAYS with `--type py` or a `-g '*.ext'` glob: `tests/e2e/perf/.fixture/` is 14 GB of binary
  media and an unfiltered `rg` crashes the machine.
- qBittorrent: NEVER enable « Bypass authentication for clients on localhost » (nor any whitelist
  variant) — behind the reverse proxy it exposes the WebUI to the Internet (`docs/reference/qbittorrent-api.md`).
- NEVER start a server on 8710/8711 (Caddy routes `tm.`/`tm-staging.` there), nor on 8712 (design
  host). Test the frontend on the preprod (`tm-staging`) or `tm-design`.
- A heavy local run goes through `scripts/heavy.sh`, admitted by the machine's budget (`--budget`
  prints it); a run waits and lasts an hour at most, and a check identical to one ahead takes its green
  result; every run starts at a low priority; vitest holds two workers; `make test` defaults to half the processors. Kill what you start,
  delete what you build. The machine reboots every Monday at 05:00.
- NEVER deliberate real load on this machine (the operator, 2026-10-05: « ça doit plus jamais se
  reproduire ! »): no parallel runs to « reproduce under load », no CPU burners. A slowness is
  reproduced with Playwright's emulated CPU throttling (CDP `Emulation.setCPUThrottlingRate`) in one
  run, or in CI. `.claude/hooks/block_load_generators.py` refuses the generators; `heavy.sh`'s watcher
  kills a run beyond its class (`~/Library/Logs/heavy.log`); the PM2 machine guard kills an agent's
  trees after three minutes of saturation (`GUARD KILLED` in `~/Library/Logs/machine-guard.log`;
  `GUARD SEEN` for the trees it only names).
- `personalscraper run` and any long pipeline command: foreground only, `timeout=600000` (hook-enforced);
  create TODO tasks before launching; show output step by step; kill on 2 identical consecutive
  errors, then check for orphans, lock files and temp dirs. Or run the steps one by one
  (`personalscraper ingest`, `sort`, …). `-v` only to debug one step.
- Never an API key in documentation. Storage paths may contain spaces — quote them. The filesystem
  is case-insensitive: `git mv FILE.md tmp.md && git mv tmp.md file.md`.

## Commits and pull requests

- Conventional Commits `<type>[(<scope>)]: <description>` (`feat|fix|chore|refactor|style|docs|test|perf|build|ci`);
  no version prefix; no AI attribution (`hooks/commit-msg` refuses both; it cannot reach a message
  composed on GitHub). Branches `feat/<codename>` / `fix/<codename>` cut from `develop`, scope =
  codename, squash merge.
- Git flow `feature → develop → main → staging → prod` (`docs/features/git-flow/DESIGN.md`): a PR
  targets `develop` (`--base develop`, the default branch), or `prod` for a hotfix — never `main` nor
  `staging`. `main` and `staging` move only through `scripts/promote.sh`, by fast-forward; `prod` too,
  save a hotfix's PR: `main` then `staging` at each green `develop` (any session, without the operator's word), `prod`
  on his word only; any session may run it (`docs/reference/method.md` « The flow's scripts »). A
  hotfix is cut from `prod`, PR into `prod`, then `scripts/promote.sh tag` and
  `scripts/promote.sh backport <c>`, which merges it back into `develop`.
- A PR leaves `__version__` alone: the version rises once per release (`scripts/promote.sh release`
  opens that one PR); a hotfix into `prod` adds a fourth component to prod's.
- Work gathers on a wave branch, drafts run no CI, the wave's one PR into `develop` carries `full-suite`, and `develop` does not run that same tree twice.
- A push to a DRAFT PR runs no CI: `run-ci-on-draft` asks for one run (remove it and put it back to ask again), and leaving draft keeps a green of the same head.
  The label `full-suite` makes a PR run the whole Python suite instead of its related tests.
  Once its diff is verified, arm `gh pr merge <n> --auto --squash --match-head-commit <sha>` (re-arm if
  the head moves). A PR need not be up to date with `develop` to merge; CI runs on `develop` after
  every merge, and a red there is reported and fixed at once. A conflicting PR merges `develop` in.
- An armed PR is not followed to its merge: no polling loop on `gh pr view`/`gh pr checks`, no
  foreground `--watch`. One background `gh pr checks <n> --watch --fail-fast` per armed PR, which
  wakes its session only on a red. An agent's delivery ends at « PR open, READY, armed ».
- Claim a KanbanMate ticket that ALREADY EXISTS (`/kanban-work <ticket>`) before coding it; never
  create one for work this session is about to do.
- A worktree is removed once its PR is merged (local branch deleted, then `ExitWorktree` remove).

## Code

- Google-style docstrings on every module, class, function and method (`Args:`, `Returns:`,
  `Raises:`); comments explain the why; English.
- A bug fix carries a regression test shown to FAIL against the code before the fix.
- Tests: unit / integration / manual E2E — `docs/reference/testing.md`.

## Language

The operator writes French or English — answer in French when he writes French. Everything
durable is English (code, comments, docstrings, maquette sources, `docs/`, `BUGS.md`,
`IMPLEMENTATION.md`, this file), except his two documents, `docs/reference/product-intent.md` and
`docs/reference/operator-method.md`. Never mix languages in a
document; French inside an English one only quotes UI copy, media titles or the operator verbatim.

- The code has no French and no interface text. Names are English everywhere (identifiers, CSS
  classes, file names, `data-*` attribute names, route paths, named-state ids, tool messages).
- Every UI string lives in `webui/design/src/i18n/fr.json` (the `server` namespace for
  `serve.py`'s pages). Extract strings, never retype them.
- A literal that must stay French (rendered output a test asserts, i18n placeholders, form field
  names, settings config keys) carries `# french-ok: <reason>` / `// french-ok: <reason>`; a pragma
  with no reason is a violation.
- Enforced in CI by `scripts/check-no-french.py` (its arms are listed in its docstring).

## Domain rules

- **Move rules (dispatch)** — Movies (`movies`, `movies_animation`, `movies_documentary`, `standup`,
  `theater`): an existing folder on a disk is REPLACED by the staging version. TV shows (`tv_shows`,
  `tv_shows_animation`, `tv_shows_documentary`, `anime`, `tv_programs`): new episodes are MERGED into
  the existing folder, replacing any that exist. New media go to the disk with the most free space.
- **Web environments** — three environments, each with its own config overlay, `.env`, data dir
  (`library-<env>.db`, `acquire-<env>.db`, `app-<env>.db`), disks, staging and download roots, qBittorrent
  category and tags, Redis stream, Plex sections and PM2 supervisor: prod `~/deploy/torrentmate-app` (tracks
  `prod`, 8710, `~/.torrentmate/config-prod`, `PERSONALSCRAPER_ENV=prod`), preprod `~/staging/torrentmate` (tracks
  `staging`, 8711, `config-staging`, `PERSONALSCRAPER_ENV=staging`), dev tm-design (`config-dev`,
  `PERSONALSCRAPER_ENV=dev`).
  Every action runs in each of them: delete, add, pipelines, purge (operator, 2026-12-12). A sandbox (preprod,
  dev) stays inside its own marked roots (`conf/isolation.py`, `conf/sandbox_guard.py`); it shares prod's
  qBittorrent instance (its own category), Plex server (its own sections, never the server-wide bundle clean)
  and tracker accounts. Topology, deploy and the way back: `docs/reference/operations.md`.
- **Web invariants (tests enforce)** — every mutating endpoint is typed (Pydantic `response_model`; a route
  change ⇒ `make openapi` and commit the generated `contract/openapi.generated.json`); the
  auth perimeter is the single `v1_perimeter` dependency (`http_v1/perimeter.py`, which reads the route's
  `operation_id` against `OPERATION_RIGHTS`; never a per-route guard);
  a run and a v1 rescrape start only under the supervisor's lease; a writer (a pipeline-lane request, or a hand
  command holding the lease) excludes every other, by its admission, and a maintenance request stays running
  while its command lives; a typed write asks the queue while a supervisor runs, and a deletion takes its library
  folders' locks and refuses while a writer runs; no code names `pipeline.lock` but v0's readers in
  `app/reprise/` and `scripts/release_preflight.py`; `pipeline_run` timestamps are epoch `time.time()`;
  `GET /api/v1/health` (public) serves the boot-cached BUILD_COMMIT, `GET /api/v1/version` (signed in)
  the package version and the same commit.

## Reference index (lazy-load)

`docs/reference/` describes the version `develop` holds. History is git: a path cited `path@sha` is
read with `git show sha:path`; the v0 documents of the folder `docs/production/` (deleted) are read at
`a50cf558d` (`git show a50cf558d:docs/production/<file>`).

| Topic | Read |
| --- | --- |
| The method | `docs/reference/method.md` |
| CLI, job→command table, make targets | `docs/reference/commands.md` |
| Disks, filesystems, rsync, move rules detail | `docs/reference/storage.md` |
| Module map, api/ contracts | `docs/reference/architecture.md` |
| Media folder naming, episode patterns | `docs/reference/naming.md` |
| Tests, markers, golden files, feature map | `docs/reference/testing.md` |
| TMDB/TVDB, NFO, artwork | `docs/reference/scraping.md` |
| Library gotchas (rapidfuzz, tenacity, structlog…) | `docs/reference/libraries.md` |
| Circuit breaker, dispatch/verify internals | `docs/reference/pipeline-internals.md` |
| Event bus | `docs/reference/event-bus.md` |
| Logging | `docs/reference/logging.md` |
| Trailers | `docs/reference/trailers.md` |
| Indexer, JSON column shapes | `docs/reference/indexer.md`, `docs/reference/indexer-json-shapes.md` |
| Cross-provider IDs, ratings | `docs/reference/external-ids-flow.md` |
| Providers and clients | `docs/reference/<provider>-api.md` (tmdb, tvdb, omdb, trakt, qbittorrent, c411, plex, healthchecks, ffprobe) |
| Insights | `docs/reference/insights.md` |
| Maintenance ops | `docs/reference/maintenance.md` |
| Config overlay, every config key and environment variable | `docs/reference/config-overlay-layout.md`, `docs/reference/CONFIGURATION.md` |
| Environments, deploy, the way back, monitoring | `docs/reference/operations.md` |
| Installation, user manual | `docs/reference/INSTALLATION.md`, `docs/reference/MANUAL.md` |
| The operator's rulings lot by lot, his words | `docs/reference/rulings/` |
| Constitution and its surface map | `docs/reference/product-intent.md`, `docs/reference/product-intent-map.md` |
| Maquette (prototype reference) | `webui/README.md` |
| Frontend target and lots | `docs/reference/frontend-architecture.md` |
| Interface behaviours, the charter of every page | `docs/reference/interface-behaviours.md` |
| Frame model | `docs/reference/frame-model.md` |
| Backend demands (computed register, stream, architecture) | `docs/reference/frontend-backend-demands-v1.md`, `docs/reference/frontend-backend-demands-stream.md`, `docs/reference/backend-demands-architecture.md` |
