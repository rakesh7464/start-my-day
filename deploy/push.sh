#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# Guard: --delete must never run from the wrong folder.
[ -f "$REPO/today.py" ] || exit 1

rsync -a --delete --exclude .git --exclude __pycache__ --exclude .claude "$REPO/" today-vm:start-my-day/
ssh today-vm 'if systemctl cat today-bot >/dev/null 2>&1; then sudo systemctl restart today-bot; fi'
