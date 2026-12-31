"""Named workflows that run on a schedule or by hand, each leaving a line in the run log.

  python3 workflows/run.py list
  python3 workflows/run.py morning          build today's briefing, then refresh the feeds
  python3 workflows/run.py feeds            refresh weather, news sites, Wolves and NBA news if stale
  python3 workflows/run.py wrap_up          save an end-of-day page: done, still open, to read
  python3 workflows/run.py gmail            check that the Gmail sign-in still works
  python3 workflows/run.py install-cron     add the schedule below to your crontab
  python3 workflows/run.py remove-cron      take it out again

morning and wrap_up also send a short summary to the paired Telegram chat, and failures send
an alert there.

Workflows only use read and undoable actions; none of them can trash email.
Plain cron works the same on a Linux server and on a Mac.
"""

import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import actions
import briefing
import capture
import feeds
import gmail_api
import notify
import reading_list
import todo_list

DOOR = "schedule"
BEGIN, END = "# >>> start-my-day >>>", "# <<< start-my-day <<<"
SCHEDULE = [  # minute hour day month weekday, workflow
    ("30 6 * * 1-5", "morning"),
    ("*/30 * * * *", "feeds"),
    ("30 17 * * 1-5", "wrap_up"),
    ("0 7 * * *", "gmail"),
]
FEED_LIMIT = 3 * 3600
WARNINGS = ("Calendar not read", "Email not read", "Unread cleanup not listed")
GMAIL_SIGN_IN = """Gmail sign-in is needed. In a Mac terminal run:
ssh -t -L 8765:127.0.0.1:8765 today-vm
then on today-vm:
TODAY_LOGIN_PORT=8765 python3 ~/start-my-day/cleanup.py login"""


def morning():
    result = subprocess.run([sys.executable, str(REPO / "today.py"), "--build"],
                            capture_output=True, text=True, timeout=900)
    if result.returncode:
        raise RuntimeError((result.stdout + result.stderr).strip()[-300:] or "build failed")
    feeds.refresh(force=True)
    summary = actions.run("today_summary", DOOR)
    return f"briefing built; top 3: {', '.join(summary['top3']) or 'none'}"


def refresh_feeds():
    data = feeds.refresh()
    problems = [f"{name}: {part['error']}" for name, part in data.items() if part.get("error")]
    if problems:
        raise RuntimeError("; ".join(problems))
    return "feeds fresh"


def wrap_up():
    today = date.today().isoformat()
    done = [i["text"] for i in todo_list.load()["items"] if i["done"] == today]
    sections = actions.run("list_todos", DOOR)["sections"]
    still_open = [(s["title"], i["text"]) for s in sections if s["title"] != "Done today"
                  for i in s["items"]]
    reading = actions.run("list_reading", DOOR)
    lines = [f"# Wrap-up · {datetime.now():%A %b %d}", "",
             f"## Done today ({len(done)})", *[f"- {t}" for t in done or ["nothing ticked yet"]], "",
             f"## Still open ({len(still_open)})", *[f"- {t} · {title}" for title, t in still_open[:15]]]
    if len(still_open) > 15:
        lines.append(f"- … and {len(still_open) - 15} more")
    lines += ["", f"## To read ({len(reading)})",
              *[f"- [{r['title']}]({r['url']})" for r in reading[:5]],
              "", f"*Built {datetime.now():%H:%M}*", ""]
    path = actions.OUTPUT_DIR / f"{today}-wrap-up.md"
    path.write_text("\n".join(lines))
    path.chmod(0o600)
    return f"{len(done)} done, {len(still_open)} open, {len(reading)} to read"


def check_gmail():
    gmail_api.access_token()  # the token itself is never kept or shown
    return "Gmail sign-in ok"


# one character of an address, or a balanced (...) or [...] inside it
URL_PART = r"(?:[^\s<>()\[\]]|\([^\s<>()]*\)|\[[^\s<>\[\]]*\])"
MARKDOWN_LINK = re.compile(rf"(?i)\[([^\]]+)\]\((?:https?://|www\.){URL_PART}+\)")
# punctuation at the end belongs to the sentence, not the address
ADDRESS = re.compile(rf"""(?i)(?:https?://|\bwww\.){URL_PART}+(?<![.,;:!?'"])""")


def host(address):
    """Only the site's name: no www., userinfo, port, path or query."""
    authority = re.split(r"[/?#]", re.sub(r"(?i)^https?://", "", address))[0].rsplit("@", 1)[-1]
    name = re.match(r"\[[^\]]*\]|[\w.-]*", authority).group().rstrip("._-")
    return re.sub(r"(?i)^www\.", "", name)


def title(words):
    """A title for the phone: Markdown links keep their words, bare addresses are dropped.
    A title with nothing else to read becomes '<host> (link)'."""
    address = ADDRESS.search(words)
    # \0 marks where an address was, so only the brackets and spaces around it are tidied
    left = ADDRESS.sub("\0", MARKDOWN_LINK.sub(r"\1", words))
    left = re.sub(r"\(\s*(?:\0\s*)+\)|\[\s*(?:\0\s*)+\]|<\s*(?:\0\s*)+>", "\0", left)
    left = re.sub(r"\s*\0(?=[.,;:!?)\]])", "", left).replace("\0", "")
    left = " ".join(left.split())
    if address and not re.search(r"[^\W_]", left):
        return f"{host(address.group())} (link)"
    return left


def all_day_events(page):
    """'All day <label>' for each Schedule bullet that starts with all day / all-day."""
    found = re.search(r"^## (?:schedule|today)[^\n]*\n(.*?)(?=^## |\Z)", page,
                      re.MULTILINE | re.DOTALL | re.IGNORECASE)
    lines = []
    for line in (found.group(1).splitlines() if found else []):
        plain = re.sub(r"[*_`]", "", line.strip().lstrip("-*• ")).strip()
        match = re.match(r"all[ -]day\s*[:–—-]?\s*(.*)$", plain, re.IGNORECASE)
        if line.strip().startswith(("-", "*", "•")) and match:
            label = title(re.split(r",| \(|\. ", match.group(1))[0]) or "event"
            lines.append(f"All day {label}")
    return lines


def morning_message():
    page = briefing.page_path().read_text()
    top = [f"{n}. {title(t)}" for n, t in enumerate(briefing.top_three(page), 1)]
    events = all_day_events(page) + [f"{m // 60:02d}:{m % 60:02d} {title(label)}" for m, label in briefing.events_today(page)]
    emails = re.search(r"^## Emails to handle[^\n]*\n(.*?)(?=^## |\Z)", page, re.MULTILINE | re.DOTALL)
    handle = (f"{sum(line.startswith('- ') for line in emails.group(1).splitlines())} to handle"
              if emails else "not read")
    counts = todo_list.view()[1]
    return "\n".join([f"Morning, {datetime.now():%a %b %d}", "",
                      "Top 3", *(top or ["none"]), "",
                      "Calendar", *(events or ["none"]), "",
                      f"To-dos due: {counts['today'] + counts['overdue']}",
                      f"Email: {handle}",
                      f"Reading: {len(reading_list.unread())} saved"])


def wrap_up_message():
    today = date.today().isoformat()
    done = [f"- {title(i['text'])}" for i in todo_list.load()["items"] if i["done"] == today]
    sections = actions.run("list_todos", DOOR)["sections"]
    still_open = [f"- {title(i['text'])}" for s in sections if s["title"] != "Done today"
                  for i in s["items"]]
    return "\n".join([f"Wrap-up, {datetime.now():%a %b %d}", "",
                      f"Done today: {len(done)}", *(done[:10] or ["none"]), "",
                      f"Still open: {len(still_open)}", *(still_open[:5] or ["none"]), "",
                      f"Reading: {len(reading_list.unread())} saved"])


def message_rows(name):
    """Buttons for the morning or wrap-up message. Without them it still goes out as plain words."""
    try:
        return capture.briefing_rows(label=title)  # no raw web addresses, as in the message
    except Exception as problem:
        actions.log_run(f"notify:{name}", DOOR, False, f"buttons: {type(problem).__name__}")
        return ()


def send_summary(name):
    if name == "morning":
        notify.send(morning_message(), message_rows(name))
    elif name == "wrap_up":
        notify.send(wrap_up_message(), message_rows(name))


def alert_missing(name):
    """A morning can succeed and still lack a part. Only the fixed start of a warning is sent."""
    if name != "morning":
        return
    lines = briefing.page_path().read_text().splitlines()
    for prefix in WARNINGS:
        if any(line.startswith(f"> **Warning:** {prefix}") for line in lines):
            notify.alert(f"morning:{prefix}", f"Morning briefing: {prefix.lower()}.")


def alert_failure(name, problem):
    """Fixed wording only: error text can hold page text, email content or tokens."""
    if name == "feeds":
        for feed, part in feeds.load().items():
            if part.get("error") and time.time() - part.get("at", 0) > FEED_LIMIT:
                notify.alert(f"feeds:{feed}", f"{feed} feed has not updated for over 3 hours.")
    elif name == "gmail":
        if str(problem) == gmail_api.SIGN_IN_AGAIN:
            notify.alert("gmail:signin", GMAIL_SIGN_IN)
        else:
            notify.alert("gmail:failed", "Gmail check failed.")
    else:
        notify.alert(f"fail:{name}", f"{name} failed. Details are in cron.log on today-vm.")


def safely(step, name, *more):
    """Telling the phone never changes how a workflow ends."""
    try:
        step(name, *more)
    except Exception as problem:
        actions.log_run(f"notify:{name}", DOOR, False, type(problem).__name__)


WORKFLOWS = {"morning": morning, "feeds": refresh_feeds, "wrap_up": wrap_up, "gmail": check_gmail}


def run(name):
    try:
        note = WORKFLOWS[name]()
    except Exception as problem:
        actions.log_run(f"workflow:{name}", DOOR, False, problem)
        print(f"{name} failed: {problem}", file=sys.stderr)
        safely(alert_failure, name, problem)
        return 1
    actions.log_run(f"workflow:{name}", DOOR, True, note)
    print(f"{name}: {note}")
    safely(send_summary, name)
    safely(alert_missing, name)
    return 0


def cron_block(python=sys.executable):
    log = actions.OUTPUT_DIR / "cron.log"
    return "\n".join([BEGIN] + [f"{when} {python} -I {Path(__file__).resolve()} {name} >> {log} 2>&1"
                                for when, name in SCHEDULE] + [END])


def merged(current, block):
    """The crontab text with our block replaced (or removed when block is empty)."""
    lines, inside, kept = current.splitlines(), False, []
    for line in lines:
        if line.strip() == BEGIN:
            inside = True
        elif line.strip() == END:
            inside = False
        elif not inside:
            kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    text = "\n".join(kept + ([""] if kept and block else []) + ([block] if block else []))
    return text + "\n" if text else ""


def crontab(block):
    listed = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    current = listed.stdout if listed.returncode == 0 else ""
    subprocess.run(["crontab", "-"], input=merged(current, block), text=True, check=True)


def main(argv):
    if not argv or argv[0] == "list":
        print(__doc__.strip())
        print("\nSchedule:\n" + "\n".join(f"  {when:<14} {name}" for when, name in SCHEDULE))
        return 0
    if argv[0] == "install-cron":
        actions.OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        crontab(cron_block())
        print("Installed. `crontab -l` shows it; remove-cron takes it out.")
        return 0
    if argv[0] == "remove-cron":
        crontab("")
        print("Removed the Start My Day schedule from your crontab.")
        return 0
    if argv[0] in WORKFLOWS:
        return run(argv[0])
    print(f"no workflow called {argv[0]}; try list", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
