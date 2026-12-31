"""Everything Start My Day can do, as named actions that any door can call.

Doors are the ways in: the app screen, the command line, Claude through the MCP server, the
in-app chat, schedules and phone capture. Each action has a risk level, and each door may only
run actions up to its own level:

  read         look only: to-dos, reading list, today's summary, weather, Hacker News,
               news sites, the Timberwolves and NBA news
  undoable     changes that undo reverses: add or tick a to-do, save a link
  destructive  trashing email: only from the app screen, after its confirmation dialog, or from
               the phone's own "Yes, trash it" tap (door "confirmed", that one action only)

Every run is written to runs.jsonl, so schedules and Claude leave a trail.

Command line:  python3 actions.py list
               python3 actions.py add_todo words="call dentist fri"
"""

import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import briefing
import cleanup
import feeds
import mail
import reading_list
import reminders
import todo_list

OUTPUT_DIR = Path.home() / ".local/share/today"
RUNS = OUTPUT_DIR / "runs.jsonl"
KEEP_RUNS = 500

READ, UNDOABLE, DESTRUCTIVE = "read", "undoable", "destructive"
LEVEL = {READ: 0, UNDOABLE: 1, DESTRUCTIVE: 2}
DOORS = {"app": DESTRUCTIVE, "cli": UNDOABLE, "mcp": UNDOABLE, "schedule": UNDOABLE,
         "capture": UNDOABLE, "chat": READ, "confirmed": DESTRUCTIVE}
ONLY = {"confirmed": {"trash_one_email"}}  # a door that may run just these, whatever its level


class Refused(Exception):
    """The door may not run this action, or the inputs are wrong."""


ACTIONS = {}


def action(risk, summary, **params):
    """Register a function as an action. params: name=(type, required, description)."""
    def register(function):
        ACTIONS[function.__name__] = {"name": function.__name__, "risk": risk,
                                      "summary": summary, "params": params, "run": function}
        return function
    return register


def check_inputs(spec, inputs):
    unknown = set(inputs) - set(spec["params"])
    if unknown:
        raise Refused(f"{spec['name']} does not take {', '.join(sorted(unknown))}")
    clean = {}
    for name, (kind, required, _) in spec["params"].items():
        if inputs.get(name) in (None, ""):
            if required:
                raise Refused(f"{spec['name']} needs {name}")
            continue
        value = inputs[name]
        try:
            clean[name] = kind(value) if kind is not list else list(value)
        except (TypeError, ValueError):
            raise Refused(f"{name} must be {kind.__name__}") from None
    return clean


def allowed(door):
    """Actions this door may run."""
    top = LEVEL[DOORS[door]]
    return [spec for spec in ACTIONS.values() if LEVEL[spec["risk"]] <= top
            and spec["name"] in ONLY.get(door, ACTIONS)]


def run(name, door, **inputs):
    """Run one action for a door, log it, and return its result."""
    if door not in DOORS:
        raise Refused(f"unknown door {door}")
    spec = ACTIONS.get(name)
    if spec is None:
        raise Refused(f"no action called {name}")
    if LEVEL[spec["risk"]] > LEVEL[DOORS[door]] or name not in ONLY.get(door, ACTIONS):
        log_run(name, door, False, "refused: not allowed from here")
        raise Refused(f"{name} is {spec['risk']} and can't be run from {door}")
    clean = check_inputs(spec, inputs)
    try:
        result = spec["run"](**clean)
    except Exception as problem:
        log_run(name, door, False, str(problem))
        raise
    if spec["risk"] != READ:
        log_run(name, door, True, short(result))
    return result


def short(result):
    words = json.dumps(result, default=str) if not isinstance(result, str) else result
    return words if len(words) <= 200 else words[:199] + "…"


def log_run(name, door, ok, note=""):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    line = json.dumps({"at": time.time(), "action": name, "door": door, "ok": ok,
                       "note": str(note)[:300]})
    new = not RUNS.exists()
    with RUNS.open("a") as file:
        file.write(line + "\n")
    if new:
        RUNS.chmod(0o600)
    lines = RUNS.read_text().splitlines()
    if len(lines) > KEEP_RUNS * 2:
        RUNS.write_text("\n".join(lines[-KEEP_RUNS:]) + "\n")


def recent_runs(limit=20):
    if not RUNS.exists():
        return []
    return [json.loads(line) for line in RUNS.read_text().splitlines()[-limit:]][::-1]


# ----- read

def known_todo(todo_id):
    if not any(i["id"] == todo_id for i in todo_list.load()["items"]):
        raise Refused(f"no to-do {todo_id}")
    return todo_id


def todo_row(item):
    return {"id": item["id"], "text": item["text"], "due": item["due"], "list": item["list"],
            "star": item["star"], "every": item["every"], "done": item["done"]}


@action(READ, "Open to-dos grouped as the app shows them (Top 3, Overdue, Today, ...)",
        list_name=(str, False, "only this #list, such as home"))
def list_todos(list_name=None):
    sections, counts = todo_list.view(list_name)
    return {"sections": [{"title": title, "items": [todo_row(i) for i in items]}
                         for title, items in sections],
            "open": counts["open"], "overdue": counts["overdue"]}


@action(READ, "Links saved to read later that are still unread")
def list_reading():
    return [{"id": i["id"], "title": i["title"] or reading_list.host(i["url"]), "url": i["url"],
             "reason": i["reason"], "added": i["added"]} for i in reading_list.unread()]


@action(READ, "Reminders that have not gone out yet, soonest first")
def list_reminders():
    return [{"id": i["id"], "text": i["text"], "at": i["at"]} for i in reminders.waiting()]


def email_rows():
    """Today's 'emails to handle' that are not in Gmail Trash now."""
    data = cleanup.load(mail.HANDLE) or {}
    gone = {t for batch in cleanup.batches() for t in batch["trashed"]}
    return data.get("date"), [r for r in data.get("rows", []) if r["thread"] not in gone]


@action(READ, "Emails the morning briefing says need handling, not yet trashed")
def list_emails_to_handle():
    day, rows = email_rows()
    return {"date": day, "rows": rows}


@action(READ, "Minneapolis weather: now and the next 3 days")
def weather():
    data = feeds.refresh(only=("weather",)).get("weather") or {}
    return {"data": data.get("data"), "as_of": data.get("at"), "error": data.get("error")}


@action(READ, "Top 5 Hacker News stories")
def hacker_news():
    data = feeds.refresh(only=("hn",)).get("hn") or {}
    return {"stories": data.get("data") or [], "as_of": data.get("at"), "error": data.get("error")}


@action(READ, "Latest stories from the other news sites (ZeroHedge and any added to feeds.SITES)")
def news_sites():
    data = feeds.refresh(only=[key for key, _, url in feeds.SITES if url])
    return {"sites": [{"key": key, "name": name, "stories": (data.get(key) or {}).get("data") or [],
                       "as_of": (data.get(key) or {}).get("at"), "error": (data.get(key) or {}).get("error")}
                      for key, name, url in feeds.SITES if url]}


@action(READ, "Minnesota Timberwolves: record, last 3 results with scores, next 3 games, NBA news")
def timberwolves():
    data = feeds.refresh(only=("wolves", "nba"))
    wolves, nba = data.get("wolves") or {}, data.get("nba") or {}
    return {"team": wolves.get("data"), "as_of": wolves.get("at"), "error": wolves.get("error"),
            "nba_news": nba.get("data") or [], "nba_error": nba.get("error")}


@action(READ, "Today at a glance: Top 3, what's left on the calendar, to-do and reading counts")
def today_summary():
    path = briefing.page_path()
    words = path.read_text() if path.exists() else ""
    now = datetime.now()
    minutes = now.hour * 60 + now.minute
    built = briefing.BUILT.search(words)
    _, counts = todo_list.view()
    return {"date": date.today().isoformat(),
            "briefing_built": built.group(1) if built else None,
            "top3": briefing.top_three(words),
            "events_left": [{"at": f"{m // 60:02d}:{m % 60:02d}", "what": label}
                            for m, label in briefing.events_today(words) if m >= minutes],
            "todos_open": counts["open"], "todos_overdue": counts["overdue"],
            "reading_unread": len(reading_list.unread())}


@action(READ, "Recent runs of actions and workflows, newest first",
        limit=(int, False, "how many, default 20"))
def list_runs(limit=20):
    return recent_runs(max(1, min(limit, 200)))


# ----- undoable

@action(UNDOABLE, "Add to-dos. Quick-add words work: 'call dentist fri #home *'; 'a; b' adds two",
        words=(str, True, "the to-do text"))
def add_todo(words):
    added = todo_list.add(words)
    if not added:
        raise Refused("nothing to add")
    return [todo_row(i) for i in added]


@action(UNDOABLE, "Change a to-do's words, using quick-add words ('call dentist fri #home *')",
        todo_id=(int, True, "the to-do's id"), words=(str, True, "the new text"))
def edit_todo(todo_id, words):
    item = todo_list.update(known_todo(todo_id), words)
    if item is None:
        raise Refused("nothing to change it to")
    return todo_row(item)


@action(UNDOABLE, "Set a reminder: 'call dentist at 3pm', 'in 20 minutes to stretch', 'fri 9am pay rent'",
        words=(str, True, "what and when"))
def add_reminder(words):
    try:
        item = reminders.add(words)
    except ValueError as problem:
        raise Refused(str(problem)) from None
    return {"id": item["id"], "text": item["text"], "at": item["at"]}


@action(UNDOABLE, "Cancel a reminder that has not gone out",
        reminder_id=(int, True, "the reminder's id from list_reminders"))
def cancel_reminder(reminder_id):
    item = reminders.cancel(reminder_id)
    if item is None:
        raise Refused("that reminder already went out or is gone")
    return {"id": item["id"], "text": item["text"]}


@action(UNDOABLE, "Remind again later: a copy of a reminder, this many minutes from now",
        reminder_id=(int, True, "the reminder's id"), minutes=(int, True, "minutes from now"))
def snooze_reminder(reminder_id, minutes):
    item = reminders.snooze(reminder_id, max(1, min(minutes, 7 * 1440)))
    if item is None:
        raise Refused("no such reminder")
    return {"id": item["id"], "text": item["text"], "at": item["at"]}


@action(UNDOABLE, "Make a to-do from one of today's 'emails to handle'",
        thread=(str, True, "the email's thread id from list_emails_to_handle"))
def todo_from_email(thread):
    row = next((r for r in email_rows()[1] if r["thread"] == thread), None)
    if row is None:
        raise Refused("that email is not on today's list")
    words = re.sub(r"[;#*★]", " ", f"Reply: {row['subject']} ({row['who']})")
    return add_todo(words)


@action(UNDOABLE, "Restore the newest trashed emails, but only if that is still the delete you saw",
        stamp=(int, True, "that delete's time in milliseconds, from its undo button"))
def undo_trash(stamp):
    batch = cleanup.last_batch(emails_only=True)
    if not batch or int(batch["at"] * 1000) != stamp:
        raise Refused("something else changed since, so I left it alone")
    return cleanup.undo(emails_only=True)


@action(UNDOABLE, "Tick a to-do as done (a repeating one moves to its next date)",
        todo_id=(int, True, "the to-do's id from list_todos"))
def complete_todo(todo_id):
    return todo_row(todo_list.tick(known_todo(todo_id)))


@action(UNDOABLE, "Star or unstar a to-do (starred ones are the Top 3)",
        todo_id=(int, True, "the to-do's id"))
def star_todo(todo_id):
    return todo_row(todo_list.star(known_todo(todo_id)))


@action(UNDOABLE, "Hide a to-do until later",
        todo_id=(int, True, "the to-do's id"), days=(int, False, "days to wait, default next week"))
def snooze_todo(todo_id, days=None):
    return {"id": todo_id, "until": todo_list.snooze(known_todo(todo_id), days).isoformat()}


@action(UNDOABLE, "Save a link to read later",
        url=(str, True, "http or https link"), title=(str, False, "a short title"),
        reason=(str, False, "why it was saved"))
def save_link(url, title="", reason=""):
    item = reading_list.add(url, title, reason, source="action")
    return {"id": item["id"], "url": item["url"], "title": item["title"]}


@action(UNDOABLE, "Mark a saved link as read", link_id=(int, True, "the link's id from list_reading"))
def mark_link_read(link_id):
    item = reading_list.mark_read(link_id)
    return {"id": item["id"], "read": item["read"]}


@action(UNDOABLE, "Undo the newest change to to-dos or the reading list, but only if it is still "
        "the change you saw (its undo button carries the time)",
        kind=(str, True, "todo or read"), stamp=(int, True, "that change's time in milliseconds"))
def undo_change(kind, stamp):
    module = {"todo": todo_list, "read": reading_list}.get(kind)
    if module is None:
        raise Refused("kind must be todo or read")
    last = module.last_undo()
    if not last or int(last[0] * 1000) != stamp:
        raise Refused("something else changed since, so I left it alone")
    return module.undo()


@action(UNDOABLE, "Save a short note with the time, to a page per day",
        words=(str, True, "the note"))
def add_note(words):
    words = " ".join(words.split())
    if not words:
        raise Refused("nothing to note")
    folder = OUTPUT_DIR / "notes"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"{date.today().isoformat()}.md"
    new = not path.exists()
    with path.open("a") as file:
        file.write((f"# Notes · {date.today():%A %b %d}\n\n" if new else "")
                   + f"- {datetime.now():%H:%M} {words}\n")
    path.chmod(0o600)
    return {"saved": str(path.name)}


# ----- destructive: the app runs these itself, through cleanup.py, after its dialog

@action(DESTRUCTIVE, "Move one of today's 'emails to handle' to Gmail Trash (undo restores it). "
        "Only if trashing is switched on (cleanup.py trashing on)",
        thread=(str, True, "the email's thread id from list_emails_to_handle"))
def trash_one_email(thread):
    if not cleanup.ENABLED.exists():
        raise Refused("trashing is off (preview only). Turn it on with: python3 cleanup.py trashing on")
    if not any(r["thread"] == thread for r in email_rows()[1]):
        raise Refused("that email is not on today's list")
    trashed, error = cleanup.trash_ids([thread], "phone")
    if not trashed:
        raise Refused(f"it was not trashed{': ' + error if error else ''}")
    batch = cleanup.last_batch(emails_only=True)
    return {"trashed": len(trashed), "stamp": int(batch["at"] * 1000) if batch else None}


@action(DESTRUCTIVE, "Move email conversations to Gmail Trash (undo restores them)",
        ids=(list, True, "thread IDs picked one by one"),
        group_ids=(list, False, "thread IDs from whole sender groups; only fully unread ones go"))
def trash_email(ids, group_ids=None):
    group = cleanup.fully_unread(group_ids) if group_ids else []
    trashed, error = cleanup.trash_ids(list(dict.fromkeys(ids + group)), "app")
    return {"trashed": len(trashed), "error": error}


# ----- the delete dialog's checks, shared so every door would see the same rules

def delete_plan(picked, groups):
    """Which IDs a delete would cover before Gmail is asked about read state.

    picked: email rows chosen one by one. groups: {sender: [thread IDs]}.
    Protected or kept senders are never trashed as a group.
    """
    protected, kept = mail.sender_lists()[0], cleanup.kept_senders()
    blocked = [s for s in groups if mail.matches(s, protected) or s in kept]
    picked_ids = [r["thread"] for r in picked]
    group_ids = [i for s, ids in groups.items() if s not in blocked
                 for i in ids if i not in picked_ids]
    return {"picked_ids": picked_ids, "group_ids": group_ids, "blocked": blocked,
            "protected": protected}


def delete_preview(picked, plan, states, important):
    """(how many, unread group IDs, confirmation text) once read states are known."""
    flagged = []
    for item in picked:
        reasons = [name for name, applies in (
            ("READ", states.get(item["thread"]) is False),
            ("NOT CHECKED", item["thread"] not in states),
            ("IMPORTANT", item["thread"] in important or mail.matches(item["address"], plan["protected"])),
        ) if applies]
        if reasons:
            flagged.append(f"! {', '.join(reasons)}: {item['who']}: {item['subject']}")
    unread = [i for i in plan["group_ids"] if states.get(i)]
    total = len(plan["picked_ids"]) + len(unread)
    lines = [f"Move {total} conversations to Gmail Trash?", "Gmail trashes the whole conversation."]
    if flagged:
        lines += ["", "CHECK THESE:", *flagged]
    lines += ["", f"Picked one by one: {len(plan['picked_ids'])}", f"From whole groups: {len(unread)}"]
    if len(plan["group_ids"]) > len(unread):
        lines.append(f"Group emails skipped (read or not checked): {len(plan['group_ids']) - len(unread)}")
    if plan["blocked"]:
        lines.append("Protected or kept senders skipped: " + ", ".join(plan["blocked"]))
    return total, unread, "\n".join(lines)


# ----- command line

def parse_args(words):
    inputs = {}
    for word in words:
        if "=" not in word:
            raise Refused(f"inputs look like name=value, not {word!r}")
        name, value = word.split("=", 1)
        inputs[name] = value
    return inputs


def describe(spec):
    params = " ".join(f"{n}=" + ("…" if req else "[…]") for n, (_, req, _) in spec["params"].items())
    return f"  {spec['name']:<16} {spec['risk']:<11} {spec['summary']}" + (f"\n{'':30}{params}" if params else "")


def main(argv, door="cli"):
    if not argv or argv[0] in ("list", "-h", "--help"):
        print(f"Actions you can run from here ({door}):")
        print("\n".join(describe(spec) for spec in allowed(door)))
        return 0
    try:
        result = run(argv[0], door, **parse_args(argv[1:]))
    except Refused as problem:
        print(f"refused: {problem}", file=sys.stderr)
        return 2
    except Exception as problem:
        print(f"failed: {problem}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main(sys.argv[1:]))
