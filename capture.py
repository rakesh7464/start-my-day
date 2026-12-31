"""Sort a message sent from the phone into the app, by fixed rules with no AI step.

  a link (with or without words)   saved to the reading list; the words are the reason
  todo call dentist fri            a to-do (quick-add words work)
  note gate code changed           a note, on today's notes page
  /today  /todos  /read            a short answer back; /todos has buttons to tick, star, snooze
  /remind 3pm call dentist         a reminder (also: remind me to ... at 3pm); /reminders lists them
  /email                           today's emails to handle: open, make a to-do, or trash (confirmed)
  /hn  /news  /weather             Hacker News, the other news sites, and the forecast
  /wolves                          Timberwolves results and next games, with NBA news
  /undo                            offers to take back the newest change
  text with to-dos in it           the to-dos are listed to tick and add (chat is skipped)
  anything else                    asked about first: buttons offer To-do, Note or Ignore

The message is only ever data: words like "trash all" are saved as plain text if you pick
To-do or Note, never run as a command.
Every change goes through actions.py as the "capture" door, which can never trash email. The one
exception is the "Yes, trash it" tap after you pick the trash button on an email: that runs one
action (trash_one_email) through the "confirmed" door, and only if trashing is switched on.

Replies are HTML for Telegram: every piece of your own words goes through esc().
"""

import html
import re
from collections import namedtuple
from datetime import date, datetime

import actions
import cleanup
import feeds
import reading_list
import reminders
import texts
import todo_list

DOOR = "capture"
HELP = ("Send a link to save it to read later. Or start with:\n"
        "todo call dentist fri\nnote gate code changed\n"
        "/today  /todos  /read  to see your day. /todos and /read have buttons.\n"
        "/undo takes back the newest change.\n"
        "/remind 3pm call dentist sets a reminder; /reminders lists them.\n"
        "/email shows emails to handle. /hn, /news, /wolves and /weather. Reply to a to-do I added to change it.\n"
        "Send or paste texts: I list just the to-dos to tick and add.\n"
        "Anything else, I'll ask what to do with it.")
COMMANDS = [("today", "Today at a glance"), ("todos", "Open to-dos, with buttons"),
            ("read", "Reading list, with buttons"), ("undo", "Undo the newest change"), ("remind", "Set a reminder: /remind 3pm call dentist"),
            ("reminders", "Reminders waiting"), ("email", "Emails to handle"),
            ("hn", "Top Hacker News stories"), ("news", "ZeroHedge and other sites"),
            ("wolves", "Timberwolves scores, games and NBA news"), ("weather", "The forecast"), ("help", "What I can do")]
MAX_ITEMS = 10  # to-dos shown with buttons at once
MAX_LINKS = 8
MAX_EMAILS = 6

# text is HTML; rows are lists of (label, callback data or web address) buttons; ask means "ask
# what to do"; new means send it as a new message instead of replacing the one tapped
# tasks are to-dos found in the text, shown as a checklist to confirm
Reply = namedtuple("Reply", "text rows ask new todo tasks", defaults=((), False, False, None, ()))


def esc(words):
    return html.escape(str(words), quote=False)


def stamp(kind):
    """The newest undo point as an id for an Undo button, or None."""
    last = (todo_list if kind == "todo" else reading_list).last_undo()
    return int(last[0] * 1000) if last else None


def undo_row(kind, back="t"):
    """An Undo button. back: t to-do added, r link saved, l or m from the to-do or reading list."""
    when = stamp(kind)
    return [[("↩ Undo", f"u:{back}:{when}")]] if when else []


def summary_text():
    day = actions.run("today_summary", DOOR)
    lines = [f"<b>Today:</b> {day['todos_open']} to-dos open"
             + (f", {day['todos_overdue']} overdue" if day["todos_overdue"] else "")
             + f", {day['reading_unread']} to read."]
    if day["top3"]:
        lines += ["<b>Top 3</b>"] + [f"{n}. {esc(t)}" for n, t in enumerate(day["top3"], 1)]
    if day["events_left"]:
        lines += ["<b>Still today</b>"] + [f"{e['at']} {esc(e['what'])}" for e in day["events_left"][:5]]
    return "\n".join(lines)


def trim(words, size=22):
    return words if len(words) <= size else words[:size - 1] + "…"


def todos_view(note="", undo=False, limit=MAX_ITEMS, label=str):
    """Open to-dos as text, with a tick / star / snooze button row for each of the first few."""
    sections = actions.run("list_todos", DOOR)["sections"]
    lines, rows, shown, total = [esc(note)] if note else [], [], 0, 0
    for section in sections:
        if section["title"] == "Done today":
            continue
        total += len(section["items"])
        items = section["items"][:max(0, limit - shown)]
        if not items:
            continue
        lines.append(f"<b>{esc(section['title'])}</b>")
        for item in items:
            shown += 1
            lines.append(f"{shown}. {'⭐ ' if item['star'] else ''}{esc(item['text'])}"
                         + (f" (due {item['due']})" if item["due"] else ""))
            rows.append([(f"✓ {trim(label(item['text']))}", f"d:{item['id']}"),
                         ("★" if item["star"] else "⭐", f"s:{item['id']}"),
                         ("💤", f"z:{item['id']}")])
    if total > shown:
        lines.append(f"…and {total - shown} more in the app.")
    if not shown:
        lines.append("No open to-dos.")
    return Reply("\n".join(lines), tuple(tuple(r) for r in rows + (undo_row("todo", "l") if undo else [])))


def clock(at):
    return reminders.clock_text(at)


def reminder_set(item):
    return Reply(f"⏰ Reminder set for {clock(item['at'])}: {esc(item['text'])}",
                 ((("❌ Cancel", f"m:{item['id']}:c"),),))


def reminders_view(note=""):
    waiting = actions.run("list_reminders", DOOR)
    lines = ([esc(note)] if note else []) + [
        f"{n}. {clock(r['at'])} {esc(r['text'])}" for n, r in enumerate(waiting, 1)]
    if not waiting:
        lines.append("No reminders waiting. Try: /remind 3pm call dentist")
    return Reply("\n".join(lines), tuple(((f"{n}. ❌ Cancel", f"m:{r['id']}:l"),)
                                          for n, r in enumerate(waiting[:10], 1)))


def reminder_message(item, late=False):
    """A reminder going out: dismiss, snooze, or turn it into a to-do."""
    when = f" (was due {clock(item['at'])})" if late else ""
    return Reply(f"⏰ {esc(item['text'])}{when}",
                 ((("💤 10 min", f"m:{item['id']}:10"), ("💤 1 hour", f"m:{item['id']}:60"),
                   ("➕ To-do", f"m:{item['id']}:t"), ("✓ OK", f"m:{item['id']}:x")),))


def nudge_message(minutes, start, label):
    return Reply(f"⏰ In {minutes} min ({start // 60:02d}:{start % 60:02d}): {esc(label)}")


def remind(words):
    try:
        return reminder_set(actions.run("add_reminder", DOOR, words=words))
    except actions.Refused as problem:
        return Reply(esc(problem))


def inbox_url(thread):
    return f"https://mail.google.com/mail/u/0/#inbox/{thread}"


def email_view(note="", undo=None):
    """Today's emails to handle, each with Open (a link), To-do and Trash buttons."""
    data = actions.run("list_emails_to_handle", DOOR)
    rows, lines = data["rows"][:MAX_EMAILS], [esc(note)] if note else []
    if data["date"] and data["date"] != date.today().isoformat():
        lines.append(f"<i>From {esc(data['date'])}: the morning briefing hasn't run since.</i>")
    buttons = []
    for number, row in enumerate(rows, 1):
        lines.append(f"{number}. {esc(trim(row['who'], 40))}: {esc(trim(row['subject'], 70))}")
        buttons.append(((f"{number}. 🔗", inbox_url(row["thread"])),
                        (f"{number}. ➕ To-do", f"e:a:{row['thread']}"),
                        (f"{number}. 🗑", f"e:t:{row['thread']}")))
    if len(data["rows"]) > MAX_EMAILS:
        lines.append(f"…and {len(data['rows']) - MAX_EMAILS} more in the app.")
    if not data["rows"]:
        lines.append("No emails to handle.")
    if undo:
        buttons.append((("↩ Restore", f"e:u:{undo}"),))
    return Reply("\n".join(lines), tuple(buttons))


def email_confirm(thread):
    row = next((r for r in actions.run("list_emails_to_handle", DOOR)["rows"]
                if r["thread"] == thread), None)
    if row is None:
        return "That email isn't on the list.", email_view()
    if not cleanup.ENABLED.exists():
        return "Trashing is off.", email_view(
            "Trashing from here is switched off, so nothing changed. To turn it on, run on the VM: "
            "python3 cleanup.py trashing on")
    return "", Reply(f"Trash this email?\n{esc(trim(row['who'], 40))}: {esc(trim(row['subject'], 70))}\n"
                     "It goes to Gmail Trash, and you can restore it.",
                     ((("🗑 Yes, trash it", f"e:y:{thread}"), ("Cancel", "e:l")),))


def hn_text():
    data = actions.run("hacker_news", DOOR)
    lines = [f"{n}. <a href=\"{html.escape(s['url'] or s['discussion'], quote=True)}\">{esc(s['title'])}</a>"
             f" ({s['points']} pts, <a href=\"{html.escape(s['discussion'], quote=True)}\">"
             f"{s['comments']} comments</a>)" for n, s in enumerate(data["stories"], 1)]
    return "\n".join(lines) or f"No stories yet. {esc(data['error'] or '')}".strip()


def link(url, words):
    return f'<a href="{html.escape(url, quote=True)}">{esc(words)}</a>' if url else esc(words)


def news_text():
    data = actions.run("news_sites", DOOR)
    blocks = []
    for site in data["sites"]:
        lines = [f"<b>{esc(site['name'])}</b>"]
        lines += [f"{n}. {link(s['url'], s['title'])}" for n, s in enumerate(site["stories"], 1)]
        if not site["stories"]:
            lines.append(f"No stories yet. {esc(site['error'] or '')}".strip())
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or "No news sites set up."


def wolves_text():
    data = actions.run("timberwolves", DOOR)
    team = data["team"]
    if not team:
        return f"No Timberwolves schedule yet. {esc(data['error'] or '')}".strip()
    lines = [f"<b>Timberwolves</b> {esc(team['record'])} · {esc(team['standing'])}".rstrip(" ·"), "", "<b>Last 3</b>"]
    lines += [f"{link(g['url'], feeds.game_line(g))} · {esc(feeds.game_day(g))}" for g in team["last"]]
    lines += ["", "<b>Next 3</b>"]
    lines += [link(g["url"], feeds.game_line(g)) + ("" if g["state"] == "in" else f" · {esc(feeds.game_day(g))}")
              + (f" · {esc(g['tv'])}" if g["tv"] else "") for g in team["next"]]
    if data["nba_news"]:
        lines += ["", "<b>NBA news</b>"]
        lines += [f"{n}. {link(s['url'], s['title'])}" for n, s in enumerate(data["nba_news"], 1)]
    return "\n".join(lines)


def weather_text():
    data = actions.run("weather", DOOR)
    found = data["data"] or {}
    if not found.get("days"):
        return f"No forecast yet. {esc(data['error'] or '')}".strip()
    now = found.get("now") or {}
    lines = [f"<b>Now:</b> {now.get('temp')}° {esc(now.get('kind', ''))}"] if now else []
    for day in found["days"]:
        label = datetime.strptime(day["date"], "%Y-%m-%d")
        lines.append(f"{label:%a}: {day['high']}°/{day['low']}° {esc(day['kind'])}, rain {day['rain']}%")
    return "\n".join(lines)


def edit_reply(todo_id, words):
    """Words sent as a reply to a to-do message I sent: change that to-do."""
    try:
        item = actions.run("edit_todo", DOOR, todo_id=todo_id, words=words)
    except (actions.Refused, ValueError) as problem:
        return Reply(f"Not changed: {esc(problem)}")
    return Reply(f"Updated: {esc(item['text'])}" + (f" (due {item['due']})" if item["due"] else ""),
                 tuple(tuple(r) for r in undo_row("todo")), todo=todo_id)


def photo_note(name, caption):
    """A photo I saved gets a note saying where it is, with the caption."""
    actions.run("add_note", DOOR, words=f"[photo {name}] {caption}".strip())
    return Reply("Noted, with the photo.")


def briefing_rows(limit=5, label=str):
    """Buttons under the morning or wrap-up message: tick/star/snooze the first few to-dos, then
    shortcuts. label tidies each to-do's words for its button."""
    rows = list(todos_view(limit=limit, label=label).rows)
    nav = [("📋 All to-dos", "n:t"), ("📖 Reading list", "n:r")]
    if actions.run("list_emails_to_handle", DOOR)["rows"]:
        nav.append(("📧 Email", "n:e"))
    return tuple(rows) + (tuple(nav),)


def reading_view(note="", undo=False):
    """Unread links as text, each with an Open (link) and a Read (mark as read) button."""
    links = actions.run("list_reading", DOOR)
    lines, rows = [esc(note)] if note else [], []
    for number, link in enumerate(links[:MAX_LINKS], 1):
        lines.append(f"{number}. {esc(link['title'])}" + (f" ({esc(link['reason'])})" if link["reason"] else ""))
        rows.append([(f"{number}. 🔗 Open", link["url"]), (f"{number}. ✓ Read", f"r:{link['id']}")])
    if len(links) > MAX_LINKS:
        lines.append(f"…and {len(links) - MAX_LINKS} more in the app.")
    if not links:
        lines.append("Nothing to read.")
    return Reply("\n".join(lines), tuple(tuple(r) for r in rows + (undo_row("read", "m") if undo else [])))


def undo_view():
    """Offer to undo the newest to-do or reading-list change, whoever made it, after a tap."""
    newest = max(((m.last_undo(), back) for m, back in ((todo_list, "t"), (reading_list, "r"))
                  if m.last_undo()), default=None)
    if not newest:
        return Reply("Nothing to undo.")
    (at, what), back = newest
    return Reply(f"Newest change: {esc(what)}", ((("↩ Undo it", f"u:{back}:{int(at * 1000)}"),),))


def todo_reply(added):
    parts = []
    for item in added:
        extra = [f"due {item['due']}"] if item["due"] else []
        extra += [f"#{item['list']}"] if item["list"] else []
        parts.append(esc(item["text"]) + (f" ({esc(', '.join(extra))})" if extra else ""))
    return Reply("Added to-do: " + "; ".join(parts), tuple(tuple(r) for r in undo_row("todo")),
                 todo=added[0]["id"] if len(added) == 1 else None)


def ask_rows(key):
    return ((("To-do", f"p:{key}:t"), ("Note", f"p:{key}:n"), ("Ignore", f"p:{key}:x")),)


def task_view(key, tasks, picked):
    """The checklist: tap a line to untick it, then Add. Nothing is saved until Add."""
    lines = [f"{'☑' if on else '☐'} {esc(task)}" for task, on in zip(tasks, picked)]
    rows = [((f"{'☑' if on else '☐'} {trim(task, 30)}", f"c:{key}:{n}"),)
            for n, (task, on) in enumerate(zip(tasks, picked))]
    count = sum(picked)
    rows.append((((f"Add {count}" if count else "Add"), f"c:{key}:a"), ("Not to-dos", f"c:{key}:x")))
    return Reply("Looks like to-dos. Untick any you don't want:\n" + "\n".join(lines), tuple(rows))


def add_tasks(tasks):
    """Save the ticked lines as to-dos (one undo takes them all back)."""
    try:
        return todo_reply(actions.run("add_todo", DOOR, words="; ".join(tasks)))
    except (actions.Refused, ValueError) as problem:
        return Reply(f"Not saved: {esc(problem)}")


def file_as(choice, text):
    """Save text you picked a button for. The text is data: it is never read as a command."""
    try:
        if choice == "t":
            return todo_reply(actions.run("add_todo", DOOR, words=text))
        if choice == "n":
            actions.run("add_note", DOOR, words=text)
            return Reply("Noted.")
    except (actions.Refused, ValueError) as problem:
        return Reply(f"Not saved: {esc(problem)}")
    return Reply("Ignored. Nothing was saved.")


def respond(text):
    """Sort one message into a Reply. Plain words are not saved: the Reply asks first."""
    text = (text or "").strip()
    if not text:
        return Reply("That one was empty, so nothing was saved.")
    word, _, rest = text.partition(" ")
    command = word.lower().split("@")[0]  # /today@MyBot in a group-style mention
    try:
        if command in ("/start", "/help", "help"):
            return Reply(esc(HELP))
        if command == "/today":
            return Reply(summary_text())
        if command == "/todos":
            return todos_view()
        if command == "/read":
            return reading_view()
        if command == "/undo":
            return undo_view()
        if command == "/reminders":
            return reminders_view()
        if command == "/email":
            return email_view()
        if command == "/hn":
            return Reply(hn_text())
        if command == "/news":
            return Reply(news_text())
        if command == "/wolves":
            return Reply(wolves_text())
        if command == "/weather":
            return Reply(weather_text())
        if command == "/remind" or (command == "remind" and rest.lower().startswith("me")):
            return remind(rest)
        url, reason = reading_list.split_words(text)
        if url:
            item = actions.run("save_link", DOOR, url=url, reason=reason)
            return Reply(f"Saved to read: {esc(item['title'] or reading_list.host(url))}",
                         tuple(tuple(r) for r in undo_row("read", "r")))
        if command in ("todo", "todo:", "t"):
            return todo_reply(actions.run("add_todo", DOOR, words=rest))
        if command in ("note", "note:", "n"):
            actions.run("add_note", DOOR, words=rest)
            return Reply("Noted.")
        tasks = texts.find_tasks(text)
        if tasks:
            return Reply("", tasks=tuple(tasks))
        return Reply("What should I do with this?", ask=True)
    except (actions.Refused, ValueError) as problem:
        return Reply(f"Not saved: {esc(problem)}")


def handle(text):
    """The reply text alone, for callers that only want words."""
    return respond(text).text


def press(data):
    """A button was tapped. Returns (short pop-up note, Reply that replaces the message or None)."""
    kind, _, arg = data.partition(":")
    try:
        if kind in ("d", "s", "z"):
            todo_id = int(arg)
            item = next((i for i in todo_list.load()["items"] if i["id"] == todo_id), None)
            if item is None:
                return "That to-do is gone.", todos_view()
            if kind == "d":
                if item["done"]:
                    return "Already done.", todos_view()
                actions.run("complete_todo", DOOR, todo_id=todo_id)
                note = f"Done: {item['text']}"
            elif kind == "s":
                actions.run("star_todo", DOOR, todo_id=todo_id)
                note = ("Unstarred: " if item["star"] else "Starred: ") + item["text"]
            else:
                actions.run("snooze_todo", DOOR, todo_id=todo_id, days=1)
                note = f"Snoozed until tomorrow: {item['text']}"
            return note[:190], todos_view(note, undo=True)
        if kind == "n":  # a shortcut: a new message, so the briefing stays where it is
            view = (reading_view() if arg == "r" else email_view() if arg == "e"
                    else todos_view())
            return "", view._replace(new=True)
        if kind == "m":
            number, _, what = arg.partition(":")
            item = reminders.get(int(number))
            if item is None:
                return "That reminder is gone.", None
            if what in ("c", "l"):  # c from the "Reminder set" message, l from the list
                actions.run("cancel_reminder", DOOR, reminder_id=item["id"])
                return "Cancelled.", (reminders_view(f"Cancelled: {item['text']}") if what == "l"
                                      else Reply(f"❌ Cancelled: {esc(item['text'])}"))
            if what == "x":
                return "OK.", Reply(f"✓ {esc(item['text'])}")
            if what == "t":
                added = actions.run("add_todo", DOOR, words=re.sub(r"[;#*★]", " ", item["text"]))
                return "Added to your to-dos.", todo_reply(added)
            later = actions.run("snooze_reminder", DOOR, reminder_id=item["id"], minutes=int(what))
            return f"Snoozed until {clock(later['at'])}.", Reply(
                f"💤 {esc(item['text'])}\nI'll remind you again at {clock(later['at'])}.",
                ((("❌ Cancel", f"m:{later['id']}:c"),),))
        if kind == "e":
            action, _, rest = arg.partition(":")
            if action == "l":
                return "", email_view()
            if action == "a":
                added = actions.run("todo_from_email", DOOR, thread=rest)
                return "Added to your to-dos.", email_view(f"Added to-do: {added[0]['text']}")
            if action == "t":
                return email_confirm(rest)
            if action == "y":
                done = actions.run("trash_one_email", "confirmed", thread=rest)
                return "Trashed.", email_view("Trashed. Restore it below if that was a mistake.",
                                              undo=done["stamp"])
            if action == "u":
                done = actions.run("undo_trash", DOOR, stamp=int(rest))
                return "Restored.", email_view(done)
        if kind == "r":
            link_id = int(arg)
            link = next((l for l in actions.run("list_reading", DOOR) if l["id"] == link_id), None)
            if link is None:
                return "Already read, or gone.", reading_view()
            actions.run("mark_link_read", DOOR, link_id=link_id)
            note = f"Read: {link['title']}"
            return note[:190], reading_view(note, undo=True)
        if kind == "u":
            back, _, when = arg.partition(":")
            done = actions.run("undo_change", DOOR, kind="read" if back in "rm" else "todo",
                               stamp=int(when))
            note = f"Undone: {done}"
            return note[:190], (todos_view(note) if back == "l" else reading_view(note) if back == "m"
                                else Reply(esc(note)))
    except actions.Refused as problem:
        return str(problem)[:190], None
    except (KeyError, ValueError, StopIteration):
        pass
    except Exception as problem:  # Gmail or the network failing is not a reason to go quiet
        return f"That didn't work: {problem}"[:190], None
    return "I don't know that button.", None
