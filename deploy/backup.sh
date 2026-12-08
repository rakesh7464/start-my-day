#!/usr/bin/env bash
set -euo pipefail
umask 077

# Data folder only. Never copy the config folder: it holds tokens.
DEST="$HOME/Backups/today/$(date +%F)"

fail() {
  osascript -e "display notification \"$1\" with title \"today-backup failed\"" || true
  echo "$(date '+%F %T') backup failed: $1" >&2
  exit 1
}

mkdir -p "$DEST" && chmod 700 "$HOME/Backups/today" || fail "cannot create the backup folder"

for attempt in 1 2 3; do
  code=0
  rsync -a --timeout=60 -e 'ssh -o BatchMode=yes -o ConnectTimeout=15' \
    today-vm:.local/share/today/ "$DEST/" || code=$?
  # 24: a file vanished during the copy, normal for a live folder.
  if [ "$code" -eq 24 ]; then code=0; fi
  if [ "$code" -eq 0 ]; then break; fi
  if [ "$attempt" -lt 3 ]; then sleep 60; fi
done

# After rsync, because -a copies the source folder's mode onto DEST.
chmod 700 "$DEST" || fail "cannot lock down the backup folder"

if [ "$code" -ne 0 ]; then fail "rsync failed 3 times (exit $code)"; fi
if [ ! -s "$DEST/todos.json" ]; then fail "todos.json is missing or empty"; fi

echo "$(date '+%F %T') backup ok: $DEST"
