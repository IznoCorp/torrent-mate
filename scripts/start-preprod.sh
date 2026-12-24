#!/usr/bin/env bash
#
# start-preprod.sh — the PM2 step of a staging deploy (scripts/deploy-staging.sh).
#
# Starts or restarts the preprod's apps of ecosystem.config.js, never one of prod's:
#   - its web always, and at once (the staging UI must come back after a deploy, and it reads the
#     published files at every request);
#   - then the supervisor, between two works, and the step fails unless the new one holds its lease
#     (scripts/supervisor_watch.py);
#   - its watcher daemon (the supervisor, which fires its scheduled jobs) only when the preprod is set
#     up — they act on the torrent client prod shares and write into the preprod's roots. The preconditions are
#     judged by scripts/preprod_preconditions.py with the staging venv's python (the
#     code just installed): the overlay and secrets file exist, the overlay loads in
#     `staging` (its data dir's .tm-environment reads `staging`), every root is marked
#     .tm-preprod-root and mounted. Any missing one is printed and the jobs stay off.
#
# A supervisor stopped on purpose is declared by a marker file, `<the preprod's data dir>/.supervisor-held`,
# put there by the hand that stops it (else the next deploy starts it). The case it was written for: a first
# boot on a new store migration is done with the web ALONE (the runner's restore of a failed migration
# overwrites the store file, which a live supervisor writes). While the marker exists the supervisor is
# neither started nor restarted, the step says so on stderr with the marker's age (a forgotten hold is seen
# at every deploy), and it ends with status 3 (« held »: the web is up, the deploy goes on and excuses the
# supervisor for that run only, deploy-staging.sh). The data dir is the overlay's own
# (`supervisor_watch.py data-dir`). With no marker nothing changes.
#
# PM2 merges an app's file env into its stored env on `--update-env`: a key the file no
# longer sets survives every restart. The staging web once ran with
# PERSONALSCRAPER_WEB_ROLE (read-only); while its stored env still carries it, the web
# is deleted first so it starts from the file's env alone.
#
# Run from the staging clone's root.
#
# Usage:  ./scripts/start-preprod.sh <python>
#   <python>  the staging venv's interpreter.
#   TM_PREPROD_CONFIG / TM_PREPROD_ENV_FILE override the overlay dir and secrets file
#   (defaults: the preprod apps' PERSONALSCRAPER_CONFIG / PERSONALSCRAPER_ENV_FILE).
#   TM_SUPERVISOR_IDLE_WAIT  seconds waited for the work in progress (default 1800).
#   TM_SUPERVISOR_BACK_WAIT  seconds waited for the new supervisor (default 120).
#
# Exit status: 0 done; 1 a step failed; 3 done, the supervisor held by the supervisor-held marker.
#
set -euo pipefail

PYTHON="${1:?usage: start-preprod.sh <python>}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

PREPROD_CONFIG="${TM_PREPROD_CONFIG:-$HOME/.torrentmate/config-staging}"
PREPROD_ENV_FILE="${TM_PREPROD_ENV_FILE:-$HOME/.torrentmate/.env-staging}"
# The preprod's PM2 apps — exactly those of ecosystem.config.js whose env says
# PERSONALSCRAPER_ENV=staging (tests/indexer/test_ecosystem.py holds them equal).
PREPROD_WEB="torrentmate-web-staging"
PREPROD_JOBS="personalscraper-preprod-watch"
# Its presence in the preprod's data dir holds the supervisor (see the header).
HELD_MARKER=".supervisor-held"

# ── The retired read-only role: delete the web while its stored env carries it ──
stored_role="$(pm2 jlist 2>/dev/null | "$PYTHON" -c '
import json, sys
try:
    apps = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
for app in apps:
    if app.get("name") == sys.argv[1]:
        env = app.get("pm2_env") or {}
        if "PERSONALSCRAPER_WEB_ROLE" in (env.get("env") or {}) or "PERSONALSCRAPER_WEB_ROLE" in env:
            print("yes")
' "$PREPROD_WEB" || true)"
if [ "$stored_role" = "yes" ]; then
  printf '→ %s still carries PERSONALSCRAPER_WEB_ROLE in its stored env — deleting it so it starts from ecosystem.config.js alone\n' "$PREPROD_WEB"
  if ! out="$(pm2 delete "$PREPROD_WEB" 2>&1)"; then
    printf '⚠ pm2 delete %s failed — the read-only role may survive this deploy:\n%s\n' "$PREPROD_WEB" "$out" >&2
  fi
fi

# ── The preconditions of the scheduled jobs ────────────────────────────────────
jobs=true
if ! missing="$("$PYTHON" scripts/preprod_preconditions.py "$PREPROD_CONFIG" "$PREPROD_ENV_FILE" 2>&1)"; then
  printf '\n⚠ PREPROD JOBS NOT STARTED — a precondition does not hold:\n%s\n   Only %s is (re)started.\n\n' \
    "$(printf '%s\n' "$missing" | sed 's/^/   - /')" "$PREPROD_WEB" >&2
  jobs=false
fi

# ── The web, at once ───────────────────────────────────────────────────────────
# startOrRestart (not restart): the first staging deploy must START the apps if they
# were never launched; --update-env picks up their env from this clone's file.
failed=false
if ! out="$(pm2 startOrRestart ecosystem.config.js --only "$PREPROD_WEB" --update-env 2>&1)"; then
  printf '⚠ pm2 startOrRestart --only %s failed:\n%s\n' "$PREPROD_WEB" "$out" >&2
  failed=true
fi

# ── The supervisor, between two works ──────────────────────────────────────────
supervisor() {
  PERSONALSCRAPER_ENV=staging PERSONALSCRAPER_CONFIG="$PREPROD_CONFIG" "$PYTHON" scripts/supervisor_watch.py "$@"
}
held=false
if $jobs; then
  # Fail closed: a data dir that does not resolve leaves the marker unreadable, and a supervisor
  # restarted without knowing whether it is held is the very thing the marker prevents.
  # The overlay's loader logs on stdout: the path is the last line `data-dir` prints.
  if ! data_dir="$(supervisor data-dir | tail -n 1)" || [ -z "$data_dir" ]; then
    printf '❌ %s NOT touched — the preprod'\''s data dir cannot be read, so the supervisor-held marker %s cannot be looked for.\n' \
      "$PREPROD_JOBS" "$HELD_MARKER" >&2
    failed=true
  elif [ -e "$data_dir/$HELD_MARKER" ] || [ -L "$data_dir/$HELD_MARKER" ]; then
    # `-L` too: a link to nothing is still a marker someone wrote (`-e` follows the link and says no).
    held=true
    marker="$data_dir/$HELD_MARKER"
    age="$("$PYTHON" -c '
import os, sys, time
seconds = max(0, int(time.time() - os.stat(sys.argv[1]).st_mtime))
days, rest = divmod(seconds, 86400)
hours, rest = divmod(rest, 3600)
print(f"{days} d {hours} h {rest // 60} min")
' "$marker" 2>/dev/null || echo unknown)"
    printf '\n⚠ PREPROD SUPERVISOR HELD: %s is neither started nor restarted.\n   The marker: %s — held for %s (its age, from its mtime)\n   To end the hold (once the web alone is checked):\n     rm %s\n     pm2 startOrRestart ecosystem.config.js --only %s --update-env     (from %s)\n\n' \
      "$PREPROD_JOBS" "$marker" "$age" "$marker" "$PREPROD_JOBS" "$REPO" >&2
  else
    supervisor idle --timeout "${TM_SUPERVISOR_IDLE_WAIT:-1800}" \
      || printf '⚠ a work is still running — restarting anyway: it goes on, and the new supervisor adopts it.\n' >&2
    old_pid="$(supervisor pid "$PREPROD_JOBS" || true)"
    if ! out="$(pm2 startOrRestart ecosystem.config.js --only "$PREPROD_JOBS" --update-env 2>&1)"; then
      printf '⚠ pm2 startOrRestart --only %s failed:\n%s\n' "$PREPROD_JOBS" "$out" >&2
      failed=true
    fi
    if ! supervisor back "$PREPROD_JOBS" --old-pid "$old_pid" --timeout "${TM_SUPERVISOR_BACK_WAIT:-120}"; then
      printf '❌ %s did not come back — check: pm2 logs %s\n' "$PREPROD_JOBS" "$PREPROD_JOBS" >&2
      failed=true
    fi
  fi
fi

$failed && exit 1
$held && exit 3
exit 0
