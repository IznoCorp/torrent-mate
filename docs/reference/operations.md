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
| Secrets file | `~/.torrentmate/.env-prod` | `~/.torrentmate/.env-staging` | `~/.torrentmate/.env-dev` |
| Web | `torrentmate-app`, port 8710 | `torrentmate-web-staging`, port 8711 | `web`, default port 8713 |
| Supervisor | `torrentmate-supervisor` | `personalscraper-preprod-watch` | `torrentmate-supervisor-dev` (`webui/ecosystem.design.config.cjs`) |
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
  the preprod; the development host has its own (`webui/README.md`).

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
  two apps that `POST /api/v1/config/restart-web` restarts; an environment's interface never restarts another's. Dev's
  web has no committed PM2 declaration: its app `torrentmate-v1-dev` needs `PERSONALSCRAPER_PM2_NAME=torrentmate-v1-dev`
  and `PERSONALSCRAPER_PM2_SUPERVISOR=torrentmate-supervisor-dev` in its own environment
  (`pm2 restart torrentmate-v1-dev --update-env` with both set, then `pm2 save`).
- **Dev's supervisor** is declared beside the design host, in `webui/ecosystem.design.config.cjs`, since it runs from the
  worktree tm-design serves and its own environment: `pm2 start webui/ecosystem.design.config.cjs --only torrentmate-supervisor-dev`, then
  `pm2 save`. Started any other way it loses `treekill: false`, and kills its workers at the next restart: `pm2 jlist` must
  read `treekill: false`. The follower that serves `develop` deletes and starts it again at each change of the package.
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
scheduler meets for the first time is only remembered, so switching it on fires nothing at once. One job is asked
outside its cron: `suggestions-refresh`, a minute after the start of the supervisor, when a medium of the library was
never asked for its synopsis in the metadata language (the lists read English until then), or when a card of
« Découvrir » waits for its title to be read (migration 056 leaves the shows stored before it so). One run is bounded to
1,000 provider calls, so it is asked once more ten minutes later when some remain: about 1,000 media take those two runs,
a quarter of an hour. A heavy job never overlaps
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
| `owed-retry` | `35 * * * *` | `55 * * * *` | |
| `plex-watchlist-refresh` | `5 * * * *` | `55 * * * *` | |
| `old-traces` | `45 1 * * *` | `15 2 * * *` | |
| `coherence-check` | `50 4 * * *` | `20 5 * * *` | |

The table is `app/schedulers/jobs.py`'s; the file wins if they differ. The seed purge deletes torrents and their files, so
it exists only in the sandboxes and the command is refused in prod. `pipeline.tunnels.enabled` (in `pipeline.json5`) turns
on the tunnels, the per-release path from completion to Plex match, beside the batch run.

`coherence-check` runs the two checks of what the screens say ([`commands.md`](commands.md) « Coherence checks »). It only
reads: the stores, the torrent client and the staging area, never a library disk, so the library check's rules about files
and filed folders are left to the run by hand. It takes no lock and sends no notification. Système says its last result, and
its run says what was found: `warned` with the anomalies by kind and title, `incomplete` when the torrent client did not
answer and nothing else was found, `error` when a check could not run (a store missing).

The supervisor closes the journal rows of runs whose process is gone, once a minute (`pipeline_run` rows left `running`
by a SIGKILL become `killed`). The `health-check` job revokes the push subscriptions whose device did not refresh its
token for 270 days (Firebase expires it then) and pushes when it finds an anomaly. `personalscraper health-check` typed by
hand closes those rows too, for a machine whose supervisor is stopped (`personalscraper/run_reaper.py`).

A time missed while the machine was off is caught up once, when the supervisor is back: within the day for a job that fires
every day, within three days for one that fires weekly or less (the full index after a long weekend), never for an hourly one.

**Old traces leave by themselves.** `old-traces` removes, once a day, two things past 90 days. `personalscraper old-traces
--dry-run` lists them.

- What a **successful** pass printed. Its line stays in the history, and its page says that the text was not kept. A pass
  that failed, was cut or ended with something left keeps its text for good.
- The whole copy a migration made of a store (`<store>.pre-migration-N.bak`), in the environment's own data folder. The latest
  of each store always stays. **None leaves while the previous version may be put back**: as long as
  `~/.pm2/dump.pm2.before-switchover` or the previous version's configuration (`~/.torrentmate/config`) is there. Both are
  removed when [the way back](#the-way-back) is given up, and the copies then start to leave.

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
2. **Build** (`scripts/build-app.sh <venv> <stamp>`). The application is built (`npm ci` only when `package.json`,
   `package-lock.json` or the Node version differ from the last install that went through, `npm run build:app`, a bundle
   check; no mocks), the backend is installed from the lock (`uv sync --locked`, exactly `uv.lock`), and the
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
3. **Schema changes.** The three stores migrate at boot to the last file of their `migrations/` folder, and a store newer than the code is refused, never half-written; after a release that migrates, run
   `personalscraper library-doctor`. Exit 0 says every check holds; while the library holds videos that read as damaged, exit 5 with
   `whole_videos` alone in alert is the answer to expect. A migration that must also move data names its command in the
   release notes.
4. **Configuration changes.** A key the release added is added to a deployed directory without touching its values:
   `personalscraper init-config --sync` (preview with `--dry-run`). A restart of the web and the supervisor picks it up
   (`POST /api/v1/config/restart-web` from the interface, or `pm2 restart <app> --update-env`).
5. **Command changes.** A renamed or removed command is searched in `ecosystem.config.js`, `scripts/` and the jobs
   catalogue before the release goes out.
6. **Monitoring.** Run `personalscraper health-check` once by hand: exit 0. The Healthchecks heartbeat
   (`HEALTHCHECK_URL`, `notify.healthchecks.enabled`) and the push channel are the alert routes; a missing alert is a defect
   to fix, not to live with.

## The switchover

Production moves from the previous version (v0) to v1 in one day, on the operator's word. v1's production is already laid out
beside v0's, in its own folders ([The three environments](#the-three-environments)), and no step writes in v0's folders:
going back is stopping v1 and starting v0.

| | v0, until the day | v1 |
| --- | --- | --- |
| Clone, venv | `~/deploy/torrentmate`, `~/deploy/torrentmate-venv` | `~/deploy/torrentmate-app`, `~/deploy/torrentmate-app-venv` |
| Overlay, secrets | `~/.torrentmate/config`, `~/.torrentmate/.env` | `~/.torrentmate/config-prod`, `~/.torrentmate/.env-prod` |
| Data (`<v0 data>` below) | `paths.data_dir` of its overlay | `~/.torrentmate/data` |
| PM2 | `torrentmate-web`, `personalscraper-watch`, eight crons `personalscraper-*`, `torrentmate-autodeploy` | `torrentmate-app`, `torrentmate-supervisor`, `torrentmate-autodeploy` |

### Before the day

Each line is done, and read, before a date is set. None of them stops v0.

1. The operator has validated the preprod, and the data take-over was rehearsed on his real data.
2. **The promotion is possible**: `scripts/promote.sh prod --dry-run` says what it would push. While it says « not a
   fast-forward », a hotfix merged into `prod` was not merged back: its merge PR into `develop` records `prod` as merged and
   is merged by a MERGE commit, never squashed (the precedents: torrent-mate#1437, torrent-mate#1464).
3. **v1's clone is built on the rehearsed commit**, the one `staging` serves. Nothing runs from it yet:

   ```bash
   cd ~/deploy/torrentmate-app
   git fetch origin && git checkout --detach origin/staging
   scripts/build-app.sh ~/deploy/torrentmate-app-venv "$(git rev-parse HEAD)"
   ```

4. **The backups run from the versioned scripts**, installed by hand, and the secrets archive exists
   ([The backups](#the-backups)). The unversioned snapshot script they replace fails on a store whose last process closed it,
   which is the state of every store at step D3.
5. **The settings were read**: `scripts/switchover_settings.py`, key by key. His ruling of 2026-12-26: every key is carried,
   the three new trackers included, but c411's publication, which stays off on the day. His ruling of 2027-01-01 replaces
   what that one said of cross-seed: cross-seed (c411, draupnirr, v3x) and RWK (Ratio Warm Keeper), on in the preprod, are on in
   production too if he has validated them and says nothing else; on his contrary word, no `--take` of `cross_seed`,
   `--leave cross_seed.enabled` and `--leave rwk`. It also names the
   secrets D3b adds, and Trakt's key, renewed on the preprod since production's file was copied: D3b replaces it. v0 is not
   touched by it: it reads its own `~/.torrentmate/.env`, and its Trakt provider is off.
6. **The preflight is green**, `--live` included: Plex, Firebase and each metadata provider's key are asked once, no tracker
   ever is. One red is expected until D3b, the former Trakt key (`Trakt refuses TRAKT_CLIENT_ID`).
7. The day is neither a Sunday nor a Monday: the long index jobs run then, and the machine restarts on Monday at 05:00.
8. **Transmission is out of production's overlay**: `torrent.json5` of `config-prod` names it no more, and `.env-prod` holds no
   `TRANSMISSION_*`. Left there, D3b counts three keys more and leaves an empty block behind.

### The day

Every command runs in `~/deploy/torrentmate-app`. `<python>` is `~/deploy/torrentmate-app-venv/bin/python` and
`personalscraper` is that venv's, production named first:

```bash
export PERSONALSCRAPER_ENV=prod PERSONALSCRAPER_CONFIG=~/.torrentmate/config-prod PERSONALSCRAPER_ENV_FILE=~/.torrentmate/.env-prod
```

A step whose check does not hold stops the day: its cause is mended, or its way back taken, before the next one. Durations in
italics are estimates; the others were measured by the rehearsal of 2027-01-02, on copies of the stores, the disks read for
D7 alone and stood in for by sparse files from D8b on.

| Step | What | Its check | Duration | Way back |
| --- | --- | --- | --- | --- |
| D1 | `<python> scripts/release_preflight.py --live` | every line green but the former Trakt key, which D3b replaces | 1 s without `--live` | nothing done |
| D2 | v0 stops, **the poller first**: left running, it would deploy `prod` within a minute of D4. `install -m 600 ~/.pm2/dump.pm2 ~/.pm2/dump.pm2.before-switchover` (that list holds tokens: never a copy under `~/.torrentmate/backups/`, [The secrets](#the-secrets)); `pm2 delete torrentmate-autodeploy`; `pm2 delete torrentmate-web personalscraper-watch personalscraper-backfill-ids personalscraper-follow-detect personalscraper-grab personalscraper-health-check personalscraper-index-enrich personalscraper-index-full personalscraper-search personalscraper-seed-sweep`, **by name, never `personalscraper-*`**, which would take the preprod's supervisor; `pm2 save` | `pm2 list` shows none of the eleven; the preflight says « no v0 run in progress »; nothing listens on 8710 | *2 min* | [v0 starts again](#starting-the-previous-version-again) |
| D3 | `~/.local/bin/tm-data-snapshot.sh --label before-switchover --secrets`, then `python3 ~/.local/bin/tm_snapshot_check.py <the labeled archive> --covers ~/.torrentmate/data --covers ~/.torrentmate/data-staging`; `personalscraper torrents-list` (the client's torrents and their states) and the dry run of `personalscraper torrents adopt` (those D9 will mark) are kept beside them | the check is green for v0's, v1's and the preprod's stores (that archive is the preprod as it was before D8b moved anything); `secrets/` holds an archive of the day | *2 min* | nothing done |
| D3b | The settings: `<python> scripts/switchover_settings.py`, read once more; the same with `--apply --day <today> --take tracker.providers.c411.cross_seed --take tracker.providers.draupnirr.cross_seed --take tracker.providers.v3x.cross_seed --leave tracker.providers.c411.accepts_uploads` (his rulings of 2026-12-26 and 2027-01-01); then the same `--take` and `--leave` with `--verify` in place of `--apply --day <today>`, which reads back each key in production's files; then RWK's folder is made, `mkdir` of the `rwk.download_dir` the run wrote; then D1 again. The first reading ends with status 1, three trackers' keys being absent until `--apply`; `--apply` also prints a `[corrected] genre_mapping.tvdb` line for each line of the former TVDB table | `--verify`: one ✓ a key, « N of N keys carried », N being the count D3b's reading gave and one more for each `--take`, c411's `account_min_ratio` loaded, the secrets file complete; `[derived]` lines name production's `ratio_tag` (`rwk-prod`) and RWK's folder, and D1 again says « RWK is on, with its tag and its folder »; `git -C ~/.torrentmate/config-prod status --short` prints nothing (a run cut midway leaves a file written and not committed: run it again); a file the preprod's overlay has and production's does not (a later release's, `playback.json5` for one) is made and listed in `config-prod/config.json5`; the preflight is green, Trakt included | 1 s a run, *3 min* with the reading | the files kept in `config-prod/.backups/switchover-<stamp>/` (`config.json5` among them when a file was added), and `.env-prod.bak-<stamp>`, go back |
| D4 | `scripts/promote.sh prod`, which tags; then `git fetch origin && git checkout -B prod origin/prod` | the tag exists; the commit is the one `staging` serves | *2 min* | none for the branch, which only moves forward; v0's clone has not moved |
| D5 | v1's web, with **no supervisor**: `scripts/deploy.sh --first-run` | the script ends green (`app.db` and the index migrate at this boot, `acquire.db` when it is first opened): `GET /api/v1/health` answers the commit; the public address shows v1's sign-in page | *3 min* | `pm2 delete torrentmate-app`, then v0 starts again |
| D6 | **The operator signs in with Plex**: he owns the Plex server, so he becomes the first Admin | the interface opens on his account, an Admin. **Whoever asked for something on the preprod signs in now too**: D8b holds the follow of an asker who did not, and carrying it after D12 asks that both supervisors be stopped again. A Plex guest arrives with the guest's role: the operator sets the one they had on the preprod. Neither roles nor their rights are carried: in « Comptes », « Les rôles », he gives each role the rights it has on the preprod. The Plex profiles shared by several accounts are given again the same way, on each account's panel | *2 min* | as D5 |
| D7 | The index: `personalscraper library-index --mode full --no-budget`; `personalscraper library-relink --dry-run`, **whose list the operator reads**; `personalscraper library-relink --apply`, twice; `personalscraper library-index --mode enrich --no-budget`, which reads the new files and, by itself, every video whose tracks or codec are not known ([below](#the-switchovers-index-step)) | both disks read; 99 % of the files linked; the second relink says `rebound=0`; the titles are v0's within the day's changes, less one, v1 holding the two « Friends » folders as one title; `personalscraper library-doctor`, **after the enrich pass** (before it, it reads every unread video itself), says every video has its tracks read, or names the few left and why: it then exits 5, as it does while a video reads as incomplete | 6 min for the full pass, 3 s a relink, 8 min for the enrich pass (Plex paused it twice), 1 min for the doctor; the full scan [at production's size](#the-days-jobs-at-productions-size): 8 s, 10 min at most on slow disks | as D5 |
| D8 | The data take-over: `personalscraper reprise --from <v0 data>`, its report read; the same with `--apply`, twice; then with `--verify` ([The data take-over](#the-data-take-over)) | the counts add up; **no obligation is left aside**; the second `--apply` carries 0; `--verify` breaks no rule | 5 s, 4 s, 4 s, 2 s | stop the web, `personalscraper reprise --from <v0 data> --undo <the first reprise-before-… folder>`, start again at D5; v0's are untouched |
| D8b | What the preprod holds that is kept: `pm2 stop personalscraper-preprod-watch` (and no tunnel still open there), then `<python> scripts/switchover_handover.py --since <follow id or date of his cut>`, **read by the operator**; the same with `--apply`, twice; then `--verify` ([The preprod's media and follows](#the-preprods-media-and-follows)) | the dry run names every folder, follow and torrent, and those that stay; the second `--apply` files nothing; `--verify` says « the handover holds » | 5 s the dry run, about 1 min the first `--apply` (on stand-ins: the index passes over the disk it filed into, longer on a real one), 5 s the second, 5 s the check | `personalscraper reprise --from <v0 data> --undo <the folder the first run printed, `aside` in `handover.json`>` puts v1's stores back; the files and torrents are moved back by hand from `handover.json` |
| D9 | The tags of the torrents v0 left: `personalscraper torrents adopt`, read, then with `--apply`. It adds tags and nothing else: no torrent is paused, moved or removed | run again, it says 0 to mark; `personalscraper torrents-list` says the torrents and states of D3's list | 2 s a command, *2 min* with the reading | none needed: v0 reads the `seed-pure` tag alone |
| D10 | The first sweep of the obligations: `personalscraper seed sweep --silent`; again **at least 30 minutes later**, and before D12: once the supervisor runs, it refuses a sweep by hand. D11 is done during the wait. Refused when fewer than half of the torrents v0 left open are in the client: look at the client first, then, when they are truly gone, add `--client-is-whole` | no obligation « breached »; each one closed is explained; the second report's `released` is read | 3 s a sweep, 30 min of waiting; the first sweep itself [at production's size](#the-days-jobs-at-productions-size): 5 s, 2 min on slow disks, 6 with releases in archives | as D8 |
| D11 | `personalscraper library-catalogue-refresh`: the shows v0 filed since its own refresh have no catalogue yet, and would say no aired count until 6 h. A run reads 50 of them: it is run again until it says `remaining` 0. Then `personalscraper follow detect --dry-run`: what v1 would ask for at that hour (an episode aired since is asked too). The real one is `personalscraper follow detect`, which the supervisor runs at its hour (`follow-detect`, 3 h): it ends the follow of each finished show and film the library holds whole, names them on its run and sends one notice for all of them. The search that follows (3 h 10) takes every request carried from v0 once, whatever v0's last search date, a film not out yet excepted | nothing that v0's last detection did not ask, save what aired since; its last line says how many follows the real one would end and names them, **and the operator reads that list**: carried follows the library holds whole end on the first night (nine of 24 at the rehearsal of 2026-12-31) | 40 to 80 s a run, three runs, then 25 s; [at production's size](#the-days-jobs-at-productions-size) the reading costs no disk and under 1 s beside the providers' answers | as D8. **The last step after which going back loses nothing** |
| D12 | The supervisor, with the tunnels and the schedules: `pm2 start ecosystem.config.js --only torrentmate-supervisor`; the preprod's again, stopped at D8b: `pm2 start personalscraper-preprod-watch`; then `pm2 save`. The search runs at 15:10 as well as at 3:10: started before 15:10, the first real search, and its downloads, are that afternoon's | both supervisors hold their lease; Système is green; its first tick opens a tunnel for what v0 left in flight and nothing else; within the hour the library's cards read French ([Scheduling](#scheduling): `suggestions-refresh` asks for their synopses by itself, twice for about 1,000 media) | *5 min* | [The way back](#the-way-back): from here it loses what v1 did |
| D13 | Nothing to switch on: D3b carried cross-seed and RWK as the preprod holds them (his ruling of 2027-01-01); publication stays off (his ruling of 2026-12-26). Once production's supervisor runs, RWK is set to **« off » on the preprod** (in Réglages, « Mode de RWK »), so the 100 GB are not spent twice; the torrents it holds go on seeding there until their obligations end. The preprod stays in the nightly snapshot for that reason, with no gesture; `TM_STAGING_DATA=none` in the LaunchAgent the day it is given up | c411's page shows cross-seed on, publication off; the Trackers page shows RWK with its room, no « no tag » nor « no folder »; the preprod's shows it off | *1 min* | — |
| D14 | The phones: the sentence below sent to each person, then the operator's own: the application opened, sign-in, notifications allowed, a test one received ([What a phone that holds v0 sees](#what-a-phone-that-holds-v0-sees)) | on his phone | *5 min* | — |
| D15 | v1's poller: `pm2 start ecosystem.config.js --only torrentmate-autodeploy`, then `pm2 save` | its next pass logs both clones « up to date » | *2 min* | `pm2 delete torrentmate-autodeploy`: a deploy is then made by hand |

Without an interface: D2 to D5, *about 10 minutes*. Without automatic downloads: D2 to D12, *about 1 h 30*. The torrent client
never stops: torrents go on downloading and seeding. Between D2 and D15 no push to `staging` reaches the preprod.

### The day's jobs at production's size

Measured on 2027-01-02 on a laptop, on an invented library: 1,500 films and 200 shows in 1,700 folders, 4,000 videos
of sparse files on the internal SSD, 400 torrents (8 of them taken in archives), invented providers. « Disk calls » are the
listings, the readings of a file's facts and the openings of a file under the library's disks. « Slow disks » counts
15 ms for each (an estimate, never measured): a call the system answers from its memory costs less, so it is a ceiling.

| Job | Time | Peak memory (process) | Disk calls, before | Disk calls | Slow disks |
| --- | --- | --- | --- | --- | --- |
| `library-index --mode full` (the index already filled) | 8 s (13 s before) | 138 MB | 72,600 | 40,600 | 10 min (18 before) |
| First sweep and its comparison | 5 s | 126 MB | 129,400 | 22,200 | 6 min (32 before) |
| The same, no release in archives | | | | 8,600 | 2 min |
| Second sweep (D10) | 0.4 s | 121 MB | none | none | |
| `library-catalogue-refresh`, 200 shows of 5 seasons | 0.1 s, the providers' answers apart (1,200 calls) | 66 MB | none | none | |
| `scripts/check-acquisition-coherence.py` | 0.1 s | 81 MB | none | none | |
| `scripts/check-library-coherence.py`, 1,700 or 10,000 filed journeys | 0.3 s | 126 MB | 3,800 | 3,800 | 1 min |
| `coherence-check`: 1,700 sheets, 4,000 files, 200 follows, 10,000 aired episodes, 1,000 waiting asks, no journey; the torrent client's answer apart | 0.1 s | 76 MB | none | none | |

The enrich pass was not measured: sparse files hold no track to read.

### What a phone that holds v0 sees

Played on 2027-01-02 with the two real builds at one local address, in Chromium (Android, desktop) and WebKit (iPhone), on
invented data. The installed icon stays: both versions have the same address, the same scope and the same identity (`/`), and v1's
worker is served at v0's worker's address (`/sw.js`).

| When | What the person sees |
| --- | --- |
| D2 to D5, nothing answers | v0 from its own store, on its sign-in page; signing in there fails. Nothing is lost |
| v0 opened after D5 | v0's sign-in page for three seconds at most, then v1's, with no gesture |
| v0 left open, then taken back in hand | the same, within five seconds |
| v0 left open and looked at all along | « Reconnexion… » and lists that stay as they were, until v0 looks for its next version: every 15 minutes |
| Signing in | asked once: v1 never reads v0's session (`tm_session`), which is left in the browser for the way back |
| A former address | v1's sign-in page, then the home. Signed in, the addresses v1 does not serve (`/control`, `/pipeline`, `/config`, `/scraping`, `/registry`, `/medias`, `/systeme`, `/controle`) say « introuvable » with a link home: no redirection, his ruling |
| Notifications | v0 had none: nothing rings twice. v1 proposes them, and each person allows them on each device |
| The way back | the next opening, or the page taken back in hand (the sign-in page too), is v0 again, its session still good if it was less than 30 days old |

What no code can do, and is said to the people instead:

- A v0 kept under the eyes changes at its next look only. Closing the application and opening it again is enough.
- The icon and the name on the home screen are redrawn by the phone when it likes; an iPhone keeps the former ones until the
  application is installed again. It works as it is.
- On an iPhone, notifications exist in the installed application alone, never in Safari.

The sentence to send, once D12 is done:

> « TorrentMate a changé de version. Fermez l'application, rouvrez-la, puis connectez-vous avec Plex. Si l'ancien écran
> s'affiche encore, attendez quelques secondes. Pour être prévenu, acceptez les notifications quand elle le propose. »

### Starting the previous version again

Before D12 once v1's web is stopped (`pm2 delete torrentmate-app`), and after D12 as the last gesture of
[The way back](#the-way-back), **never before its steps 1 to 5**. In **v0's** clone, `~/deploy/torrentmate`: `pm2 start ecosystem.config.js --only <app>` for
`torrentmate-web`, `personalscraper-watch` and each of the eight crons, then `pm2 save`. **Never `torrentmate-autodeploy`**, nor
`pm2 resurrect` from the list kept at D2, which holds it: once `prod` is v1, that poller would deploy v1 over v0's clone.

### The switchover's index step

`library-relink`'s third pass rebinds the files of year-numbered seasons (« Saison 1934/S1934E06 », Looney Tunes, Tom et Jerry,
the Disney animated shorts) held on the show's item-level release to their episodes. `--dry-run` lists, per show, the files it
would rebind and the episodes it would create (`<title>: files=<n>, episodes_created=<n>`) and writes nothing. It is idempotent:
a second `--apply` reports `rebound=0`.

The enrich pass repairs the tracks v0 and the first index never read: on 2026-12-30, 3,399 videos of the prepared index had no
track (2,761 of 50 MiB or more), nearly all because their path holds an accent and the pass ran in the C locale; 348 more said the
name of their wrapper (`V_MS/VFW/FOURCC`) in place of their codec. Nothing is to be done by hand: the pass takes them whatever its
locale, and D1's preflight counts the videos without a track. Measured on a copy of that index, over 325 of them read on both disks: 66 s, that is
0.2 s a file, about 13 minutes for the whole; each file's tracks were those `ffprobe` reads. A video that still gives none is tried
again by the next passes, five times in all; `library-doctor` names it with its cause.

The same pass reads once more the Matroska files one of whose tracks names no language, for the title of that track (migration 022): on a
copy of that index, 8,945 files on both disks in 354 s, 0.04 s a file, no other fact of them changed. Without the pass, the
supervisor reads them by itself, 30 s an hour.

It is needed once, on production, after v1 runs there: the previous version's index linked those shows at the show level, and a
scan keeps a file's link. Its place in the day is step D7 ([The day](#the-day)).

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

**Times**, read on a rehearsal with copies of production's stores (2027-01-02): about 5 seconds for the dry run, 4 for each
`--apply`, 2 for the check, 2 for the undo. An `--apply` killed midway was run again: the check broke its rules before that run
and none after it. The full scan before it took 5 to 7 minutes on production's disks (v1's scans
of 2026-12-21 and 2026-12-23, and the previous version's weekly ones).

**When it goes wrong.** Each line is committed on its own: a run cut at any point is run again and ends in the same stores
(rehearsed by killing it at seven moments). To take everything back before v1's supervisor starts:
`personalscraper reprise --from "$V0" --undo <reprise-before folder>` puts the three stores and the ingest tracker back as that
run found them. Take the folder of the FIRST run: a later one holds what the runs before it carried. Never delete v1's
`acquire.db` instead: the catalogue of aired episodes in it takes days to fill again.

**What is not carried**, by the operator's ruling (Q3): past runs, settled decisions and filed journeys. An obligation takes
from its filed journey the folder it holds, so that v1 refuses to delete or replace it while its seeding is owed. A torrent
the previous version filed with no obligation row loses the link to its folder; the seed sweep writes an obligation for one
the client still holds, and finds its folder again by its files: the library's videos of exactly the same size, whatever
they are called there (`acquire/obligation_backfill.py`). In several folders, or while some of its videos are not found,
each folder found is kept and the next sweep asks again. A torrent whose videos are
packed in archives is not found so.

Left behind too, and counted in the report: a closed request for a medium the library owns, and a closed request that no
follow asks for. Where a closed row stood at the same episode as a carried one, the carried one keeps the releases it tried.

**A store of an earlier schema.** `--apply` brings v1's `acquire.db` to the schema of the code that runs it, a store an
earlier run already carried included, and changes none of its carried rows. `--verify` writes nothing, so it does not: after
an update of v1's code it says the rule on the stores is broken, and no other, until `--apply` is run again.

## The preprod's media and follows

The operator follows real things on the preprod so as not to spend his ratio twice: at the switchover, what was asked from
his cut on goes to production. `scripts/switchover_handover.py` does it, run by hand in production's environment
(`PERSONALSCRAPER_ENV=prod`, `PERSONALSCRAPER_CONFIG`, `PERSONALSCRAPER_ENV_FILE`), with `--preprod-config` when the preprod's
is not `~/.torrentmate/config-staging`. `--since` has no default: a preprod follow's id (from the instant it was followed,
included) or an ISO date.

**What leaves, two rules.**

- **A folder of the preprod's library** leaves when a follow asked for from the cut on asked for it, standing or removed since;
  or, when no follow is known, when it was taken or filed from the cut on. A folder no follow carried along asks for is
  listed « carried without a follow ».
  `--include <folder name>` takes one more. What stays is listed with why.
- **A follow** leaves when it is standing, was asked for from the cut on and somebody asks for it. Its row, its requesters and
  what it still wants are copied; production's follow of the same medium keeps its own values and gains the requesters.
  Accounts are matched by Plex id, else by e-mail: one not signed in to production, or two different answers, **holds** the
  follow, named. It is carried by a later run, once that person has signed in, running or paused as its owner left it; the media do
  not wait for it.
- A follow's requests that are still asked go with it, a season split into its episodes included: its row holds what
  was tried, and whether the person took the episodes rather than a pack.
- The **« not interested » marks** of each account are added to the same person's in production, matched as the
  requesters are; production's own mark of a title is never replaced. Those of a person not signed in wait for a later
  run.
- The shows somebody **keeps** although nothing has come of them for two years (« Garder ») stay kept, on production's
  own follow of the same show, which most often comes from v0; an answer given there on a later episode stays.
- The torrents **RWK** holds stay the preprod's, with their seed obligations, their cost and their upload:
  the preprod goes on seeding them, and so its takes and passes (`ratio_take`, `ratio_pass`) stay too. Production's
  RWK starts with its own tag (`rwk-prod`) and folder.
- The preprod's history (runs, journeys, closed obligations of removed media) stays. What becomes of each
  table of `acquire.db` and `app.db` is listed, with why, in `personalscraper/app/handover/tables.py`.

**What it does.**

- Media are filed by the engine's own dispatch (a show is merged, a film replaced), by **hard link** on one volume: no byte is
  copied. A show merged into production's has its arriving videos checked first, and the index then passes over each disk filed
  into. On a disk that cannot link it files nothing and says so; `--allow-copy` copies instead. Production's Plex is
  asked for a partial scan of each folder, and of the preprod's parent folder. Watched state is Plex's own, keyed on the
  matched title: nothing is done for it, and it was not tried (it would write to Plex).
- Each torrent of those media is moved under production's complete folder (`setLocation`, a rename: nothing is rechecked), its
  seed obligation is copied whole (since when, what was served), its provenance, cross-seed rows and ingest tracker entry with
  it; a debt that names its files under the preprod's complete folder names them under production's; then it takes
  production's tags and **loses the preprod's category last**. Refused by qBittorrent, not finished within 10 minutes,
  or its media not filed: it stays the preprod's **with its debt**, nothing of it is written in production, and
  the next run takes it.
- The preprod's carried follows, and those whose media left, are paused: the only write in the preprod's stores. Both
  environments' supervisors are stopped, and a journey still open or a torrent still downloading refuses `--apply`: wait for
  its end.

With a follow goes what its owner stopped waiting for; with a torrent, the other folders its files went to, its cost, its
upload and what was published of it; with a filed medium, what the app wrote in it, still owes it and was accepted for it.
A filed folder stays owed to the index, and to Plex, until each took it: a failed one is said, and the next run asks again.

**Before the first write** it copies production's stores into a `reprise-before-<date>/` folder, which it prints.
`handover.json` in production's data folder holds each folder filed (from, to, its files) and each torrent's former save path
and tags. A run cut anywhere is run again, and so is a run after `--undo`: a number the first run writes in `acquire.db`'s
header tells the stores were put back: the follows are carried again, and the titles of the folders already filed are
written again in the index. `--verify` is for right after: it checks each file at its new place, each torrent's
marks and debt, each follow and requester, and writes nothing.

**Going back** before D12: the `--undo` of D8b restores the stores, never the files. Each folder is moved back to the `source`
`handover.json` names (a film that replaced production's copy has no older copy left), and each torrent back with « Set
location » to its `save_path`, its category and tags restored. After D12, [the way back](#the-way-back) is unchanged: `--back`
tells the previous version the handed-over hashes, so it does not ingest them again.

## The way back

Production's branch only moves forward: `prod` takes fast-forwards, so a bad release is mended by a hotfix PR into `prod`,
never by moving the branch back. The way back described here is another thing: going back from v1 to the previous version of
the application, while it is kept.

- Until the way back is given up, the previous version's clone, virtual environment, two configuration files and data folder
  stay where they were. Production's v1 lives beside it, in its own folders, so going back is stopping two apps and starting
  the previous version's: no store is migrated in place, and the previous version refuses a store newer than itself.
- The gesture, in this order. Steps 3 to 5 come before any cron of the previous version: its requests stayed open while v1
  answered them, and its index is the one of the day it stopped. Started at once, it would search for each medium v1 filed
  and download it a second time, on the account's ratio.
  1. Stop v1: `pm2 delete` of `torrentmate-autodeploy`, `torrentmate-supervisor` and `torrentmate-app`.
  2. `personalscraper reprise --from <v0 data> --back --since <date>`, in v1's environment: it adds to the previous
     version's ingest tracker the hashes v1 ingested since the switchover, after making a copy, and writes nothing else.
     Without it the previous version would ingest again what v1 filed.
  3. The previous version's index, **both commands**, in a new shell that names nothing of v1's:

     ```bash
     cd ~/deploy/torrentmate && export PERSONALSCRAPER_CONFIG=~/.torrentmate/config
     ~/deploy/torrentmate-venv/bin/personalscraper library-index --mode full --no-budget
     ~/deploy/torrentmate-venv/bin/personalscraper library-relink --apply
     ```

     5 to 7 minutes for the first (391 to 397 seconds, its last five weekly ones), seconds for the second. The first finds the
     files and ties them to no film or episode, so the previous version still asks for them: played on a copy on 2026-12-30,
     it asked for an episode v1 had filed after the index alone, and closed it as owned after the relink. No cron of its own
     runs the relink.
  4. **The check**: `~/deploy/torrentmate-app-venv/bin/python ~/deploy/torrentmate-app/scripts/way_back_check.py --v0-data
     <v0 data>`. It reads the stores and writes nothing. Green, it says how many films and episodes it compared. Red, it names
     each medium the previous version would ask for again: an index or a relink that has not run, or a release v1 took and
     has not filed.
  5. A release still on its way has no request and no file the previous version could know: start v1's two apps again, let it
     be filed, and take the steps again from 1. **While the check is red, no cron of the previous version starts.**
  6. [Start the previous version again](#starting-the-previous-version-again). Its own poller is **never** started again: it
     would deploy `prod`, now v1, over its clone.
  7. The preprod's supervisor, when D8b stopped it: `pm2 start personalscraper-preprod-watch`, then `pm2 save`.
- **What is lost, and what is never lost.** Everything v1 knows that the previous version does not: the follows, the
  accounts and settings, the notifications, the journeys and the history since the switchover. Never lost: the media (they
  are on the disks, and the next scan sees them) and the torrents; no obligation is broken, because the previous version
  removes no torrent. The longer v1 has run, the more there is to lose, and after a few days repairing v1 is the better
  answer.
- When the way back is given up, on the operator's word, the previous version's clone, environment, configuration and data
  are archived then removed, `~/.pm2/dump.pm2.before-switchover` is deleted (the old copies of the stores leave from then on), the `seed-pure` mark leaves the torrents, and
  the reprise, `--back` and the one-off code are deleted from the repository.

## The way back from one aired catalogue

`acquire.db` 062 folds the follows' own episode lists (`aired_episode`, `aired_season_undated`,
`followed_series.series_status`) into `catalogue_show` / `catalogue_episode` and drops them. What differed between the two
lists is kept in the store:

```bash
sqlite3 <data dir>/acquire-<env>.db 'SELECT difference, COUNT(*) FROM catalogue_union_difference GROUP BY difference'
```

The code before 062 refuses a store at 062. To go back to it, the two apps stopped, put back the snapshot the migration
wrote beside the store (`<acquire store>.pre-migration-62.bak`), remove the store's `-wal` and `-shm` files, then start the
previous code. That snapshot leaves after 90 days like the others, once a later one exists and the way back to the previous version is
given up (« Old traces leave by themselves »). What the pipeline wrote in `acquire.db` after the migration is lost with it (the asks, the grabs, the seeding
obligations): go back the same day or repair forward. A torrent grabbed in between stays in the
client with no obligation the restored store knows: every deletion is refused until a sweep has read the client against it
([Back from a backup](#back-from-a-backup)). The code before that guard has none: there, list the client against the
store before anything is deleted.

## The backups

| What | When | Where, under `~/.torrentmate/backups/` | Kept |
| --- | --- | --- | --- |
| The data: v0's, production's and the preprod's stores and state files, one checked archive | every day at 02:30, a LaunchAgent running a copy of `scripts/tm-data-snapshot.sh` | `daily/` | 14 days |
| The first good snapshot of each ISO week | with it | `weekly/` | 8 weeks |
| A snapshot with a name (`--label before-switchover`) | by hand | `labeled/` | for good |
| The secrets, encrypted | with each new weekly, and with `--secrets` | `secrets/` | 8 archives |
| The torrent client's own state, encrypted the same way | with each run of the snapshot | `client/` | 14 archives |
| A copy of that whole folder on another disk | every week, by the machine's own media backup, outside this repository | the backup disk | as the folder |

**What a snapshot covers.** Each store is copied through SQLite's backup API, its source opened read-only, then checked
(`integrity_check`, `user_version`, the rows of each table). v1's three stores are required: a store that is missing, or a
copy that fails, is an alert (a file on the desktop, a notification, a message) and never replaces a good snapshot. `TM_V1_DATA`
names production's data folder if `paths.data_dir` of `config-prod` ever moves. Once the previous version's data is removed,
the LaunchAgent sets `TM_V0_DATA=none` (`EnvironmentVariables`), else its absence alerts every night. The stores in the
snapshots are **not** encrypted.

**The preprod is in it too**, under `staging/`: its follows, requests, obligations and accounts go to production at the switchover.
Its three stores and its small state files are taken, never the copies kept beside them (`before-*` folders, `*.before-*`, the
migrations'). It is taken whole or not at all, and after production: when one of its stores fails, the snapshot of production is kept
without it and the alert says « the PREPROD is not in this snapshot ». Its folder gone is said in the log alone.
`TM_STAGING_DATA` names the folder (`~/.torrentmate/data-staging`), `none` leaves it out.

**Proving that it restores.** `python3 scripts/tm_snapshot_check.py --covers ~/.torrentmate/data --covers ~/.torrentmate/data-staging --max-age-hours 36` extracts the
newest daily into a temporary folder, compares each file with the manifest (size, sha256, integrity, version, rows of each
table), says whether every store of each folder named is in it, and deletes what it extracted. Given a path, it checks
that archive: the weekly copy's too.

**When a night brings no backup.** The snapshot says its own failures. One that never ran says nothing, so production's
health check looks for the newest daily: older than 36 hours, or shorter than `INDEX.tsv` says, it reaches the Admins
like any other service down.

### Back from a backup

The stores are then a day old, and the files, the torrent client and Plex are of today. **Until the first sweep has read
the client against the restored store, every deletion is refused**: a torrent taken since the backup may owe seeding that
the store has forgotten. In this order, with the environment's variables set (`PERSONALSCRAPER_ENV`,
`PERSONALSCRAPER_CONFIG`, `PERSONALSCRAPER_ENV_FILE`):

1. Stop the supervisor, then the web.
2. Check the archive (`scripts/tm_snapshot_check.py <archive>`), then extract it (`tar -xzf`).
3. Set the current store aside, out of the data folder, **with its `-wal`, its `-shm` and any `<store>.corrupt-*`**: while a
   quarantined file is there, the store is refused whatever stands in its place. Leave the rest of the folder.
4. Copy the archive's `v1/<store>` in its place. With every store lost, copy all of `v1/`, `.tm-environment` included (a
   hidden file, which `*` leaves out), into an empty data folder. **For the preprod**, the same with `staging/` and
   `~/.torrentmate/data-staging`, its stores keeping their names (`library-staging.db`), its own variables set in step 1, and its
   two programs, `torrentmate-web-staging` and `personalscraper-preprod-watch`. Never one environment's files in the other's folder.
5. Every library disk mounted and the client answering with its torrents:
   `personalscraper library-index --mode full`, **then** `personalscraper seed sweep --silent`. The first finds what was
   filed since, so that nothing filed is fetched again. The second writes the missing obligations, finds each torrent's
   folder and marks as ingested what is filed already, save a torrent in
   archives, which the next ingest takes in again. It logs `seed_sweep_store_compared` once deletions are
   possible again. A torrent the client is still checking holds its folder already, and gets its obligation once checked.
   Until it succeeds, System's locks block says « Deletions: refused for now » with what is missing: the client silent,
   a disk away, or **more than a tenth of the torrents that still owe missing** from the client (one is accepted of a few,
   never all; a store no sweep ever read, the previous version's, is asked half). In that case nothing is swept at
   all, since each missing torrent would be written as a broken obligation half an hour later. Put them back in the client;
   when they will not come back, a person says so: `personalscraper seed sweep --silent --client-is-whole`.
   Or the name of a torrent taken **in archives** (RAR) that may still owe fits no folder of the library: what its archives
   weigh proves nothing alone. The log names it (`acquire.restored_store.unsettled`). It ends when its folder bears its title; else the same
   `--client-is-whole` goes on without it.
6. Start the web, then the supervisor. A store of an older version migrates when it is first opened. The supervisor asks
   the sweep itself a minute after its start when step 5 was left out, but it may then search before the index is read.

**The first start of the version that brings this guard** goes through the same door: no store has its mark yet, so deletions are
refused until the sweep asked a minute after the start, and the interface says to try again in a few minutes. That one sweep
reads the category folders of the disks, one disk after the other and one folder at a time, when the client holds a
torrent, and asks the client the files of each: one listing a folder and one size a video. 4,000 videos in 1,700 folders are 0.1 s on an internal
SSD; on a slow external disk, counting 15 ms for each (an estimate, never measured there), about two minutes. Torrents taken in
archives with no known folder add one reading of every medium's sheet and folder, once for all of them: about three and a half
minutes more ([measured](#the-days-jobs-at-productions-size)).

Lost for good: what people did between the backup and the loss (follows, requests, settings of their accounts, answers given,
the journal of that day). The index and the obligations come back from the disks and the client.

| What is lost | What to do | Measured on a small made-up library |
| --- | --- | --- |
| One store | the steps above; for `library.db` alone, step 5's index is enough | seconds, plus the full scan |
| Every store | the steps above, step 4 with all of `v1/` | seconds, plus the full scan |
| The settings or the secrets | « The secrets » below: restore, then put each file at its path; no store to touch | seconds, once the private key is at hand |
| The whole machine | [`INSTALLATION.md`](INSTALLATION.md), the secrets, the disks, the torrent client **with its torrents** (« The torrent client's state » below), then the steps above, step 4 with all of `v1/` | as above, plus the installation |
| A library disk | nothing at once: see below | |

**A library disk that is away or dead.** Nothing is concluded from it: its titles stay owned, nothing of it is deleted, asked
again or proposed, and each scan ends unfinished (exit 4). An empty disk mounted in its place is refused the same way, since
its identity is another. Once the former one will not come back, say so:
`personalscraper library-index --mode full --disk <id> --replaced` (with `--dry-run` first). From then on its files are
looked for, and counted as gone after `indexer.scan.n_strikes_for_softdelete` full scans (3): **the episodes of followed shows are then asked again**, so pause the
follows that should not be before it.

**What no backup of this repository holds**, to keep by other means: the media themselves, the torrent client's settings, the LaunchAgents, the reverse proxy's and the
tunnel's settings, and Plex's own library. Redis holds nothing that must survive.

### The torrent client's state

One `.torrent` and one `.fastresume` a torrent, and the queue: without them nothing seeds again, whatever the disks hold. They
carry private announce addresses, so they are archived encrypted, to the certificate of « The secrets », and the plain snapshot
never holds them. The client runs meanwhile and is only read. `TM_CLIENT_STATE` names the folder when it is not
`~/Library/Application Support/qBittorrent/BT_backup`. No folder or no certificate is said in the log and is no alert;
a folder that holds no torrent any more is one, and the earlier archives stay. `tm_snapshot_check.py` says how many torrents the
newest archive holds. It supposes that the client keeps its resume data as files (its « Resume data storage type »), not in a database.

**Putting it back**, the client **stopped, and before it is first started** on a new machine, since a client that starts empty
writes its own state over it:

```bash
python3 tm_secrets_backup.py restore tm-client-<stamp>-<torrents>.tar.gz.cms --key torrentmate-backup.key --into client-back
```

Copy what `client-back/BT_backup/` holds into the client's own `BT_backup`. The disks must be mounted at the same paths. Start
the client, and let it check its files before « Back from a backup », step 5.

### The secrets

`scripts/tm_secrets_backup.py` archives what no repository holds and the snapshots leave out: the environments' secrets
files, the push channel's service account, the four overlays with their history, the keys beside the stores, and PM2's
declarations. `tm_secrets_backup.py list` prints the exact list, by name. The operator's own credential store is not the
project's and is not in it. The archive is made in memory and encrypted (AES-256, openssl's CMS) to the operator's **public**
certificate, `~/.torrentmate/backups/backup-recipient.pem`: nothing plain reaches a disk, and this machine cannot read what it
writes. Without the certificate nothing is archived, and the nightly log says so. No plain copy of any of these files goes
under `~/.torrentmate/backups/`, PM2's list included: that folder is copied as it is to another disk every week.

**The key pair is made once, by the operator, on another computer.** The command (`tm_secrets_backup.py key-command` prints it)
asks for a passphrase twice, then once more:

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -aes-256-cbc -out torrentmate-backup.key && openssl req -x509 -new -sha256 -days 7300 -subj "/CN=TorrentMate backup" -key torrentmate-backup.key -out torrentmate-backup.pem
```

`torrentmate-backup.key` and its passphrase go in his password manager **and** in one other place that is not this machine
(a USB key kept elsewhere): once lost, no archive can be read. Only `torrentmate-backup.pem`, which is public, comes here.

**Restoring**, on a computer that holds the private key:

```bash
python3 tm_secrets_backup.py restore tm-secrets-<stamp>.tar.gz.cms --key torrentmate-backup.key
python3 tm_secrets_backup.py restore tm-secrets-<stamp>.tar.gz.cms --key torrentmate-backup.key --into restored
```

The first line checks every file against the archive's manifest and writes nothing; the second writes them under `restored/`,
at their paths under the home folder, readable by their owner alone. From there each is put in place by hand.

### Installing the scripts, or updating them

The LaunchAgent runs a copy, as the machine guard does: re-copy after every merged change. The two Python scripts stand beside
the first.

```bash
install -m 755 scripts/tm-data-snapshot.sh scripts/tm_secrets_backup.py scripts/tm_snapshot_check.py ~/.local/bin/
~/.local/bin/tm-data-snapshot.sh && python3 ~/.local/bin/tm_snapshot_check.py --covers ~/.torrentmate/data --covers ~/.torrentmate/data-staging
```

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
development workspace checkout or a checkout's scratchpad — never a service nor the coding assistant's own process. A heavy tree
in a checkout's `.claude/worktrees/`, in any other session's scratchpad or in a play stand (`/private/tmp/preprod-play-*`)
is only named, never stopped. It is the source; the machine runs a copy of it.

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
the minutes above capacity, the heaviest trees, one `GUARD KILLED` line per tree it killed, one `GUARD SEEN, not stopped` line per tree it only names. PM2's stdout and stderr:
`~/.pm2/logs/machine-guard-out.log` and `machine-guard-error.log`, under pm2-logrotate.

A heavy local run goes through `scripts/heavy.sh`, admitted by the machine's budget (`--budget` prints it); its watcher kills
a run beyond its class and logs to `~/Library/Logs/heavy.log`. Runs start in the order they asked, save that a cheaper
one passes an older one refused for the idle cores or the load, for 5 minutes at most (`HEAVY_PASS_SECONDS`).

## What the application reads and writes on the disks

**Method**, read only, with what the machine already counts: no benchmark, no walk of a library disk, no command to Plex
or to the torrent client.

- `diskutil list` names each device; `iostat -I -d <devices>` gives the bytes of each since boot, reads and writes
  together (divide by the uptime), and `iostat -d -w 10 -c 30 <devices>` a window of five minutes.
- `lsof <volume>` names who holds a file open at that moment.
- What each job did and how long it ran: the `pipeline_run` and `scan_run` tables of each environment's stores, opened
  with `sqlite3 -readonly`; the scheduled hours are in `app/schedulers/jobs.py`.
- What was downloaded: the client process's network bytes (`nettop -P -L 1`).
- The logs' volume by event, and Plex's own logs for what it analyses.

**Conclusions** (2027-01; the days measured carried development trials, so they bound the application from above).

- **Library disks.** The application writes what was downloaded, once, when it files it; the download staging copy is an
  APFS clone and costs nothing. Its scheduled reads are small: the weekly full scan lists files without reading them, and
  the weekly enrich pass reads the headers of the new videos only. Playback and Plex's nightly analysis are Plex's reads,
  not the application's.
- **Internal disk.** Development work dwarfs the application. Of the application's own writes, the largest found that
  served nothing were the reinstall of the interface's dependencies at every deploy and a log line at each opening and
  closing of a store (most of what the sandboxes logged); both are removed.
- **Not the application's to change:** Plex libraries that cover the download folder, the staging folder and the
  sandboxes are analysed like any other, so a file can be analysed before it is filed and again after.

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
