"""Your to-do list, kept by the app.

Items you text yourself are imported once from the morning briefing. After that the app owns
them, so edits, ticks, stars and deletes stick. Stored as JSON in the data folder.

Quick-add words, at the end of a to-do:
  fri, friday, today, tomorrow, 12/4, 2026-12-04, next week    due date ("by fri" works too)
  every wed, every day                                        repeats; ticking moves it on
  #home                                                       list, anywhere
  *                                                           star (Top 3), anywhere
"""

import contextlib
import fcntl
import json
import os
import re
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

OUTPUT_DIR = Path.home() / ".local/share/today"
STORE = OUTPUT_DIR / "todos.json"
LOCK = OUTPUT_DIR / "todos.lock"
OLD_ADDED = OUTPUT_DIR / "added.txt"  # stage 2 kept typed to-dos here
OLD_FILES = [OUTPUT_DIR / "done.txt", OUTPUT_DIR / "hidden.txt"]
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
KEEP_UNDO = 30
KEEP_DONE_DAYS = 14


def clean(words):
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", words).split())[:200]


def weekday(word):
    word = word.lower().rstrip(".,")
    if len(word) >= 3:
        for number, name in enumerate(DAYS):
            if name.startswith(word):
                return number
    return None


def next_day(number, after, include=True):
    ahead = (number - after.weekday()) % 7
    return after + timedelta(days=ahead or (0 if include else 7))


def when(word, now):
    """The date a word names, or None."""
    word = word.lower().rstrip(".,")
    if word in ("today", "tonight"):
        return now
    if word in ("tomorrow", "tmr", "tmrw"):
        return now + timedelta(days=1)
    number = weekday(word)
    if number is not None:
        return next_day(number, now)
    try:
        found = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", word)
        if found:
            return date(*map(int, found.groups()))
        found = re.fullmatch(r"(\d{1,2})/(\d{1,2})", word)
        if found:
            day = date(now.year, *map(int, found.groups()))
            return day if day >= now else day.replace(year=now.year + 1)
    except ValueError:
        pass
    return None


def parse(words, now=None):
    """Split quick-add words into text, list, due date, repeat and star."""
    now = now or date.today()
    fields = {"list": None, "due": None, "every": None, "star": False}
    tokens = []
    for token in clean(words).split():
        if re.fullmatch(r"#[\w-]+", token):
            fields["list"] = token[1:].lower()
        elif token in ("*", "★"):
            fields["star"] = True
        else:
            tokens.append(token)
    lower = [token.lower() for token in tokens]
    if len(tokens) > 2 and lower[-2] == "every":
        unit = "day" if lower[-1] in ("day", "daily") else weekday(lower[-1])
        if unit is not None:
            fields["every"] = "day" if unit == "day" else DAYS[unit][:3]
            fields["due"] = (now if unit == "day" else next_day(unit, now)).isoformat()
            tokens = tokens[:-2]
    elif len(tokens) > 2 and lower[-2:] == ["next", "week"]:
        fields["due"] = next_day(0, now, include=False).isoformat()
        tokens = tokens[:-2]
    elif len(tokens) > 1 and when(tokens[-1], now):
        fields["due"] = when(tokens[-1], now).isoformat()
        tokens = tokens[:-1]
    if fields["due"] and len(tokens) > 1 and tokens[-1].lower() in ("by", "on", "before", "due"):
        tokens = tokens[:-1]
    fields["text"] = " ".join(tokens)
    return fields


def as_text(item):
    """An item as quick-add words, for editing in the prompt."""
    words = [item["text"]]
    if item["list"]:
        words.append(f"#{item['list']}")
    if item["every"]:
        words.append(f"every {item['every']}")
    elif item["due"]:
        words.append(item["due"])
    if item["star"]:
        words.append("*")
    return " ".join(words)


@contextlib.contextmanager
def locked():
    """Held from load to save, so two processes never lose each other's change. Not re-entrant."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with LOCK.open("w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def load():
    if STORE.exists():
        return json.loads(STORE.read_text())
    return migrate()


def migrate():
    """Start from the files stage 2 used, so nothing typed or finished is lost."""
    data = {"next": 1, "items": [], "seen": [], "undo": []}
    for path in OLD_FILES:
        if path.exists():
            data["seen"] += [line.split("\t", 1)[1] for line in path.read_text().splitlines()
                             if "\t" in line]
    if OLD_ADDED.exists():
        for line in OLD_ADDED.read_text().splitlines():
            if "\t" in line and line.split("\t", 1)[1] not in data["seen"]:
                new_item(data, parse(line.split("\t", 1)[1]), "app")
    return data


def save(data):
    cutoff = (date.today() - timedelta(days=KEEP_DONE_DAYS)).isoformat()
    data["items"] = [i for i in data["items"] if not i["done"] or i["done"] >= cutoff]
    data["undo"] = data["undo"][-KEEP_UNDO:]
    data["seen"] = list(dict.fromkeys(data["seen"]))[-500:]
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = STORE.with_name(f"{STORE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data))
    temp.chmod(0o600)
    os.replace(temp, STORE)


def new_item(data, fields, source, wait=False, raw=None):
    item = {"id": data["next"], "text": fields["text"], "list": fields["list"],
            "due": fields["due"], "every": fields["every"], "star": fields["star"],
            "wait": wait, "snooze": None, "added": date.today().isoformat(), "done": None,
            "from": source}
    data["next"] += 1
    data["items"].append(item)
    data["seen"] += [fields["text"]] + ([raw] if raw else [])
    return item


def find(data, item_id):
    return next(item for item in data["items"] if item["id"] == item_id)


def change(what, edit):
    """Make one change with an undo point. Returns what edit returns."""
    with locked():
        data = load()
        before = json.loads(json.dumps(data["items"]))
        result = edit(data)
        data["undo"].append({"at": time.time(), "what": what, "items": before})
        save(data)
    return result


def add(words, wait=False):
    """Add one or several to-dos (split by ;). Returns the new items."""
    parts = [part for part in (clean(p) for p in words.split(";")) if parse(part)["text"]]
    if not parts:
        return []
    what = f"add {parse(parts[0])['text']}" if len(parts) == 1 else f"add {len(parts)} to-dos"
    return change(what, lambda data: [new_item(data, parse(p), "app", wait) for p in parts])


def update(item_id, words):
    fields = parse(words)
    if not fields["text"]:
        return None

    def edit(data):
        item = find(data, item_id)
        item.update(fields)
        item["snooze"] = None
        return item
    return change(f"edit {fields['text']}", edit)


def tick(item_id):
    """Tick or untick. A repeating item moves to its next date instead."""
    def edit(data):
        item = find(data, item_id)
        today = date.today()
        if item["done"]:
            item["done"] = None
        elif item["every"]:
            after = max(today, date.fromisoformat(item["due"] or today.isoformat()))
            following = (after + timedelta(days=1) if item["every"] == "day"
                         else next_day(weekday(item["every"]), after, include=False))
            item["due"], item["snooze"] = following.isoformat(), None
        else:
            item["done"] = today.isoformat()
        return item
    item = find(load(), item_id)
    return change(f"{'untick' if item['done'] else 'tick'} {item['text']}", edit)


def star(item_id):
    def edit(data):
        item = find(data, item_id)
        item["star"] = not item["star"]
        return item
    return change(f"star {find(load(), item_id)['text']}", edit)


def snooze(item_id, days=None):
    """Hide until tomorrow, or until next Monday when days is None."""
    today = date.today()
    until = today + timedelta(days=days) if days else next_day(0, today, include=False)

    def edit(data):
        item = find(data, item_id)
        item["snooze"] = until.isoformat()
        return item
    change(f"snooze {find(load(), item_id)['text']}", edit)
    return until


def remove(item_ids):
    item_ids = set(item_ids)

    def edit(data):
        data["items"] = [item for item in data["items"] if item["id"] not in item_ids]
    change(f"delete {len(item_ids)} to-do{'s' if len(item_ids) > 1 else ''}", edit)


def last_undo():
    """(time, description) of the newest change, or None."""
    steps = load()["undo"]
    return (steps[-1]["at"], steps[-1]["what"]) if steps else None


def undo():
    with locked():
        data = load()
        if not data["undo"]:
            return None
        step = data["undo"].pop()
        data["items"] = step["items"]
        save(data)
    return step["what"]


def import_texts(texts):
    """Add briefing to-dos not seen before. No undo point: undoing would only re-import them."""
    with locked():
        data = load()
        new = [clean(text) for text in texts if clean(text) and clean(text) not in data["seen"]]
        for text in new:
            new_item(data, parse(text), "text", raw=text)
        if new or not STORE.exists():
            save(data)
    return len(new)


def view(only=None):
    """Return (sections as [(title, items)], counts) for the open list."""
    data, today = load(), date.today().isoformat()
    groups = {name: [] for name in ("Top 3", "Overdue", "Today", "Upcoming", "Anytime",
                                    "Waiting on", "Done today")}
    snoozed = 0
    for item in data["items"]:
        if only and item["list"] != only:
            continue
        if item["done"]:
            if item["done"] == today:
                groups["Done today"].append(item)
        elif item["snooze"] and item["snooze"] > today:
            snoozed += 1
        elif item["wait"]:
            groups["Waiting on"].append(item)
        elif item["star"]:
            groups["Top 3"].append(item)
        elif not item["due"]:
            groups["Anytime"].append(item)
        elif item["due"] < today:
            groups["Overdue"].append(item)
        else:
            groups["Today" if item["due"] == today else "Upcoming"].append(item)
    for name in ("Top 3", "Overdue", "Upcoming"):
        groups[name].sort(key=lambda item: item["due"] or "9999")
    open_items = [i for i in data["items"] if not i["done"] and not i["wait"]]
    counts = {
        "open": sum(len(groups[n]) for n in ("Top 3", "Overdue", "Today", "Upcoming", "Anytime")),
        "overdue": sum(bool(i["due"] and i["due"] < today) for i in open_items),
        "today": sum(i["due"] == today for i in open_items),
        "snoozed": snoozed,
        "lists": Counter(i["list"] for i in open_items if i["list"]),
    }
    return [(name, items) for name, items in groups.items() if items], counts


def briefing_notes():
    """Lines for the morning briefing, so Claude weighs these and does not list them again."""
    items = load()["items"]
    return ([f"app to-do: {i['text']}" for i in items if not i["done"]]
            + [f"done: {i['text']}" for i in items if i["done"]])
