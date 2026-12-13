// PM2 ecosystem file for personalscraper's webs and supervisors.
//
// Apps are started by name, never the file whole:
//   pm2 start ecosystem.config.js --only <app>[,<app>] && pm2 save
//
// The 'interpreter: "none"' setting means PM2 spawns the command directly,
// not through a Node/Bun interpreter.  personalscraper is a Python CLI
// entry point installed via pip.
//
// ENVIRONMENT SEPARATION (ENV-SEP):
//   dev     = ~/dev/PersonalScraper  — this checkout, feature branches, NO PM2 daemons.
//   prod    = ~/deploy/torrentmate-app — tracks `prod` (autodeploy): `torrentmate-app` and
//             `torrentmate-supervisor`, on their own venv, overlay (~/.torrentmate/config-prod)
//             and secrets (~/.torrentmate/.env-prod).
//   staging = ~/staging/torrentmate  — tracks `staging` (autodeploy). The PREPROD: its web
//             and its supervisor, in the `staging` environment
//             (PERSONALSCRAPER_ENV=staging) on its own overlay, secrets file, data_dir and
//             disk roots — it shares nothing with prod but the torrent client, inside its
//             own category (O-1 A). scripts/deploy-staging.sh restarts these apps alone.
//
// Every app that runs the personalscraper binary names its environment explicitly
// (PERSONALSCRAPER_ENV): an unset variable is refused, never read as prod. Prod's
// processes name "prod"; the preprod's name "staging". Each app runs from its clone's binary
// + cwd, with its config dir passed explicitly.
//
// NOTE: paths are written inline, each a `${HOME}/…` template (HOME: the home folder of whoever
// runs pm2; no other const), so the regex drift-guard in tests/indexer/test_ecosystem.py can
// parse them. Keep the preprod's three canonical strings in sync:
//   staging clone : ~/staging/torrentmate
//   staging binary: ~/staging/torrentmate-venv/bin/personalscraper
//   preprod config: ~/.torrentmate/config-staging (secrets: ~/.torrentmate/.env-staging)
// and v1's production:
//   clone : ~/deploy/torrentmate-app
//   binary: ~/deploy/torrentmate-app-venv/bin/personalscraper
//   config: ~/.torrentmate/config-prod (secrets: ~/.torrentmate/.env-prod)

const HOME = require("os").homedir();

module.exports = {
  apps: [
    // TorrentMate web UI — PREPROD (tm-staging.iznogoudatall.xyz, port 8711): v1's process,
    // serving the application scripts/build-app.sh published, behind its session.
    // Runs from the staging clone (~/staging/torrentmate) with its OWN venv, in the
    // `staging` environment on the preprod's overlay and secrets file (never the
    // canonical .env beside prod's overlay, k2-prep DESIGN § 2.2). The read-only role
    // of the old staging clone is retired: the preprod writes inside its own roots.
    {
      name: "torrentmate-web-staging",
      script: `${HOME}/staging/torrentmate-venv/bin/personalscraper`,
      args: `web --port 8711 --interface ${HOME}/staging/torrentmate/personalscraper/build_stamp/interface`,
      interpreter: "none",
      cwd: `${HOME}/staging/torrentmate`,
      autorestart: true,
      kill_timeout: 30000,
      env: {
        PYTHONUNBUFFERED: "1",
        PERSONALSCRAPER_ENV: "staging",
        PERSONALSCRAPER_CONFIG: `${HOME}/.torrentmate/config-staging`,
        PERSONALSCRAPER_ENV_FILE: `${HOME}/.torrentmate/.env-staging`,
        // The two apps a restart asked in the preprod's interface takes: its web and its
        // supervisor, never another environment's (POST /api/v1/config/restart-web).
        PERSONALSCRAPER_PM2_NAME: "torrentmate-web-staging",
        PERSONALSCRAPER_PM2_SUPERVISOR: "personalscraper-preprod-watch",
        PERSONALSCRAPER_LANG: "fr",
      },
    },

    // ---- Continuous deployment (autodeploy poller) ----
    // Watches origin and redeploys a clone when its tracked branch advances:
    //   prod    advances → scripts/deploy.sh          (v1's clone ~/deploy/torrentmate-app)
    //   staging advances → scripts/deploy-staging.sh  (staging clone ~/staging/torrentmate)
    // Both move only through scripts/promote.sh, by fast-forward (docs/features/git-flow).
    // Runs from v1's production clone (prod) so the poller itself is not driven by the dev
    // checkout's branch. This is a shell script (not the Python CLI), so interpreter
    // is /bin/bash. 60 s loop (AUTODEPLOY_INTERVAL); restart_delay backs a crashed
    // poller off by 60 s so a persistent failure does not hot-loop PM2.
    {
      name: "torrentmate-autodeploy",
      script: "./scripts/autodeploy-poll.sh",
      interpreter: "/bin/bash",
      cwd: `${HOME}/deploy/torrentmate-app`,
      autorestart: true,
      restart_delay: 60000,
    },

    // PM2 6's cron_restart (croner) DOUBLE-FIRES: the timer fires 1-10 s before the minute
    // (measured: 1 s in 98 % of 2 692 early starts), the job is re-registered, and its next
    // occurrence being the very same minute it fires again at :00, stopping the instance the
    // first fire started (SIGINT, SIGKILL after the 1.6 s default kill_timeout). autorestart
    // plays no part: it is false and the app has exited. No app below uses cron_restart (the
    // scheduled jobs run through the supervisor); prod's PM2 crons are guarded in the CLI: a
    // process PM2 started for a cron (env `cron_restart` set) waits out the minute before it
    // opens a run row — personalscraper/cron_align.py. Rows an interruption still leaves
    // `running` are closed `killed` by the hourly health-check — personalscraper/run_reaper.py.

    // ---- PREPROD daemon ----
    // The preprod's watcher daemon: triages the preprod's own grabs (ingest, sort, scrape, dispatch
    // into the preprod's roots); reads only the preprod's qBittorrent category (torrent scope).
    // It runs the supervisor, which carries the watcher's poll and admits the queued runs; the
    // watcher's name is kept.
    // `treekill: false`: a stop, restart or deploy signals the supervisor alone. Its workers are
    // its children, and PM2's default tree kill ended the run in flight; a worker must outlive the
    // supervisor so that the next one adopts its run.
    // This supervisor fires its scheduled jobs while its overlay's `schedules.enabled` is true
    // (K8; the times are app/schedulers/jobs.py's).
    {
      name: "personalscraper-preprod-watch",
      script: `${HOME}/staging/torrentmate-venv/bin/personalscraper`,
      args: "supervise",
      interpreter: "none",
      cwd: `${HOME}/staging/torrentmate`,
      autorestart: true,
      restart_delay: 5000,
      max_restarts: 10,
      kill_timeout: 30000,
      // 78 = commands/supervise.py LIBRARY_REFUSED_EXIT: the library store was refused for a reason a
      // restart cannot heal (a failed script, a newer or a corrupt store). PM2 leaves the app stopped
      // instead of snapshotting and restoring the store at every try; exit 1 (the indexer's lock held)
      // is still restarted.
      stop_exit_codes: [78],
      treekill: false,
      env: {
        PYTHONUNBUFFERED: "1",
        PERSONALSCRAPER_ENV: "staging",
        PERSONALSCRAPER_CONFIG: `${HOME}/.torrentmate/config-staging`,
        PERSONALSCRAPER_ENV_FILE: `${HOME}/.torrentmate/.env-staging`,
        PERSONALSCRAPER_LANG: "fr",
      },
    },

    // ---- v1's production (K9 DESIGN § 2.1, § 2.7) ----
    // Started on the switchover day: the web first, the supervisor once the reprise is checked. scripts/deploy.sh restarts the web, and the supervisor only when PM2
    // already keeps it running from v1's clone: it never starts it. One authority: the supervisor
    // starts everything (tunnels, acquisitions, jobs), so v1 has no `schedule` app and no watcher.
    {
      name: "torrentmate-app",
      script: `${HOME}/deploy/torrentmate-app-venv/bin/personalscraper`,
      args: `web --port 8710 --interface ${HOME}/deploy/torrentmate-app/personalscraper/build_stamp/interface`,
      interpreter: "none",
      cwd: `${HOME}/deploy/torrentmate-app`,
      autorestart: true,
      kill_timeout: 30000,
      env: {
        PYTHONUNBUFFERED: "1",
        PERSONALSCRAPER_ENV: "prod",
        PERSONALSCRAPER_CONFIG: `${HOME}/.torrentmate/config-prod`,
        PERSONALSCRAPER_ENV_FILE: `${HOME}/.torrentmate/.env-prod`,
        // The two apps a restart asked in the interface takes (POST /api/v1/config/restart-web).
        PERSONALSCRAPER_PM2_NAME: "torrentmate-app",
        PERSONALSCRAPER_PM2_SUPERVISOR: "torrentmate-supervisor",
        PERSONALSCRAPER_LANG: "fr",
      },
    },
    {
      name: "torrentmate-supervisor",
      script: `${HOME}/deploy/torrentmate-app-venv/bin/personalscraper`,
      args: "supervise",
      interpreter: "none",
      cwd: `${HOME}/deploy/torrentmate-app`,
      autorestart: true,
      restart_delay: 5000,
      max_restarts: 10,
      kill_timeout: 30000,
      // 78 and treekill: as on the preprod's supervisor, above.
      stop_exit_codes: [78],
      treekill: false,
      env: {
        PYTHONUNBUFFERED: "1",
        PERSONALSCRAPER_ENV: "prod",
        PERSONALSCRAPER_CONFIG: `${HOME}/.torrentmate/config-prod`,
        PERSONALSCRAPER_ENV_FILE: `${HOME}/.torrentmate/.env-prod`,
        PERSONALSCRAPER_LANG: "fr",
      },
    },
  ],
};
