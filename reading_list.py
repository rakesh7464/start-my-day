"""Links saved to read later, kept by the app.

Links come from the morning briefing (imported once) or are saved directly (the command line,
Claude through the MCP server, or phone capture). They stay until marked read or removed, and
every change can be undone. Stored as JSON in the data folder.
"""

import contextlib
import fcntl
import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

OUTPUT_DIR = Path.home() / ".local/share/today"
STORE = OUTPUT_DIR / "reading.json"
LOCK = OUTPUT_DIR / "reading.lock"
URL = re.compile(r"https?://[^\s<>\"')\]]+")
KEEP_UNDO = 30
KEEP_READ_DAYS = 30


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
    return {"next": 1, "items": [], "seen": [], "undo": []}


def save(data):
    cutoff = (date.today() - timedelta(days=KEEP_READ_DAYS)).isoformat()
    data["items"] = [i for i in data["items"] if not i["read"] or i["read"] >= cutoff]
    data["undo"] = data["undo"][-KEEP_UNDO:]
    data["seen"] = list(dict.fromkeys(data["seen"]))[-1000:]
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = STORE.with_name(f"{STORE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data))
    temp.chmod(0o600)
    os.replace(temp, STORE)


def host(url):
    return urlsplit(url).netloc.removeprefix("www.")


def split_words(words):
    """'look at this https://x.com/a later' -> ('https://x.com/a', 'look at this later')."""
    found = URL.search(words or "")
    if not found:
        return None, (words or "").strip()
    url = found.group(0).rstrip(".,;:!?")
    end = found.start() + len(url)  # trailing punctuation belongs to the words
    reason = " ".join((words[:found.start()] + " " + words[end:]).split())
    return url, reason


def new_item(data, url, title, reason, source):
    item = {"id": data["next"], "url": url, "title": title or "", "reason": reason or "",
            "added": date.today().isoformat(), "read": None, "from": source}
    data["next"] += 1
    data["items"].append(item)
    data["seen"].append(url)
    return item


def change(what, edit):
    """Make one change with an undo point. Returns what edit returns."""
    with locked():
        data = load()
        before = json.loads(json.dumps(data["items"]))
        result = edit(data)
        data["undo"].append({"at": time.time(), "what": what, "items": before})
        save(data)
    return result


def find(data, item_id):
    return next((item for item in data["items"] if item["id"] == item_id), None)


def add(url, title="", reason="", source="app"):
    """Save one link. Returns the item, or the existing one when it is already saved and unread."""
    if not URL.fullmatch(url or ""):
        raise ValueError("not a web link (it must start with http:// or https://)")
    current = next((i for i in load()["items"] if i["url"] == url and not i["read"]), None)
    if current:
        return current
    return change(f"save {title or host(url)}", lambda data: new_item(data, url, title, reason, source))


def mark_read(item_id, read=True):
    def edit(data):
        item = find(data, item_id)
        if item is None:
            raise KeyError(f"no saved link {item_id}")
        item["read"] = date.today().isoformat() if read else None
        return item
    return change(f"{'read' if read else 'unread'} link {item_id}", edit)


def remove(item_ids):
    item_ids = set(item_ids)

    def edit(data):
        data["items"] = [item for item in data["items"] if item["id"] not in item_ids]
    change(f"remove {len(item_ids)} link{'s' if len(item_ids) > 1 else ''}", edit)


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


def import_links(links):
    """Save briefing links [(title, url)] not seen before. No undo point, like to-do imports."""
    with locked():
        data = load()
        new = [(title, url) for title, url in links if url not in data["seen"]]
        for title, url in new:
            new_item(data, url, title, "", "briefing")
        if new or not STORE.exists():
            save(data)
    return len(new)


def unread():
    """Unread links, newest first."""
    return sorted((i for i in load()["items"] if not i["read"]), key=lambda i: -i["id"])
