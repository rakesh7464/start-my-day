"""A spool folder for texts that arrive from outside (for example a phone Shortcut).

The web endpoint (shortcut_server.py) only drops a file here. The Telegram bot, which owns the
chat state, picks the files up and sends you the checklist. So two programs never write the
same state file. Each file is one text, written privately and moved into place whole.
"""

import os
import secrets
import time
from pathlib import Path

import actions

DIR = actions.OUTPUT_DIR / "inbox"
MAX_WAITING = 30
MAX_BYTES = 20_000
STALE_SECONDS = 2 * 86400  # a text the bot could never deliver is dropped after this


def queue(text):
    """Put one text in the spool. Raises ValueError when it is empty or the spool is full."""
    text = (text or "").strip()
    if not text:
        raise ValueError("empty")
    DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    if len(waiting()) >= MAX_WAITING:
        raise ValueError("full")
    name = f"{time.time_ns()}-{secrets.token_hex(3)}"
    temp = DIR / f".{name}.tmp"
    temp.write_text(text[:MAX_BYTES])
    temp.chmod(0o600)
    os.replace(temp, DIR / f"{name}.txt")
    return name


def waiting():
    """Files waiting to be delivered, oldest first. Very old ones are dropped."""
    if not DIR.is_dir():
        return []
    found = []
    for path in sorted(DIR.glob("*.txt")):
        if time.time() - path.stat().st_mtime > STALE_SECONDS:
            path.unlink(missing_ok=True)
        else:
            found.append(path)
    return found


def read(path):
    try:
        return path.read_text()
    except OSError:
        return ""


def done(path):
    path.unlink(missing_ok=True)
