"""Messages to your phone through the paired Telegram bot. Neither function ever raises."""

import datetime
import json
import os

import actions
import telegram_bot

ALERTS = actions.OUTPUT_DIR / "alerts.json"


def log_failure(problem):
    # only these two are known not to carry the token; other URL errors can quote the address
    note = str(problem) if isinstance(problem, (RuntimeError, SystemExit)) else type(problem).__name__
    try:
        actions.log_run("notify", "schedule", False, note)
    except Exception:
        pass


def send(text, rows=()):
    """Send text to the owner, with buttons if given; True only if it was sent."""
    try:
        owner = telegram_bot.load().get("owner")
        if not owner:
            return False
        telegram_bot.reply(owner, text, rows)
        return True
    except (Exception, SystemExit) as problem:  # token() raises SystemExit
        log_failure(problem)
        return False


def alert(key, text):
    """Send an alert unless this key already went out today; True only if it was sent."""
    try:
        today = datetime.date.today().isoformat()
        try:
            sent = json.loads(ALERTS.read_text())
        except (OSError, ValueError):
            sent = {}
        if not isinstance(sent, dict):
            sent = {}
        if sent.get(key) == today or not send("Start My Day: " + text):
            return False
    except Exception as problem:
        log_failure(problem)
        return False
    try:
        sent[key] = today
        actions.OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = ALERTS.with_name(f"{ALERTS.name}.{os.getpid()}.tmp")
        temp.write_text(json.dumps(sent))
        temp.chmod(0o600)
        os.replace(temp, ALERTS)
    except Exception as problem:
        log_failure(problem)  # it was sent; at worst it repeats
    return True
