#!/usr/bin/python3
"""Daily cleanup of unread inbox mail, by text message. Nothing is trashed without your reply.

Unread mail of any age is sorted into: read and keep, trash candidates, and unsure (kept).
A conversation with any message you have read is never trashed.

cleanup.py list            print today's list without texting
cleanup.py watch           send the daily text and act on replies (keeps running)
cleanup.py trashing on|off allow replies to really trash (off = preview only)
cleanup.py login [FILE]     sign in to Gmail; FILE (from Google Cloud) is needed the first time
cleanup.py states|trash|undo  used by today_tui.py; JSON on stdin and stdout.
                              These are always live: the app has its own confirm screen.
"""

import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import gmail_api
import mail
from today import BOT_PREFIX, COMMAND, HIDDEN, HOME, OUTPUT_DIR, handles, self_messages, set_done

KEEP_FILE = HOME / ".config/today/keep"  # never trash, but not "important" either
ENABLED = HOME / ".config/today/trash_enabled"
PENDING = OUTPUT_DIR / "cleanup_pending.json"
LAST_TRASHED = OUTPUT_DIR / "cleanup_last_trashed.json"
LOCK = OUTPUT_DIR / "watch.lock"
LIST_LOCK = OUTPUT_DIR / "list.lock"
TRASH_LOCK = OUTPUT_DIR / "trash.lock"
THREAD_ID = re.compile(r"[0-9a-f]+")
CHUNK = 20
KEEP_BATCHES = 10
REX = HOME / ("Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/"
              "Rex Server.app/Contents/MacOS/rex")
MAX_GROUPS = 10
MAX_IMPORTANT = 8  # in the text; the morning page shows them all
PAGE_SIZE = 50  # the most the Gmail connector returns for one search
UNREAD = "in:inbox is:unread"
CATEGORIES = ("promotions", "social", "updates", "forums")
TRASHABLE = {"promotions", "social"}
SEND_HOUR = 7
CHECK_SECONDS = 300


def save(path, data):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data))
    temp.chmod(0o600)
    os.replace(temp, path)  # readers never see half a file


def load(path):
    return json.loads(path.read_text()) if path.exists() else None


def kept_senders():
    lines = KEEP_FILE.read_text().splitlines() if KEEP_FILE.exists() else []
    return [mail.address(line) for line in lines if line.strip() and not line.startswith("#")]


def search_all(queries):
    """Run searches past the 50 result limit by stepping back in time.

    Returns ({query: {thread id: thread}}, complete).
    """
    found = {query: {} for query in queries}
    pending, complete = {query: query for query in queries}, True
    while pending:
        results = mail.search(list(pending.values()))
        following = {}
        for query, asked in pending.items():
            threads = results[asked]
            new = [t for t in threads if t["id"] not in found[query]]
            found[query].update({t["id"]: t for t in new})
            if len(threads) < PAGE_SIZE:
                continue
            if not new:  # 50 or more on one day: the rest cannot be reached
                complete = False
                continue
            oldest = min(max(mail.sent_time(m["id"]) for m in t["messages"]) for t in threads)
            following[query] = f"{query} before:{oldest + timedelta(days=1):%Y/%m/%d}"
        pending = following
    return found, complete


def sort_unread(threads, starred, data, protected, ignored, kept):
    """Split unread threads into the three groups. threads is {id: (categories, thread)}."""
    often = mail.frequent_contacts(data, ignored)
    important, senders, unsure = [], {}, {}
    for thread_id, (categories, thread) in threads.items():
        messages = sorted(thread["messages"], key=lambda m: int(m["id"], 16))
        newest = messages[-1]
        who, subject = mail.address(newest.get("sender")), newest.get("subject", "")
        when = f"{mail.sent_time(newest['id']):%Y-%m-%d}"
        reason = None
        for message in messages:
            author = mail.address(message.get("sender"))
            if author == data["me"] or thread_id in data["replied_threads"]:
                reason = reason or "your conversation"
            found = mail.why_important(author, message.get("subject", ""), thread_id in starred,
                                       protected, often)
            reason = reason or (found and found[1])
        if reason:
            important.append({"who": who, "subject": subject, "when": when,
                              "thread": thread_id, "reason": reason})
        elif who and categories <= TRASHABLE and who not in kept:
            senders.setdefault(who, []).append((when, thread_id, subject))
        else:
            unsure[who] = unsure.get(who, 0) + 1

    biggest = sorted(senders.items(), key=lambda item: (-len(item[1]), item[0]))
    groups = [{"n": n, "sender": who, "ids": sorted(i for _, i, _ in rows),
               "rows": [{"thread": i, "when": day, "subject": about}
                        for day, i, about in sorted(rows, reverse=True)],
               "first": min(rows)[0], "last": max(rows)[0]}
              for n, (who, rows) in enumerate(biggest[:MAX_GROUPS], 1)]
    important.sort(key=lambda row: row["when"], reverse=True)
    return {"total": len(threads), "important": important, "groups": groups,
            "waiting": sum(len(rows) for _, rows in biggest[MAX_GROUPS:]), "unsure": unsure}


def build_list():
    data, (protected, ignored) = mail.contacts(), mail.sender_lists()
    queries = {f"{UNREAD} category:{name}": name for name in CATEGORIES}
    queries[UNREAD + "".join(f" -category:{name}" for name in CATEGORIES)] = "primary"
    starred = f"{UNREAD} is:starred"
    found, complete = search_all([*queries, starred])

    threads = {}
    for query, category in queries.items():
        for thread_id, thread in found[query].items():
            threads.setdefault(thread_id, (set(), thread))[0].add(category)
    result = sort_unread(threads, set(found[starred]), data, protected, ignored, kept_senders())
    return {**result, "complete": complete, "me": data["me"],
            "date": f"{datetime.now():%Y-%m-%d}", "sent": False, "handled_until": None}


def current_list():
    """Today's saved list, built once, so the morning page and the text use the same numbers."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with LIST_LOCK.open("w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)  # the page and the watcher may both ask at once
        pending = load(PENDING)
        if not pending or pending["date"] != f"{datetime.now():%Y-%m-%d}" or "total" not in pending:
            pending = build_list()
            save(PENDING, pending)
        return pending


def dates(group):
    first, last = (datetime.fromisoformat(group[key]) for key in ("first", "last"))
    year = lambda day: f", {day.year}" if day.year != datetime.now().year else ""
    start = f"{first:%b} {first.day}{year(first)}"
    return start if first == last else f"{start} - {last:%b} {last.day}{year(last)}"


def batches():
    """Past deletes, oldest first: {at, date, source, ids, trashed, todos}.

    ids is what undo covers; trashed is what Gmail confirmed.
    """
    data = load(LAST_TRASHED) or []
    if data and isinstance(data[0], str):  # the old format: one list of IDs
        day = f"{datetime.fromtimestamp(LAST_TRASHED.stat().st_mtime):%Y-%m-%d}"
        return [{"at": 0, "date": day, "source": "text", "ids": data, "trashed": data, "todos": []}]
    return data


def save_batches(items):
    save(LAST_TRASHED, [b for b in items if b["ids"] or b["todos"]][-KEEP_BATCHES:])


def trashed_since(day):
    return {i for batch in batches() if batch["date"] >= day for i in batch["trashed"]}


def visible(pending):
    """A copy of a list without what has been trashed since it was made."""
    gone = trashed_since(pending["date"])
    groups = [{**g, "ids": [i for i in g["ids"] if i not in gone],
               "rows": [r for r in g.get("rows", []) if r["thread"] not in gone]}
              for g in pending["groups"]]
    important = [r for r in pending["important"] if r["thread"] not in gone]
    removed = (len(pending["important"]) - len(important)
               + sum(len(g["ids"]) for g in pending["groups"]) - sum(len(g["ids"]) for g in groups))
    return {**pending, "total": pending["total"] - removed, "important": important,
            "groups": [g for g in groups if g["ids"]]}


def list_text(pending):
    pending = visible(pending)
    lines = [f"{BOT_PREFIX} Unread mail: {pending['total']}"]
    if not pending["complete"]:
        lines.append("(Some older mail could not be listed)")
    important = pending["important"]
    if important:
        lines.append(f"\nREAD AND KEEP ({len(important)})")
        lines += [f"- {row['who']}: {mail.plain(row['subject'])[:60]}"
                  for row in important[:MAX_IMPORTANT]]
        if len(important) > MAX_IMPORTANT:
            lines.append(f"+ {len(important) - MAX_IMPORTANT} more on your morning page")
    if pending["groups"]:
        total = sum(len(g["ids"]) for g in pending["groups"])
        lines.append(f"\nTRASH CANDIDATES ({total})")
        lines += [f"{g['n']}) {g['sender']} ({len(g['ids'])}, {dates(g)})"
                  for g in pending["groups"]]
        if pending["waiting"]:
            lines.append(f"+ {pending['waiting']} more wait for a later list")
    if pending["unsure"]:
        lines.append(f"\nUNSURE, kept: {sum(pending['unsure'].values())}")
    if pending["groups"]:
        lines.append("\nReply: trash all | trash 1 3 | keep 2 | skip")
        if not ENABLED.exists():
            lines.append("(Preview: nothing gets trashed yet)")
    return "\n".join(lines)


def page_section():
    """The same list as the text, in full, for the morning page."""
    pending = visible(current_list())
    lines = [f"## Unread cleanup ({pending['total']} unread)"]
    if not pending["complete"]:
        lines.append("Some older mail could not be listed.")
    lines.append(f"\n### Read and keep ({len(pending['important'])})")
    lines += [f"- **{mail.plain(row['who'])}**, {row['when']}: {mail.plain(row['subject'])} "
              f"*({row['reason']})* [open](https://mail.google.com/mail/?authuser={pending['me']}"
              f"#all/{row['thread']})" for row in pending["important"]] or ["Nothing"]
    lines.append("\n### Trash candidates (reply to the text)")
    lines += [f"- {g['n']}) {mail.plain(g['sender'])}: {len(g['ids'])}, {dates(g)}"
              for g in pending["groups"]] or ["Nothing"]
    if pending["waiting"]:
        lines.append(f"\n{pending['waiting']} more wait for a later list.")
    lines.append(f"\n### Unsure, kept ({sum(pending['unsure'].values())})")
    unsure = sorted(pending["unsure"].items(), key=lambda item: (-item[1], item[0]))
    lines.append(", ".join(f"{mail.plain(who)} ({n})" for who, n in unsure) or "Nothing")
    return "\n".join(lines)


def send(text):
    script = """on run argv
  tell application "Messages"
    set targetAccount to 1st account whose service type = iMessage
    send (item 2 of argv) to participant (item 1 of argv) of targetAccount
  end tell
end run"""
    result = subprocess.run(["/usr/bin/osascript", "-", handles()[0], text],
                            input=script, capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise RuntimeError(f"could not send the text: {result.stderr.strip()}")


def check_ids(ids):
    if not all(isinstance(i, str) and THREAD_ID.fullmatch(i) for i in ids):
        raise ValueError("not a list of Gmail thread IDs")


def thread_states(ids):
    """{ID: True if every message is unread}. Anything unchecked is left out."""
    check_ids(ids)
    return gmail_api.states(ids)


def fully_unread(ids):
    """The IDs safe to trash as a group: Gmail trashes whole conversations,
    so one read message protects all of it."""
    states = thread_states(ids)
    return [i for i in ids if states.get(i)]


@contextlib.contextmanager
def trash_lock():
    """Held for a whole delete or undo, so the app and the watcher never overlap."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TRASH_LOCK.open("w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def busy():
    """True while a delete or undo is running somewhere."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TRASH_LOCK.open("w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


def trash_ids(ids, source, todos=()):
    """Trash these threads and hide these to-dos as one batch that undo can reverse.

    Returns (IDs trashed, error text or None).
    """
    check_ids(ids)
    with trash_lock():
        history = batches()
        batch = {"at": time.time(), "date": f"{datetime.now():%Y-%m-%d}", "source": source,
                 "ids": [], "trashed": [], "todos": list(todos)}
        history.append(batch)
        for item in todos:
            set_done(item, True, HIDDEN)
        save_batches(history)
        error = None
        for start in range(0, len(ids), CHUNK):
            chunk = ids[start:start + CHUNK]
            before = list(batch["ids"])
            batch["ids"] = before + chunk  # saved first, so undo covers an interrupted call
            save_batches(history)
            try:
                done = gmail_api.change("trash", chunk)
            except Exception as problem:
                error = str(problem)[:300]
                break
            batch["ids"] = before + done
            batch["trashed"] += done
            save_batches(history)
        return batch["trashed"], error


def last_batch(emails_only=False):
    """The delete that undo would reverse, or None."""
    return next((b for b in reversed(batches())
                 if b["ids"] or (b["todos"] and not emails_only)), None)


def describe(batch):
    parts = []
    if batch["ids"]:
        parts.append(f"{len(batch['ids'])} emails")
    if batch["todos"]:
        parts.append(f"{len(batch['todos'])} to-dos")
    where = "in the app" if batch["source"] == "app" else "by text"
    when = f" on {datetime.fromtimestamp(batch['at']):%b %d at %H:%M}" if batch["at"] else ""
    return f"{' and '.join(parts)} deleted {where}{when}"


def undo(emails_only=False):
    """Reverse the newest delete and return what happened."""
    with trash_lock():
        batch = last_batch(emails_only)
        if not batch:
            return "Nothing to undo."
        history = batches()
        batch = history[history.index(batch)]
        what, ids = describe(batch), list(batch["ids"])
        for item in batch["todos"]:
            set_done(item, False, HIDDEN)
        batch["todos"] = []
        save_batches(history)
        restored = 0
        for start in range(0, len(ids), CHUNK):
            done = gmail_api.change("untrash", ids[start:start + CHUNK])
            restored += len(done)
            batch["ids"] = [i for i in batch["ids"] if i not in done]
            batch["trashed"] = [i for i in batch["trashed"] if i not in done]
            save_batches(history)
        failed = f" {len(ids) - restored} could not be restored." if restored < len(ids) else ""
        return f"Restored {what}.{failed}"


def parse_command(words, group_numbers):
    """'trash 1 3' -> ('trash', [1, 3]). Returns None for ordinary notes."""
    match = COMMAND.fullmatch(words.strip())
    if not match:
        return None
    verb, *rest = words.lower().replace(",", " ").split()
    numbers = group_numbers if rest == ["all"] else sorted({int(x) for x in rest})
    return verb, numbers


def act(words, pending):
    """Carry out one reply and return the confirmation text."""
    shown = visible(pending)["groups"]  # without what the app has already deleted
    parsed = parse_command(words, [g["n"] for g in shown])
    if not parsed:
        return None
    verb, numbers = parsed

    if verb == "undo":
        return undo(emails_only=True)
    if verb == "skip":
        pending["groups"] = []
        return "Skipped. Nothing was trashed."

    chosen = [g for g in shown if g["n"] in numbers]
    if not chosen or len(chosen) != len(numbers):
        return "Those numbers aren't on the current list. Nothing changed."
    remaining = [g for g in pending["groups"] if g["n"] not in numbers]
    senders = ", ".join(g["sender"] for g in chosen)

    if verb == "keep":
        pending["groups"] = remaining
        with KEEP_FILE.open("a") as file:
            file.writelines(g["sender"] + "\n" for g in chosen)
        return f"Will never offer these again: {senders}"

    # the protected lists may have changed since the list was sent
    protected, kept = mail.sender_lists()[0], kept_senders()
    ids = [i for g in chosen
           if not mail.matches(g["sender"], protected) and g["sender"] not in kept
           for i in g["ids"]]
    unread = fully_unread(ids)
    left = len(ids) - len(unread)
    note = f" Kept {left} that you've read or I couldn't check." if left else ""
    if not ENABLED.exists():
        return f"Preview only: would trash {len(unread)} emails from {senders}.{note} Nothing changed."
    pending["groups"] = remaining
    trashed, error = trash_ids(unread, "text") if unread else ([], None)
    if not trashed:
        return f"Nothing was trashed.{note}" + (f" ({error})" if error else "")
    failed = f" {len(unread) - len(trashed)} failed." if len(trashed) < len(unread) else ""
    return f"Trashed {len(trashed)} emails.{failed}{note} Reply undo to restore."


def handle_replies():
    pending = load(PENDING)
    if not pending or not pending.get("handled_until"):
        return  # replies only count once the list has been texted
    for sent_at, words in self_messages():
        if sent_at <= pending["handled_until"] or not COMMAND.fullmatch(words):
            continue
        # mark it handled first, so a crash can never repeat an action
        pending["handled_until"] = sent_at
        save(PENDING, pending)
        answer = act(words, pending)
        save(PENDING, pending)
        send(f"{BOT_PREFIX} {answer}")
        print(f"{datetime.now():%H:%M} reply '{words}': {answer}")


def send_daily_list():
    pending = current_list()
    if pending["total"]:
        send(list_text(pending))
    # commands sent before this list belong to an older one
    save(PENDING, {**pending, "sent": True, "handled_until": time.time()})
    print(f"{datetime.now():%H:%M} sent a list of {pending['total']} unread emails")


def lock():
    """Return an open lock file, or None if a watcher already holds it."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    file = LOCK.open("w")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return file


def watch():
    held = lock()
    if not held:
        print("A watcher is already running.")
        return
    print("Watching for cleanup replies. Leave this tab open; ctrl+c stops it.")
    retry_after = 0
    while True:
        try:
            handle_replies()
            pending = load(PENDING)
            due = (not pending or pending["date"] != f"{datetime.now():%Y-%m-%d}"
                   or not pending.get("sent", True))
            if due and datetime.now().hour >= SEND_HOUR and time.time() >= retry_after:
                retry_after = time.time() + 3600  # a failure is retried hourly, not every check
                send_daily_list()
        except Exception as error:
            print(f"{datetime.now():%H:%M} {error}")
        time.sleep(CHECK_SECONDS)


def start_watcher_tab():
    """Open the watcher in a background Rex tab, unless one is running or we're outside Rex."""
    session = os.environ.get("REX_SESSION")
    held = lock()
    if not held or not session:
        return
    held.close()
    subprocess.run([str(REX), "window", "new", "-s", session, "Mail watcher", "--focus=false",
                    "--", "/usr/bin/python3", str(Path(__file__).resolve()), "watch"],
                   check=True, capture_output=True, timeout=30)


def app_job(command):
    """One request from today_tui.py: JSON in, JSON out."""
    request = json.loads(sys.stdin.read() or "{}")
    if command == "states":
        return {"states": thread_states(request["ids"])}
    if command == "undo":
        return {"message": undo(emails_only=True)}  # to-dos have their own undo now
    picked, group = request.get("ids", []), request.get("group_ids", [])
    # checked again now: mail may have been read while the confirm screen was open
    ids = list(dict.fromkeys(picked + (fully_unread(group) if group else [])))
    trashed, error = trash_ids(ids, "app")
    return {"asked": len(set(picked + group)), "trashed": len(trashed), "error": error}


def main():
    if sys.argv[1:] in (["states"], ["trash"], ["undo"]):
        try:
            print(json.dumps(app_job(sys.argv[1])))
        except Exception as error:
            print(json.dumps({"failed": str(error)[:300]}))
    elif sys.argv[1:] == ["list"]:
        print(list_text(build_list()))
    elif sys.argv[1:2] == ["login"] and len(sys.argv) <= 3:
        address = gmail_api.sign_in(next(iter(sys.argv[2:]), None), mail.contacts()["me"],
                                    lambda a, b: mail.address(a) == mail.address(b))
        print(f"Signed in as {address}. Any downloaded client file can be deleted now.")
    elif sys.argv[1:] == ["watch"]:
        watch()
    elif sys.argv[1:] == ["trashing", "on"]:
        ENABLED.touch()
        print("Trashing is ON: replies now move emails to Gmail Trash.")
    elif sys.argv[1:] == ["trashing", "off"]:
        ENABLED.unlink(missing_ok=True)
        print("Trashing is off (preview only).")
    else:
        print(__doc__)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
