#!/bin/bash
# tm-data-snapshot.sh — one consistent snapshot of TorrentMate's data, checked, kept in rotation.
#
# Run every day by a LaunchAgent, from a COPY of this file (docs/reference/operations.md, « The backups »), and by hand:
#   tm-data-snapshot.sh                 a snapshot in the rotation (14 dailies, 8 weeklies)
#   tm-data-snapshot.sh --label NAME    a snapshot kept for good in labeled/ (« before-switchover »), never pruned
#   tm-data-snapshot.sh --secrets       also write the encrypted archive of the secrets now
#
# WHAT IS SAVED
#   v1: production's data folder (paths.data_dir of config-prod). Its three stores are REQUIRED: library.db, acquire.db,
#       app.db. The previous version: library.db and acquire.db of its own folder, required while TM_V0_DATA names one;
#       TM_V0_DATA=none once that version is given up. Of each: every other *.db, the small top-level *.json state
#       files, .tm-environment.
#   staging: the preprod's folder (TM_STAGING_DATA), its content going to production at the switchover. Its three stores
#       are wanted, library-staging.db, acquire-staging.db, app-staging.db; its dated copies (*.before-*) are left out.
#       It is taken whole or not at all, once production's part is good: when it fails, the snapshot is kept WITHOUT it
#       and an alert says so. Its folder gone, or TM_STAGING_DATA=none: said in the log, no alert.
#   This script NEVER writes in a data folder: it only reads them.
#   Left out: *.bak, *.pre-*, -wal, -shm, *.lock, logs, and the *.key files (the secrets archive takes them).
#
# HOW: each SQLite store is copied with the backup API (sqlite3 .backup, source opened read-only) into a temporary
#   folder, switched to journal_mode=DELETE (one self-contained file), checked with PRAGMA integrity_check, its
#   user_version compared with the source's, its rows counted table by table ON THE COPY. A snapshot is one file,
#   daily/tm-data-<YYYYMMDD-HHMMSS>.tar.gz, holding v0/ v1/ staging/ and manifest.json (sha256, size, user_version, integrity,
#   row counts). One file a snapshot on purpose: a mirror that counts deleted files sees one a day.
#   A snapshot whose v0 or v1 fails any of this is NOT rotated in; the previous ones stay; an alert goes out.
#   INDEX.tsv lists every snapshot with the sha256 of its archive.
#
# SECRETS: tm_secrets_backup.py, expected beside this file, encrypts them to the operator's public certificate: with each
#   new weekly, with --secrets, and when no archive exists yet. No certificate: said in the log, no archive.
#
# THE TORRENT CLIENT'S STATE: what it needs to seed again (TM_CLIENT_STATE, its BT_backup folder), encrypted by the same
#   script to the same certificate, every night, 14 kept in client/. It holds private announce addresses: never in the
#   plain snapshot, and nothing of it is named here. Read only, the client running. No folder, or no certificate: said
#   in the log, no alert. A folder that no longer holds a torrent is an alert, and the earlier archives stay.
#
# RESTORE: tm_snapshot_check.py ARCHIVE proves that a snapshot restores. By hand, on any computer:
#   tar -xzf tm-data-<stamp>.tar.gz ; sqlite3 -readonly tm-data-<stamp>/v1/library.db 'PRAGMA integrity_check'
#
# ALERTS: a log line ALERT, a file on the Desktop (removed by the next clean run), a macOS notification, a message
#   through bugs-bot. Every variable written ${X:-…} can be set in the environment: the tests do, the LaunchAgent sets
#   TM_V0_DATA alone, when the time comes.

set -uo pipefail
umask 077
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"   # system tools first; timeout comes from Homebrew
export LC_ALL=en_US.UTF-8
export COPYFILE_DISABLE=1                                       # no ._ AppleDouble files in the tars

TM_ROOT="${TM_ROOT:-$HOME/.torrentmate}"
V0_DATA="${TM_V0_DATA:-$HOME/dev/PersonalScraper/.data}"         # the previous version's; « none » once given up
V1_DATA="${TM_V1_DATA:-$TM_ROOT/data}"                           # paths.data_dir of config-prod
STAGING_DATA="${TM_STAGING_DATA:-$TM_ROOT/data-staging}"           # paths.data_dir of config-staging; « none » to leave it out
BACKUP_DIR="${TM_BACKUP_DIR:-$TM_ROOT/backups}"
STATE_DIR="${TM_STATE_DIR:-$HOME/.local/state/tm-data-snapshot}"  # temp work and lock, on the internal APFS
RECIPIENT="${TM_RECIPIENT:-$BACKUP_DIR/backup-recipient.pem}"
LOG="${TM_LOG:-$HOME/Library/Logs/tm-data-snapshot.log}"
ALERT_FILE="${TM_ALERT_FILE:-$HOME/Desktop/ALERTE-TM-SNAPSHOT.txt}"
ALERT_TELEGRAM="${TM_ALERT_TELEGRAM:-1}"
NOTIFIER="${TM_NOTIFIER:-notify_macos}"
BUGSBOT="${TM_BUGSBOT:-$HOME/.local/bin/bugs-bot}"
LABEL_PREFIX="${TM_ALERT_LABEL:-}"                               # bench: "TEST — " in front of the messages
SQLITE="${TM_SQLITE:-/usr/bin/sqlite3}"
SECRETS_SCRIPT="${TM_SECRETS_SCRIPT:-$(cd "$(dirname "$0")" && pwd)/tm_secrets_backup.py}"
SECRETS_HOME="${TM_SECRETS_HOME:-$HOME}"
CLIENT_STATE="${TM_CLIENT_STATE:-$HOME/Library/Application Support/qBittorrent/BT_backup}"
PYTHON="${TM_PYTHON:-python3}"
KEEP_DAILY=14
KEEP_WEEKLY=8
KEEP_SECRETS=8
KEEP_CLIENT=14
MIN_FREE_KB=$((5 * 1024 * 1024))                                 # 5 GiB free on the snapshot volume or no snapshot
STAMP="${TM_STAMP:-$(date '+%Y%m%d-%H%M%S')}"

LABEL=""
FORCE_SECRETS=0
ALERTS=()
WORK=""

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }
alert() { ALERTS+=("$*"); log "ALERT $*"; }

notify_macos() {
  local m=${1//\"/\'}
  osascript -e "display notification \"$m\" with title \"TorrentMate snapshot\"" >/dev/null 2>&1
}

jesc() { sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
sha256_of() { shasum -a 256 "$1" | cut -d' ' -f1; }
size_of() { wc -c < "$1" | tr -d ' '; }
# iso_week STAMP : its ISO year and week, by macOS's date or by GNU's
iso_week() { date -j -f '%Y%m%d-%H%M%S' "$1" '+%G-W%V' 2>/dev/null || date -d "${1%-*}" '+%G-W%V'; }

# skipped TAG/NAME : 0 when the name is a copy, a WAL file or a lock that is never saved
skipped() {
  case "$1" in
    staging/*.before-*) return 0 ;;
    *.bak|*.bak-*|*.pre-*|*.legacy-bak|*-wal|*-shm|*.lock|*.tmp|*.log) return 0 ;;
  esac
  return 1
}

cleanup() {
  case "$WORK" in "$STATE_DIR"/work-*) [ -d "$WORK" ] && rm -rf "$WORK" ;; esac
  rm -rf "$STATE_DIR/lock"
}

finish() {
  local rc=0 m
  if [ ${#ALERTS[@]} -gt 0 ]; then
    rc=1
    {
      echo "TorrentMate data snapshot of $STAMP: ${#ALERTS[@]} alert(s)"
      printf -- '- %s\n' "${ALERTS[@]}"
      echo "Log: $LOG"
    } > "$ALERT_FILE"
    m="$LABEL_PREFIX${#ALERTS[@]} alert(s): ${ALERTS[0]}"
    "$NOTIFIER" "$m"
    if [ "$ALERT_TELEGRAM" = 1 ]; then
      # bugs-bot wants Python 3.10 or more; the system python3 first in PATH is 3.9
      if BUGS_BOT_PYTHON=/opt/homebrew/bin/python3 timeout 120 "$BUGSBOT" post --project torrentmate \
        "${LABEL_PREFIX}TorrentMate data snapshot $STAMP: $(printf '%s\n' "${ALERTS[@]}" | sed 's/^/- /')
Detail: $ALERT_FILE" >> "$STATE_DIR/telegram.txt" 2>&1; then log "Telegram: alert sent"
      else log "Telegram: send failed (rc $?, $STATE_DIR/telegram.txt)"; fi
    fi
    log "SUMMARY alert (${#ALERTS[@]}): $(printf '%s ; ' "${ALERTS[@]}")"
  else
    rm -f "$ALERT_FILE"
    log "SUMMARY ok"
  fi
  log "=== end $STAMP"
  cleanup
  exit $rc
}

# readable STORE : how to open it read-only without writing beside it. A store in WAL mode whose last process closed it
#   has no -wal any more, and sqlite then refuses a read-only open (it would have to create one): its file alone is the
#   whole store, opened as immutable. That is the state of every store once the apps are stopped.
readable() {
  if [ -e "$1-wal" ]; then printf '%s' "$1"
  else printf 'file:%s?immutable=1' "$(printf '%s' "$1" | sed 's/%/%25/g; s/?/%3f/g; s/#/%23/g')"; fi
}

# copy_once SRC DST : one copy by the backup API ; fails when a writer opened a store read as immutable
copy_once() {
  local from; from=$(readable "$1")
  rm -f "$2"
  timeout 900 "$SQLITE" -readonly "$from" ".timeout 30000" ".backup '$2'" >> "$LOG" 2>&1 || return 1
  [ "$from" = "$1" ] || [ ! -e "$1-wal" ]
}

# copy_store SRC DST : consistent copy of one SQLite store, verified; sets STORE_JSON (manifest entry) ; 0 = good
copy_store() {
  local src=$1 dst=$2 rel=$3 uv_src uv_dst ic t n tables_json="" sep=""
  copy_once "$src" "$dst" || copy_once "$src" "$dst" \
    || { alert "$rel: sqlite .backup failed"; return 1; }
  "$SQLITE" "$dst" "PRAGMA journal_mode=DELETE;" >/dev/null 2>&1 || { alert "$rel: journal_mode on the copy failed"; return 1; }
  rm -f "$dst-wal" "$dst-shm"   # the copy is closed and in DELETE mode: only a stale -shm of the WAL phase can be left
  ic=$("$SQLITE" -readonly "$dst" "PRAGMA integrity_check;" 2>&1)
  [ "$ic" = "ok" ] || { alert "$rel: integrity_check of the copy is not ok (first line: $(printf '%s' "$ic" | head -1 | cut -c1-120))"; return 1; }
  uv_dst=$("$SQLITE" -readonly "$dst" "PRAGMA user_version;" 2>&1)
  uv_src=$("$SQLITE" -readonly "$(readable "$src")" "PRAGMA user_version;" 2>&1)
  if [ "$uv_src" != "$uv_dst" ]; then
    sleep 5; uv_src=$("$SQLITE" -readonly "$(readable "$src")" "PRAGMA user_version;" 2>&1)   # a migration between the copy and the read?
    [ "$uv_src" = "$uv_dst" ] || { alert "$rel: user_version differs (source $uv_src, copy $uv_dst)"; return 1; }
  fi
  while IFS= read -r t; do
    [ -n "$t" ] || continue
    n=$("$SQLITE" -readonly "$dst" "SELECT count(*) FROM \"${t//\"/\"\"}\";" 2>/dev/null) || n=""
    if ! [[ $n =~ ^[0-9]+$ ]]; then
      alert "$rel: row count of table $t failed (snapshot kept)"; n='"error"'
    fi
    tables_json="$tables_json$sep\"$(printf '%s' "$t" | jesc)\": $n"; sep=", "
  done < <("$SQLITE" -readonly "$dst" "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;")
  STORE_JSON="{\"path\": \"$rel\", \"kind\": \"sqlite\", \"size\": $(size_of "$dst"), \"sha256\": \"$(sha256_of "$dst")\", \"user_version\": $uv_dst, \"integrity_check\": \"ok\", \"tables\": {$tables_json}}"
  return 0
}

# copy_file SRC DST REL : plain copy of a small state file, verified against the source (retried once if it moved)
copy_file() {
  local src=$1 dst=$2 rel=$3
  cp -p "$src" "$dst" 2>>"$LOG" || { alert "$rel: copy failed"; return 1; }
  if ! cmp -s "$src" "$dst"; then
    sleep 2; cp -p "$src" "$dst" 2>>"$LOG" && cmp -s "$src" "$dst" || { alert "$rel: changed while being copied"; return 1; }
  fi
  STORE_JSON="{\"path\": \"$rel\", \"kind\": \"file\", \"size\": $(size_of "$dst"), \"sha256\": \"$(sha256_of "$dst")\"}"
}

# snap_folder TAG DIR REQUIRED... : every store and state file of DIR, into $SNAP/TAG ; sets FAILED=1 on a store failure
snap_folder() {
  local tag=$1 dir=$2 f name req; shift 2
  if [ ! -d "$dir" ]; then alert "$tag: data folder missing ($dir)"; FAILED=1; return; fi
  mkdir -p "$SNAP/$tag"
  for req in "$@"; do
    [ -f "$dir/$req" ] || { alert "$tag: required store $req missing in $dir"; FAILED=1; }
  done
  shopt -s nullglob dotglob
  for f in "$dir"/*.db; do
    [ -f "$f" ] || continue
    name=${f##*/}; skipped "$tag/$name" && continue
    if copy_store "$f" "$SNAP/$tag/$name" "$tag/$name"; then ENTRIES+=("$STORE_JSON"); else FAILED=1; fi
  done
  for f in "$dir"/*.json "$dir"/.tm-environment; do
    [ -f "$f" ] || continue
    name=${f##*/}; skipped "$tag/$name" && continue
    if copy_file "$f" "$SNAP/$tag/$name" "$tag/$name"; then ENTRIES+=("$STORE_JSON"); fi
  done
  shopt -u nullglob dotglob
}

# snap_staging : the preprod's folder, whole or not at all; production's snapshot never waits on it
snap_staging() {
  local held=${#ENTRIES[@]}
  if [ "$STAGING_DATA" = none ]; then log "staging: left out (TM_STAGING_DATA=none)"; return; fi
  if [ ! -d "$STAGING_DATA" ]; then log "staging: SKIPPED — no data folder at $STAGING_DATA"; return; fi
  snap_folder staging "$STAGING_DATA" library-staging.db acquire-staging.db app-staging.db
  [ "$FAILED" = 1 ] || return
  FAILED=0
  ENTRIES=("${ENTRIES[@]:0:$held}")
  rm -rf "$SNAP/staging"
  alert "the PREPROD is not in this snapshot (a store failed its copy or its checks); production's part is good"
}

# prune DIR KEEP : keep the KEEP newest files of DIR (names sort by date, newest last)
prune() {
  local dir=$1 keep=$2 f
  [ -d "$dir" ] || return 0
  ls -1 "$dir" | grep -v '^\.' | sort | awk -v keep="$keep" '{ name[NR] = $0 } END { for (i = 1; i <= NR - keep; i++) print name[i] }' |
    while IFS= read -r f; do
      rm -f -- "$dir/$f" && log "pruned ${dir##*/}/$f"
    done
}

index_add() {  # REL : append the file to INDEX.tsv
  printf '%s\t%s\t%s\t%s\n' "$STAMP" "$1" "$(size_of "$BACKUP_DIR/$1")" "$(sha256_of "$BACKUP_DIR/$1")" >> "$BACKUP_DIR/INDEX.tsv"
}

index_clean() {  # drop the lines whose file was pruned
  local tmp="$WORK/INDEX.tsv" s r z h
  [ -f "$BACKUP_DIR/INDEX.tsv" ] || return 0
  while IFS=$'\t' read -r s r z h; do
    [ -f "$BACKUP_DIR/$r" ] && printf '%s\t%s\t%s\t%s\n' "$s" "$r" "$z" "$h"
  done < "$BACKUP_DIR/INDEX.tsv" > "$tmp"
  mv "$tmp" "$BACKUP_DIR/INDEX.tsv"
}

do_secrets() {  # one encrypted archive, by tm_secrets_backup.py: nothing plain is ever written
  local said
  if [ ! -f "$RECIPIENT" ]; then
    log "secrets: SKIPPED — no public certificate at $RECIPIENT (the operator installs it: docs/reference/operations.md)"
    return
  fi
  if said=$("$PYTHON" "$SECRETS_SCRIPT" --home "$SECRETS_HOME" backup --recipient "$RECIPIENT" \
      --out "$BACKUP_DIR/secrets" --stamp "$STAMP" 2>&1); then
    index_add "secrets/tm-secrets-$STAMP.tar.gz.cms"
    log "secrets: archive ${said##*/}"
    prune "$BACKUP_DIR/secrets" "$KEEP_SECRETS"
  else
    alert "secrets: no archive — $(printf '%s' "$said" | tail -1)"
  fi
}

do_client() {  # one encrypted archive of the torrent client's state; its counts alone are said
  local said rc name
  if [ ! -d "$CLIENT_STATE" ]; then log "client: SKIPPED — no torrent client's state at $CLIENT_STATE"; return; fi
  if [ ! -f "$RECIPIENT" ]; then log "client: SKIPPED — no public certificate at $RECIPIENT"; return; fi
  said=$("$PYTHON" "$SECRETS_SCRIPT" --home "$SECRETS_HOME" client-backup --folder "$CLIENT_STATE" \
      --recipient "$RECIPIENT" --out "$BACKUP_DIR/client" --stamp "$STAMP" 2>&1); rc=$?
  said=$(printf '%s' "$said" | tail -1)
  if [ $rc -ne 0 ] && [ $rc -ne 3 ]; then alert "client: no archive — $said"; return; fi
  name=${said%% *}
  index_add "client/$name"
  log "client: archive $said"
  [ $rc -eq 0 ] || alert "client: archive written, but incomplete — $said"
  prune "$BACKUP_DIR/client" "$KEEP_CLIENT"
}

main() {
  local opt snapname arc sha size week manifest count created new_weekly=0 free
  while [ $# -gt 0 ]; do
    case "$1" in
      --label) LABEL=${2:-}; [[ $LABEL =~ ^[A-Za-z0-9._-]+$ ]] || { echo "bad --label" >&2; exit 2; }; shift 2 ;;
      --secrets) FORCE_SECRETS=1; shift ;;
      *) echo "usage: $0 [--label NAME] [--secrets]" >&2; exit 2 ;;
    esac
  done
  mkdir -p "$STATE_DIR" "$(dirname "$LOG")"
  chmod 700 "$STATE_DIR"
  if ! mkdir "$STATE_DIR/lock" 2>/dev/null; then
    opt=$(cat "$STATE_DIR/lock/pid" 2>/dev/null)
    if [ -n "$opt" ] && kill -0 "$opt" 2>/dev/null; then log "snapshot already running (PID $opt), nothing started"; exit 0; fi
    log "lock of a dead run (PID ${opt:-?}) taken over"
  fi
  echo $$ > "$STATE_DIR/lock/pid"
  trap 'alert "interrupted by a signal"; finish' TERM INT HUP
  log "=== start $STAMP${LABEL:+ (label $LABEL)}"
  WORK="$STATE_DIR/work-$STAMP-$$"
  rm -rf "$WORK"; mkdir -p "$WORK"
  mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/weekly" "$BACKUP_DIR/labeled" "$BACKUP_DIR/secrets"
  chmod 700 "$BACKUP_DIR"

  free=$(df -k "$STATE_DIR" | awk 'NR==2 {print $4}')
  if [ "${free:-0}" -lt "$MIN_FREE_KB" ]; then alert "less than 5 GiB free on the snapshot volume, no snapshot"; finish; fi

  do_client   # first: a store that fails ends the run

  snapname="tm-data-$STAMP${LABEL:+-$LABEL}"
  SNAP="$WORK/$snapname"; mkdir -p "$SNAP"
  ENTRIES=(); FAILED=0
  [ "$V0_DATA" = none ] || snap_folder v0 "$V0_DATA" library.db acquire.db
  snap_folder v1 "$V1_DATA" library.db acquire.db app.db

  if [ "$FAILED" = 1 ] || [ ${#ENTRIES[@]} -eq 0 ]; then
    [ ${#ENTRIES[@]} -eq 0 ] && alert "nothing to snapshot"
    alert "snapshot NOT rotated in (a store of v0 or v1 failed its copy or its checks); the previous snapshots are untouched"
    finish
  fi
  snap_staging

  created=$(date '+%Y-%m-%dT%H:%M:%S%z')
  manifest="$SNAP/manifest.json"
  {
    printf '{\n  "created": "%s",\n  "stamp": "%s",\n  "label": "%s",\n  "files": [\n' "$created" "$STAMP" "$LABEL"
    count=0
    for opt in "${ENTRIES[@]}"; do
      count=$((count + 1))
      printf '    %s' "$opt"; [ $count -lt ${#ENTRIES[@]} ] && printf ','; printf '\n'
    done
    printf '  ]\n}\n'
  } > "$manifest"

  arc="$WORK/$snapname.tar.gz"
  tar -C "$WORK" -czf "$arc" "$snapname" 2>>"$LOG" && [ -s "$arc" ] && tar -tzf "$arc" >/dev/null 2>>"$LOG" \
    || { alert "archive of the snapshot failed"; finish; }

  if [ -n "$LABEL" ]; then
    mv "$arc" "$BACKUP_DIR/labeled/$snapname.tar.gz" && index_add "labeled/$snapname.tar.gz"
    log "snapshot labeled/$snapname.tar.gz written ($(size_of "$BACKUP_DIR/labeled/$snapname.tar.gz") bytes, ${#ENTRIES[@]} files)"
  else
    mv "$arc" "$BACKUP_DIR/daily/$snapname.tar.gz" && index_add "daily/$snapname.tar.gz"
    log "snapshot daily/$snapname.tar.gz written ($(size_of "$BACKUP_DIR/daily/$snapname.tar.gz") bytes, ${#ENTRIES[@]} files)"
    week=$(iso_week "$STAMP")
    if ! compgen -G "$BACKUP_DIR/weekly/tm-data-$week-*" >/dev/null; then
      cp "$BACKUP_DIR/daily/$snapname.tar.gz" "$BACKUP_DIR/weekly/tm-data-$week-$STAMP.tar.gz" \
        && index_add "weekly/tm-data-$week-$STAMP.tar.gz" && new_weekly=1 \
        && log "weekly weekly/tm-data-$week-$STAMP.tar.gz written"
    fi
    prune "$BACKUP_DIR/daily" "$KEEP_DAILY"
    prune "$BACKUP_DIR/weekly" "$KEEP_WEEKLY"
  fi

  if [ "$FORCE_SECRETS" = 1 ] || [ "$new_weekly" = 1 ] || ! compgen -G "$BACKUP_DIR/secrets/tm-secrets-*" >/dev/null; then
    do_secrets
  fi
  index_clean
  finish
}

main "$@"
