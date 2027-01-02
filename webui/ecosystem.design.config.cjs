// PM2 declaration for the design host — tm-design.iznogoudatall.xyz.
//
// It serves the prototype straight out of THIS working tree, deliberately: the
// point of a permanent design host is to show the design as it stands, not a
// snapshot someone has to remember to refresh. A stale reference is worse than
// no reference, because it is trusted.
//
// The consequence is worth knowing: checking this tree out on a branch that
// does not carry the prototype takes the site down to an explanatory 503, and
// coming back puts it up again. The server holds no state of its own.
//
// Port 8712. NEVER 8710 or 8711 — the reverse proxy routes production and
// staging there, and binding one of them would take the real app off the air.

// Dev's supervisor is declared here too, and not in the repository's `ecosystem.config.js`, whose apps never run
// from a development worktree. Each app is started by name, never the file whole:
//   pm2 start webui/ecosystem.design.config.cjs --only torrentmate-supervisor-dev && pm2 save

// HOME is the home folder of whoever runs pm2.
const HOME = require("os").homedir();

module.exports = {
  apps: [
    {
      name: "torrentmate-design",
      script: `${HOME}/dev/PersonalScraper/webui/serve.py`,
      args: "8712",
      interpreter: `${HOME}/.pyenv/versions/3.11.9/bin/python3`,
      cwd: `${HOME}/dev/PersonalScraper/webui`,
      autorestart: true,
      min_uptime: "30s",
      exp_backoff_restart_delay: 200,
      max_restarts: 15,
      max_memory_restart: "256M",
    },

    // ---- DEV's supervisor ----
    // The preprod's, on dev's own overlay, secrets and stores: it admits the queued runs and fires dev's scheduled jobs
    // while `schedules.enabled` of its overlay is true. It runs the served worktree, as `torrentmate-v1-dev` does.
    // 78 = commands/supervise.py LIBRARY_REFUSED_EXIT: a store a restart cannot heal leaves the app stopped.
    // `treekill: false`: a restart signals the supervisor alone, and the next one adopts the run in flight.
    {
      name: "torrentmate-supervisor-dev",
      script: `${HOME}/dev/worktrees/tm-design-venv/bin/personalscraper`,
      args: "supervise",
      interpreter: "none",
      cwd: `${HOME}/dev/worktrees/tm-design-serve`,
      autorestart: true,
      restart_delay: 5000,
      max_restarts: 10,
      kill_timeout: 30000,
      stop_exit_codes: [78],
      treekill: false,
      env: {
        PYTHONUNBUFFERED: "1",
        PERSONALSCRAPER_ENV: "dev",
        PERSONALSCRAPER_CONFIG: `${HOME}/.torrentmate/config-dev`,
        PERSONALSCRAPER_ENV_FILE: `${HOME}/.torrentmate/.env-dev`,
        PERSONALSCRAPER_LANG: "fr",
      },
    },
  ],
};
