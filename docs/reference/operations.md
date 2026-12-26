# Operations

How TorrentMate runs on its machine: the three environments, the processes PM2 keeps in each, how code reaches them (git
flow, promotion, deploy), what to check after a deploy, how to go back, and the guards around the machine. The commands the
processes run are in [`commands.md`](commands.md); the configuration they read is in
[`config-overlay-layout.md`](config-overlay-layout.md) and [`CONFIGURATION.md`](CONFIGURATION.md); the architecture of the
processes (the supervisor, the lease, the stores) is in [`architecture.md`](architecture.md).

The repository is public, so this page names no host, account or machine path: `~/` is the home folder of whoever runs PM2,
and a public address is "the environment's public host".

## The three environments

Each environment is a full, separate instance: its own clone, virtual environment, configuration directory, secrets file,
data directory (so its own `library`, `acquire` and `app` stores), disks, staging and download roots, torrent category,
event stream and PM2 apps. They share three things only: the machine, the torrent client (each in its own category or
scope) and the Plex server (each with its own sections).

| | prod | preprod (`staging`) | dev |
| --- | --- | --- | --- |
| `PERSONALSCRAPER_ENV` | `prod` | `staging` | `dev` |
| Branch it tracks | `prod` | `staging` | `develop` |
| Clone | `~/deploy/torrentmate-app` | `~/staging/torrentmate` | a working checkout |
| Virtual environment | `~/deploy/torrentmate-app-venv` | `~/staging/torrentmate-venv` | the checkout's `.venv` (`uv sync --locked --extra dev`) |
| Configuration directory | `~/.torrentmate/config-prod` | `~/.torrentmate/config-staging` | `~/.torrentmate/config-dev` |
| Secrets file | `~/.torrentmate/.env-prod` | `~/.torrentmate/.env-staging` | its own |
| Web | `torrentmate-app`, port 8710 | `torrentmate-web-staging`, port 8711 | `web`, default port 8713 |
| Supervisor | `torrentmate-supervisor` | `personalscraper-preprod-watch` | none by default; `personalscraper supervise` by hand when a session needs one |
| Moves | by hand, on the operator's word | at each green `develop`, after `main`, without his word | `develop` moves on every merge |

Rules that make the separation real:

- **Every process names its environment** with `PERSONALSCRAPER_ENV`. An unset or unknown value is refused, never read as
  prod. The environment names the store files: prod keeps `library.db`, `acquire.db` and `app.db`; the others take a suffix
  (`library-staging.db`, `library-dev.db`, and so on) ([`config-overlay-layout.md`](config-overlay-layout.md)).
- **The data directory is marked.** `paths.data_dir` of a deployed environment holds a file `.tm-environment` naming it,
  written by hand, never by the code. At load, a process whose environment differs from the marker refuses to start, so a
  mistyped variable can never point one environment at another's data (`conf/isolation.py`). Every environment but prod
  needs its own marked data directory, its own `web.stream_key` and, for the torrent client, a `scope` of its own.
- **A sandbox stays inside its roots.** Every environment but prod is a sandbox: a write or a purge must land under a disk
  or staging root that holds the sandbox's own marker file (`.tm-preprod-root` for the preprod, `.tm-dev-root` for dev) and
  sits on a mounted volume (`conf/sandbox_guard.py`). A disk that dropped off the bus leaves an empty folder on the system
  disk; without its marker the guard refuses to write there.
- **Production shares a torrent client with the sandboxes through scopes.** A sandbox's client entry carries a `scope`
  (its category, download root and instance tags); production's carries a `production_scope` that excludes the sandboxes'
  categories. v1's processes refuse to start in prod on a client without it. See `config.example/torrent.json5`.
- **Never start a server by hand on a port that is another process's.** 8710 and 8711 are the proxy's targets for prod and
  the preprod; the development host and the harness have their own ports (`webui/README.md`).

## The processes

`ecosystem.config.js` lists v1's PM2 apps. Apps are started by name, never the file whole:
`pm2 start ecosystem.config.js --only <app>` then `pm2 save`.

| App | What it runs | Notes |
| --- | --- | --- |
| `torrentmate-app` (prod), `torrentmate-web-staging` (preprod) | `personalscraper web --port <8710 or 8711> --interface <the published build>` | v1's API under `/api/v1` and the application behind its session. Binds the loopback address. `kill_timeout` 30 s. |
| `torrentmate-supervisor` (prod), `personalscraper-preprod-watch` (preprod) | `personalscraper supervise` | The one process that starts runs, tunnels, acquisitions and scheduled jobs, and the watcher's poll. `treekill: false`, `restart_delay` 5 s, `max_restarts` 10, `stop_exit_codes: [78]`. |
| `torrentmate-autodeploy` | `scripts/autodeploy-poll.sh`, from the prod clone | Polls origin every 60 s and redeploys a clone whose branch advanced. It never restarts itself: no deploy touches it, so a change to `scripts/autodeploy-poll.sh` needs a hand `pm2 restart torrentmate-autodeploy`. |

Details that matter when operating them:

- **`treekill: false`.** A stop, a restart or a deploy signals the supervisor alone. Its workers (a run in flight, a tunnel)
  are its children and must outlive it, so that the next supervisor adopts them through the lease. PM2's default tree kill
  would end the run in flight.
- **Exit 78 stops the app.** `supervise` exits 78 when its library store was refused for a reason a restart cannot heal: a
  failed migration script, a store **newer** than the code, a corrupt store, a bad path, or a torrent client without its
  scope. PM2 leaves the app stopped instead of restarting it to the same refusal; the log carries the event, every Admin
  account gets an in-app notice and every holder of `system.view` is pushed. Exit 1 (the indexer's lock held past its wait)
  is restarted normally.
- **Each environment's web names its supervisor.** `PERSONALSCRAPER_PM2_NAME` and `PERSONALSCRAPER_PM2_SUPERVISOR` give the
  two apps that `POST /api/v1/config/restart-web` restarts; an environment's interface never restarts another's.
- **No scheduler app.** There is no PM2 cron and no `schedule` or `watch` app in v1: the supervisor fires the scheduled
  jobs while the environment's `schedules.enabled` is true, and starts everything else ([Scheduling](#scheduling)). The only
  PM2 `cron_restart` guard left is `personalscraper/cron_align.py`, which makes a process PM2 started for a cron wait out
  the minute before it opens a run row, since PM2 6's cron timer fires early and a second time.
- **Language.** `PERSONALSCRAPER_LANG` sets the interface language of the command line and the server's texts.

### Secrets

An environment's whole secret set is one file, named by `PERSONALSCRAPER_ENV_FILE`. It is loaded **alone**: the clone it
runs from may carry another environment's `.env`, and layering that one would hand the preprod prod's secrets. The names
are in `.env.example`; [`CONFIGURATION.md`](CONFIGURATION.md) describes each. The interface's secrets page writes this file
and never reads a value back (`app/configuration/secrets.py`).

Two sets of secrets are v1's own: `PLEX_TOKEN_KEYS`, the Fernet keys that seal the Plex tokens a sign-in keeps (a rotation
puts the new key first, runs `personalscraper accounts token-key rotate`, then drops the old key) and
`FCM_SERVICE_ACCOUNT_FILE`, the service account of the push channel (mode 600, outside every checkout).

### Signing in

Sign-in is through Plex: the Plex server's owner is the first Admin, created on first sign-in (`accounts create-owner`
seeds one by hand where Plex cannot be reached). `web.plex_forward_url`, the interface's public address, is required in
`prod` and `staging`: plex.tv sends the Plex sign-in window back there, and `web` exits 1 without it. A password is a
fallback (`accounts set-password`). `accounts open-session --owner` opens an owner session without a password and works in
`dev` only.

### The reverse proxy

A reverse proxy on the machine terminates TLS and routes each environment's public host to its loopback port (prod to 8710,
the preprod to 8711). The application does not bind a public address; `web.cookie_secure` stays true behind TLS and is
false only in a local development checkout. Nothing in the repository configures the proxy: its blocks are the operator's.

## Scheduling

The scheduled jobs are the supervisor's. The scheduler fires a job at its cron (five fields, in the machine's local time)
while `schedules.enabled` is true in the environment's `schedules.json5`; it is **false by default**, and a job the
scheduler meets for the first time is only remembered, so switching it on fires nothing at once. A heavy job never overlaps
another heavy one. A cadence is changed per job under `schedules.jobs`, either key alone: `{ enabled, cron }`.

| Job | prod | other environments | Heavy |
| --- | --- | --- | --- |
| `index-full` | `0 1 * * 1` | `0 1 * * 3` | yes |
| `index-enrich` | `30 4 * * 0` | `0 5 * * 0` | yes |
| `backfill-ids` | `0 5 * * 0` | `30 5 * * 0` | yes |
| `suggestions-refresh` | `30 5 * * *` | `0 6 * * *` | |
| `library-catalogue-refresh` | `0 6 * * *` | `30 6 * * *` | |
| `follow-detect` | `0 3 * * *` | `30 3 * * *` | |
| `search` | `10 3,15 * * *` | `40 3,15 * * *` | |
| `grab` | `20 3,15 * * *` | `50 3,15 * * *` | |
| `health-check` | `15 * * * *` | `20 * * * *` | |
| `seed-sweep` | `45 * * * *` | `50 * * * *` | |
| `seed-purge` | not run | `0 2 * * *` | |
| `cross-seed-sweep` | `25 * * * *` | `55 * * * *` | |

The table is `app/schedulers/jobs.py`'s; the file wins if they differ. The seed purge deletes torrents and their files, so
it exists only in the sandboxes and the command is refused in prod. `pipeline.tunnels.enabled` (in `pipeline.json5`) turns
on the tunnels, the per-release path from completion to Plex match, beside the batch run.

The `health-check` job closes the journal rows of runs whose process is gone (`pipeline_run` rows left `running` by a
SIGKILL become `killed`, `personalscraper/run_reaper.py`) and pushes when it finds an anomaly.

## Getting code to an environment

```
feature ──PR──▶ develop ──promote main──▶ main ──promote staging──▶ staging ──promote prod──▶ prod (+ tag)
```

The flow is `docs/features/git-flow/DESIGN.md`; the day-to-day rules are in [`method.md`](method.md). What matters here:

- **`main`, `staging` and `prod` move only through `scripts/promote.sh`**, by fast-forward of an existing commit, never
  forced. `main` then `staging` move at each green `develop`, without the operator's word; `prod` on his word only. `promote.sh prod` also
  tags `v<__version__>` and refuses a version that is already tagged (`promote.sh release` opens the one PR that raises it).
  `--dry-run` runs every check and pushes nothing.
- **A hotfix** is cut from `prod`, merged by PR into `prod`, then `promote.sh tag` and `promote.sh backport <name>` merge it
  back into `develop`. Until the backport merges, `promote.sh prod` refuses (not a fast-forward), by design.
- **Only `staging` and `prod` are deployed.** The poller `torrentmate-autodeploy` watches origin and, when `prod` advances,
  runs `scripts/deploy.sh` in the prod clone; when `staging` advances, `scripts/deploy-staging.sh` in the staging clone.
  Both clones follow by a strict fast-forward; a branch rewritten on origin is logged and skipped, never followed. Git
  remotes must be SSH (a credentials window would open on every pass) and every network call is bounded by `timeout`.
  `develop` and `main` deploy nothing here.

### What a deploy does

`scripts/deploy.sh` (prod) and `scripts/deploy-staging.sh` (preprod) share the same shape, run **inside their own clone** with
its venv (`TM_VENV`, `TM_STAGING_VENV` override the path):

1. **Guards.** The tree is clean; the branch is the right one and equals its origin; the venv exists; `uv` is reachable and
   `uv.lock` matches `pyproject.toml` (checked before anything is wiped). Prod also requires its configuration directory.
   Any failure prints `DEPLOYMENT REFUSED: <why>` and nothing is touched.
2. **Build** (`scripts/build-app.sh <venv> <stamp>`). The application is built (`npm ci`, `npm run build:app`, a bundle
   check; no mocks, no harness), the backend is installed from the lock (`uv sync --locked`, exactly `uv.lock`), and the
   build is published whole into `personalscraper/build_stamp/interface`, then stamped: `personalscraper/build_stamp/BUILD_COMMIT`
   holds the commit (the preprod's stamp reads `<branch> @ <commit>`). The folder is untracked.
3. **Restart the web** at once (`pm2 startOrRestart ... --only <web app> --update-env`): it reads the published files at every
   request.
4. **Check the health route.** `GET /api/v1/health` is public and answers the commit the process read **at boot**; the deploy
   retries it (`TM_HEALTH_TRIES`, 15 times 2 s apart) until it answers the commit just deployed, which catches a process that
   did not restart. Past the tries, a web that served no commit is said « did not answer within N s » (down, or still
   booting: a boot that applies a store migration listens later) and another commit served is named. `GET /api/v1/version`
   answers the package version and the same commit.
5. **Restart the supervisor between two works** (`scripts/supervisor_watch.py`): `idle` waits for the work in progress
   (`TM_SUPERVISOR_IDLE_WAIT`, 1800 s), `standing` checks that PM2 keeps the app running from this clone, `back` waits until a
   new process holds the lease (`TM_SUPERVISOR_BACK_WAIT`, 120 s). If work is still running at the limit the restart goes on
   anyway: the work continues (`treekill: false`) and the new supervisor adopts it.
6. **A deploy never starts a supervisor that is not running.** A supervisor stopped on purpose (a way back, a refused store)
   stays stopped, with a line saying how to start it. The preprod's script, through `scripts/start-preprod.sh`, starts the
   supervisor only when `scripts/preprod_preconditions.py` finds the preprod set up: overlay and secrets file present, the
   overlay loads in `staging`, and every root is marked and mounted. Anything missing is printed and the jobs stay off.
   **The preprod's supervisor held on purpose.** With no marker, a preprod deployment starts (or restarts) the supervisor even
   if a hand stopped it: standing order, a hand that stops the preprod's supervisor on purpose writes the marker
   `<the preprod's data dir>/.supervisor-held` (the data dir its overlay names: `supervisor_watch.py data-dir`; a link counts as the
   marker even when its target is gone, its age is then said `unknown`), else the next
   deployment starts it. While the marker exists `scripts/start-preprod.sh` neither starts nor restarts the supervisor (no
   `idle`, no `startOrRestart`, no `back`), restarts and health-checks the web as always, and says on stderr, at every
   deployment, that the supervisor is held, the marker's path and its **age** (from its mtime: a forgotten hold is seen), and the
   two hand commands that end the hold: `rm <marker>` and, from the clone,
   `pm2 startOrRestart ecosystem.config.js --only personalscraper-preprod-watch --update-env`. It then ends with status 3,
   which `scripts/deploy-staging.sh` reads as « held », not a failure: its last word (step 7) excuses the supervisor, and only
   it, for that run, and says so; the web is still checked. If the data dir cannot be read the supervisor is not touched and
   the step fails. The marker is the way to do a **first boot on a new store migration with the web alone** (the runner's
   restore of a failed migration overwrites the store file, which a live supervisor writes): stop the supervisor at rest, write
   the marker, stop the web, deploy, read the figures, then end the hold by hand.

7. **The last check: every app is online from this clone.** `scripts/supervisor_watch.py online <environment> <clone>` reads
   the clone's `ecosystem.config.js` for the apps that name the environment (`PERSONALSCRAPER_ENV`), the supervisor first and
   then the web, and asks PM2 (`pm2 jlist`) that each is `online` with this clone as its `pm_cwd`. One that is not (stopped,
   errored, not held, running from another folder) ends the deploy **red**, naming it (the preprod's supervisor held by its marker, step 6, is excused for that run). So a supervisor left stopped, or the
   preprod's jobs left off by an unmet precondition, is a failed deploy, not a warning. The switchover's first deploy, before
   step D12 has started the supervisor, is the only exception: `scripts/deploy.sh --first-run` (and
   `scripts/deploy-staging.sh --first-run`) skips the check and prints that it did. The poller never passes the flag.

A deploy that fails a check says `Deployed (prod): <sha> — but ...` and exits non-zero; read `pm2 logs <app>` first.

## After a deploy

1. `GET /api/v1/health` of the environment answers the commit just promoted (`pm2 list` shows both apps `online` and the
   restart counter not climbing).
2. The supervisor holds its lease: the interface's system page lists the components, and the deploy itself fails unless
   the new supervisor holds the lease. A supervisor that stopped on exit 78 is the one to read first.
3. **Schema changes.** The three stores migrate at boot to their baseline (`library.db` 019, `acquire.db` 037 and 038,
   `app.db` 028) and a store newer than the code is refused, never half-written; after a release that migrates, run
   `personalscraper library-doctor` and expect exit 0. A migration that must also move data names its command in the
   release notes.
4. **Configuration changes.** A key the release added is added to a deployed directory without touching its values:
   `personalscraper init-config --sync` (preview with `--dry-run`). A restart of the web and the supervisor picks it up
   (`POST /api/v1/config/restart-web` from the interface, or `pm2 restart <app> --update-env`).
5. **Command changes.** A renamed or removed command is searched in `ecosystem.config.js`, `scripts/` and the jobs
   catalogue before the release goes out.
6. **Monitoring.** Run `personalscraper health-check` once by hand: exit 0. The Healthchecks heartbeat
   (`HEALTHCHECK_URL`, `notify.healthchecks.enabled`) and the push channel are the alert routes; a missing alert is a defect
   to fix, not to live with.

## The switchover's index step

`library-relink`'s third pass rebinds the files of year-numbered seasons (« Saison 1934/S1934E06 », Looney Tunes, Tom et Jerry,
the Disney animated shorts) held on the show's item-level release to their episodes. `--dry-run` lists, per show, the files it
would rebind and the episodes it would create (`<title>: files=<n>, episodes_created=<n>`) and writes nothing. It is idempotent:
a second `--apply` reports `rebound=0`.

It is needed once, on production, after v1 runs there: the previous version's index linked those shows at the show level, and a
scan keeps a file's link. The order of the day is the switchover's day table, step D7.

## The data take-over

`personalscraper reprise` carries what the previous version holds of the operator's intent and debts: the follows with
their profiles (all requested by the server's owner), the open and abandoned requests with the releases tried, the seed
obligations, the ratio states (nothing written: each configured tracker is polled again), the cross-seed history, the
destructive journal; and with them the ingest tracker, the media not filed yet and the date each title entered the library.

**Before it.** The previous version is stopped and its apps are deleted from PM2, not only stopped (a cron restarts a stopped
one); v1's web has run once (its `app.db` exists); the owner has signed in with Plex; the index is scanned
(`library-index --mode full --no-budget`) and linked (`library-relink`); v1's supervisor is stopped. The command refuses to
start, and says why, when one of these is missing.

**The commands**, in v1's environment, `V0` being the previous version's data folder:

1. `personalscraper reprise --from "$V0"` — the dry run: the same code on private copies. Read its report.
2. `personalscraper reprise --from "$V0" --apply` — it first copies v1's stores into `reprise-before-<date>/` in v1's data
   folder, and prints that folder; keep the first one.
3. `personalscraper reprise --from "$V0" --apply` again — it carries nothing.
4. `personalscraper reprise --from "$V0" --verify` — the last act: v0's rows and v1's compared one by one, without reading the
   plan or its report. It writes nothing, names rules and counts, and exits 1 when a rule is broken. Do not start the
   supervisor on a broken rule. It is for this moment only: once v1 works, its own changes differ from v0.

**Times**, read on a rehearsal with copies of production's stores (2026-12-26): about 9 seconds for each of the first three,
2 seconds for the check, 1 second for the undo. The full scan before it took 5 to 7 minutes on production's disks (v1's scans
of 2026-12-21 and 2026-12-23, and the previous version's weekly ones).

**When it goes wrong.** Each line is committed on its own: a run cut at any point is run again and ends in the same stores
(rehearsed by killing it at seven moments). To take everything back before v1's supervisor starts:
`personalscraper reprise --from "$V0" --undo <reprise-before folder>` puts the three stores and the ingest tracker back as that
run found them. Take the folder of the FIRST run: a later one holds what the runs before it carried. Never delete v1's
`acquire.db` instead: the catalogue of aired episodes in it takes days to fill again.

**What is not carried**, by the operator's ruling (Q3): past runs, settled decisions and filed journeys. An obligation takes
from its filed journey the folder it holds, so that v1 refuses to delete or replace it while its seeding is owed. A torrent
the previous version filed with no obligation row loses the link to its folder; the seed sweep writes an obligation for one
the client still holds.

Left behind too, and counted in the report: a closed request for a medium the library owns, and a closed request that no
follow asks for. Where a closed row stood at the same episode as a carried one, the carried one keeps the releases it tried.

**A store of an earlier schema.** `--apply` brings v1's `acquire.db` to the schema of the code that runs it, a store an
earlier run already carried included, and changes none of its carried rows. `--verify` writes nothing, so it does not: after
an update of v1's code it says the rule on the stores is broken, and no other, until `--apply` is run again.

## The way back

Production's branch only moves forward: `prod` takes fast-forwards, so a bad release is mended by a hotfix PR into `prod`,
never by moving the branch back. The way back described here is another thing: going back from v1 to the previous version of
the application, while it is kept.

- Until the way back is given up, the previous version's clone, virtual environment, two configuration files and data folder
  stay where they were. Production's v1 lives beside it, in its own folders, so going back is stopping two apps and starting
  the previous version's: no store is migrated in place, and the previous version refuses a store newer than itself.
- The gesture: stop v1's two apps and its autodeploy poller; add to the previous version's ingest tracker the hashes v1
  ingested since the switchover (`personalscraper reprise --back --since <date>`, which writes that file after making a
  copy and nothing else); start the previous version's web, watcher and crons. Without that step the previous version
  would ingest again what v1 filed. The previous version's own poller is **never** started again: it would deploy `prod`,
  now v1, over its clone.
- **What is lost, and what is never lost.** Everything v1 knows that the previous version does not: the follows, the
  accounts and settings, the notifications, the journeys and the history since the switchover. Never lost: the media (they
  are on the disks, and the next scan sees them) and the torrents; no obligation is broken, because the previous version
  removes no torrent. The longer v1 has run, the more there is to lose, and after a few days repairing v1 is the better
  answer.
- When the way back is given up, on the operator's word, the previous version's clone, environment, configuration and data
  are archived then removed, the `seed-pure` mark leaves the torrents, and the reprise, `--back` and the one-off code are
  deleted from the repository.

## Monitoring and logs

- **PM2.** `pm2 list` for status and restart counts; `pm2 logs <app>` for the console of an app. PM2's own logs live under
  `~/.pm2/logs/` and rotate with pm2-logrotate.
- **The application log**, `logs/personalscraper.json` under each clone (JSON Lines, DEBUG, rotated at midnight, 30 days):
  [`logging.md`](logging.md).
- **The events** of a run are on the bus and, for the interface, on the environment's Redis stream
  (`web.redis_url`, `web.stream_key`); each environment uses its own key.
- **The run history, the destructive journal and the scrape decisions** are in `app.db` and read through the interface.
- **A rule for a long command on this machine.** `personalscraper run` and any long pipeline command run in the foreground
  under a bounded timeout; on two identical consecutive errors, stop, then check for orphan processes, lock files and
  temporary folders.

### Machine guard — a PM2 app outside `ecosystem.config.js`

`scripts/machine_guard.py` is the machine-wide guard against a saturating run: once a minute it reads the one-minute load
and, after three minutes in a row above the machine's capacity, kills the heavy process trees whose working directory is an
development workspace checkout or a checkout's scratchpad — never a service nor the coding assistant's own process. It is the source; the
machine runs a copy of it.

**Why a copy.** The apps of `ecosystem.config.js` run from the prod clone, which holds no guard until the release that
carries it. The guard therefore runs from a copy in `~/.local/bin`, started by hand under PM2 and saved. The script imports
the standard library only (`tests/scripts/test_machine_guard.py` holds it), so any `python3` runs it.

**Install, or update after a change to the script:**

```bash
cp scripts/machine_guard.py ~/.local/bin/machine-guard.py
pm2 start ~/.local/bin/machine-guard.py --name machine-guard --interpreter python3 --restart-delay 60000 -- --loop
pm2 save
```

An update copies the script again, then `pm2 restart machine-guard`. The copy drifts from the repository until it is copied
again: re-copy after every merged change to the guard.

**Logs.** Its own log, `~/Library/Logs/machine-guard.log` (`MACHINE_GUARD_LOG`), moved to `machine-guard.log.1` past 1 MiB:
the minutes above capacity, the heaviest trees, one `GUARD KILLED` line per tree it killed. PM2's stdout and stderr:
`~/.pm2/logs/machine-guard-out.log` and `machine-guard-error.log`, under pm2-logrotate.

A heavy local run goes through `scripts/heavy.sh`, admitted by the machine's budget (`--budget` prints it); its watcher kills
a run beyond its class and logs to `~/Library/Logs/heavy.log`.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `DEPLOYMENT REFUSED` | A guard failed: a dirty tree, the wrong branch, a local branch behind origin, a stale `uv.lock`, a missing venv | Read the line; fix that, run the script again. |
| The health route answers an older commit | The web did not restart, or PM2 holds the old environment | `pm2 restart <web app> --update-env`; read `pm2 logs`. |
| The supervisor does not come back after a deploy | A store refused (exit 78), the lease still held by a dead process, or the library lock held | `pm2 logs <supervisor app>`; on 78 read the refusal, mend it, start the app by hand. |
| A supervisor stays stopped after a deploy | It was stopped on purpose; a deploy never starts it | `pm2 start ecosystem.config.js --only <supervisor app>` from its clone, then `pm2 save`. |
| `web` exits 1 at boot in prod or staging | `web.plex_forward_url` unset, or (prod) a torrent client with no `production_scope` | Set it in the environment's overlay. |
| A process refuses to start: environment mismatch | `PERSONALSCRAPER_ENV` differs from the data directory's `.tm-environment` | Fix the variable, never the marker. |
| A sandbox refuses to write | A root without its marker file, or an unmounted volume | Mount the volume; the marker is the operator's to write. |
| A job fires twice | `schedules.enabled` is on while an old PM2 cron still runs | Remove the cron app; the supervisor is the only scheduler. |
| A key written by the interface is not picked up | The process was not restarted | Restart the web and the supervisor. |
