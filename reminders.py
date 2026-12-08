"""Reminders you set by message, and nudges before today's calendar events.

  remind me to call dentist at 3pm        remind me in 20 minutes to take the bread out
  /remind tomorrow 9am pay rent           /remind fri 5:30pm call mom

The time can come first or last. A day alone (friday) means 9:00 that morning; a clock time
alone means the next time it is that time. The bot service checks every few seconds and sends
what is due. Anything missed while the bot was down is sent late, and says so.

State is one small file, written privately and replaced whole, so a crash never half-writes it.
"""

import contextlib
import fcntl
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import briefing
import todo_list

OUTPUT_DIR = Path.home() / ".local/share/today"
STORE = OUTPUT_DIR / "reminders.json"
LOCK = OUTPUT_DIR / "reminders.lock"
NUDGE_MINUTES = 15  # how long before an event the heads-up goes out
LATE_MINUTES = 5  # a reminder sent this much after its time says it is late
KEEP_DAYS = 7  # sent reminders stay this long, so their buttons keep working
MAX_OPEN = 50

DAY = r"(?:today|tonight|tomorrow|tmrw|tmr|mon\w*|tue\w*|wed\w*|thu\w*|fri\w*|sat\w*|sun\w*)"
CLOCK = r"(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)|(?:[01]?\d|2[0-3]):[0-5]\d)"
RELATIVE = r"in\s+\d+\s*(?:minutes?|mins?|m|hours?|hrs?|h|days?|d)"
EXPRESSION = rf"(?:{RELATIVE}|(?:{DAY}\s+)?(?:at\s+)?{CLOCK}|(?:on\s+)?{DAY})"
FIRST = re.compile(rf"(?i)^(?:{EXPRESSION})\b\s*(?P<rest>.*)$")
LAST = re.compile(rf"(?i)^(?P<rest>.*?)\s+(?:{EXPRESSION})$")


@contextlib.contextmanager
def locked():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with LOCK.open("w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def load():
    try:
        data = json.loads(STORE.read_text())
    except (OSError, ValueError):
        data = {}
    data.setdefault("items", [])
    data.setdefault("nudged", {})
    data.setdefault("next_id", 1)
    return data


def save(data):
    temp = STORE.with_name(f"{STORE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data))
    temp.chmod(0o600)
    os.replace(temp, STORE)


def moment(words, now):
    """The time a phrase like 'fri 3pm' or 'in 20 min' names, or None."""
    words = words.lower().strip()
    found = re.search(r"in\s+(\d+)\s*([a-z]+)", words)
    if found:
        number, unit = int(found.group(1)), found.group(2)
        step = ("days" if unit[0] == "d" else "hours" if unit[0] == "h" else "minutes")
        return now + timedelta(**{step: number})
    clock = re.search(CLOCK, words)
    day = re.search(DAY, words.replace(clock.group(), " ") if clock else words)
    when = None
    if clock:
        parts = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", clock.group())
        hour, minute, half = int(parts.group(1)), int(parts.group(2) or 0), parts.group(3)
        if minute > 59 or (half and not 1 <= hour <= 12):
            return None
        if half == "pm" and hour < 12:
            hour += 12
        elif half == "am" and hour == 12:
            hour = 0
        if hour > 23:
            return None
        when = (hour, minute)
    elif day and day.group() == "tonight":
        when = (20, 0)
    elif day:
        when = (9, 0)
    if when is None:
        return None
    named = todo_list.when(day.group(), now.date()) if day else None
    if day and named is None:
        return None
    target = datetime.combine(named or now.date(), datetime.min.time()).replace(
        hour=when[0], minute=when[1])
    if target <= now:  # that time has passed: the next one
        target += timedelta(days=7 if named and day.group() not in ("today", "tonight")
                            and todo_list.weekday(day.group()) is not None else 1)
    return target


def parse(words, now=None):
    """(when, what) from 'to call dentist at 3pm' or '3pm call dentist', else raises ValueError."""
    now = now or datetime.now()
    words = " ".join(re.sub(r"^(?i:me\b)\s*", "", " ".join(words.split())).split())
    for pattern in (FIRST, LAST):
        found = pattern.match(words)
        if found:
            expression = words[:len(words) - len(found.group("rest"))] if pattern is FIRST \
                else words[len(found.group("rest")):]
            when = moment(expression, now)
            if when:
                what = re.sub(r"(?i)^to\s+", "", found.group("rest").strip())
                what = re.sub(r"(?i)\s+(?:on|at)$", "", what).strip(" ,.;:-")
                return when, todo_list.clean(what) or "Reminder"
    raise ValueError("I couldn't find a time. Try: /remind 3pm call dentist, or in 20 min …")


def add(words, now=None):
    now = now or datetime.now()
    when, what = parse(words, now)
    with locked():
        data = load()
        if sum(not i["sent"] for i in data["items"]) >= MAX_OPEN:
            raise ValueError("That's a lot of waiting reminders. Cancel a few first.")
        item = {"id": data["next_id"], "at": when.timestamp(), "text": what, "sent": False}
        data["next_id"] += 1
        data["items"].append(item)
        save(data)
    return item


def waiting():
    return sorted((i for i in load()["items"] if not i["sent"]), key=lambda i: i["at"])


def get(reminder_id):
    return next((i for i in load()["items"] if i["id"] == reminder_id), None)


def cancel(reminder_id):
    """Drop a reminder that has not gone out. Returns it, or None."""
    with locked():
        data = load()
        item = next((i for i in data["items"] if i["id"] == reminder_id and not i["sent"]), None)
        if item:
            data["items"].remove(item)
            save(data)
        return item


def snooze(reminder_id, minutes, now=None):
    """A new reminder with the same words, this many minutes from now."""
    old = get(reminder_id)
    if old is None:
        return None
    now = now or datetime.now()
    with locked():
        data = load()
        item = {"id": data["next_id"], "at": (now + timedelta(minutes=minutes)).timestamp(),
                "text": old["text"], "sent": False}
        data["next_id"] += 1
        data["items"].append(item)
        save(data)
    return item


def due(now=None):
    """Reminders whose time has come and that have not gone out, oldest first."""
    now = (now or datetime.now()).timestamp()
    return [i for i in waiting() if i["at"] <= now]


def attempt(reminder_id):
    """Count one failed try to send a reminder; returns how many failed so far."""
    with locked():
        data = load()
        item = next((i for i in data["items"] if i["id"] == reminder_id), None)
        if item is None:
            return 0
        item["tries"] = item.get("tries", 0) + 1
        save(data)
        return item["tries"]


def mark_sent(reminder_id):
    with locked():
        data = load()
        cutoff = time.time() - KEEP_DAYS * 86400
        for item in data["items"]:
            if item["id"] == reminder_id:
                item["sent"] = True
        data["items"] = [i for i in data["items"] if not i["sent"] or i["at"] > cutoff]
        save(data)


def nudges(now=None):
    """[(key, minutes until, label)] for today's events starting within NUDGE_MINUTES."""
    now = now or datetime.now()
    path = briefing.page_path()
    if not path.exists():
        return []
    sent, minutes = load()["nudged"], now.hour * 60 + now.minute
    found = []
    for start, label in briefing.events_today(path.read_text()):
        key = f"{now:%Y-%m-%d} {start} {label}"
        if 0 <= start - minutes <= NUDGE_MINUTES and key not in sent:
            found.append((key, start - minutes, start, label))
    return found


def mark_nudged(key):
    with locked():
        data = load()
        today = key[:10]
        data["nudged"] = {k: v for k, v in data["nudged"].items() if k[:10] == today}
        data["nudged"][key] = True
        save(data)


def clock_text(moment_):
    """'3:00 PM' (or 'Fri 3:00 PM' when not today)."""
    when = datetime.fromtimestamp(moment_) if not isinstance(moment_, datetime) else moment_
    text = f"{when:%-I:%M %p}"
    return text if when.date() == date.today() else f"{when:%a} {text}"
