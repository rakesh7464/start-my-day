#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["textual>=6,<9"]
# ///
"""Start My Day: a sidebar of views (Home, Today, To-dos, Email, Reading, News and a
four-panel Dashboard) with the chosen one filling the right side.

Narrow terminals (a phone) swap the sidebar for a tab strip.
Run with: uv run --script today_tui.py
"""

import asyncio
import json
import os
import pwd
import re
import signal
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from rich.cells import cell_len
from rich.text import Text
from textual import work
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import (Button, DataTable, Digits, Input, Markdown, OptionList, SelectionList,
                             Static, TextArea)
from textual.widgets.option_list import Option

sys.dont_write_bytecode = True
import art
import actions
import cleanup
import feeds
import mail
import reading_list
import texts
import today
import todo_list
from briefing import BUILT, LINK, events_today, page_path, running, split_page, top_three

BUILD = [today.__file__, "--build"]
PYTHON = "/usr/bin/python3"
LAYOUT_FILE = Path.home() / ".config/today/layout.json"
NARROW = 90  # below this many columns, one panel at a time
SYNC_SECONDS = 2  # how often to look for changes made by the phone bot, schedules or Claude
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

# Catppuccin Mocha, for text drawn in Python. Layout colours come from the theme in CSS.
MUTED, LABEL, KEY, ACCENT = "#6c7086", "#94e2d5", "#89b4fa", "#cba6f7"
OK, WARN, ERROR, DIM = "#a6e3a1", "#f9e2af", "#f38ba8", "#45475a"

ASCII = os.environ.get("TODAY_ASCII") == "1"
MOTION = os.environ.get("TODAY_MOTION") != "0"
# every view: number key, title, sidebar glyph, short name for the phone's tab strip
VIEWS = {
    "home": ("1", "Home", "H" if ASCII else "⌂", "Home"),
    "today": ("2", "Today", "T" if ASCII else "◷", "Day"),
    "todos": ("3", "To-dos", "+" if ASCII else "✓", "To-do"),
    "email": ("4", "Email", "@" if ASCII else "✉", "Mail"),
    "reading": ("5", "Reading", "=" if ASCII else "≡", "Read"),
    "news": ("6", "News", "N" if ASCII else "✦", "News"),
    "dashboard": ("7", "Dashboard", "#" if ASCII else "▦", "Dash"),
    "runs": ("8", "Runs", "R" if ASCII else "↻", "Runs"),
}
PANELS = ("today", "todos", "reading", "email")  # the four cards of the Dashboard
FOCUS_TARGET = {"home": "#home", "today": "#today-scroll", "todos": "#list", "reading": "#links",
                "email": "#mail", "news": "#hn", "dashboard": None, "runs": "#runs-scroll"}
LEFT = ("today", "reading")
COMMANDS = {
    "/todo": "add: /todo call dentist fri #home",
    "/wait": "track something you're waiting on",
    "/read": "save a link to read later: /read https://… why",
    "/delete": "delete what is marked",
    "/undo": "undo the last change",
    "/refresh": "pull in the latest calendar, email, weather and news",
    "/sync": "the same as /refresh",
    "/layout": "reset panel sizes",
    "/home": "the Home screen",
    "/news": "Hacker News, ZeroHedge, the Wolves and NBA news",
    "/keys": "every key",
    "/quit": "close the app",
}
HELP = """\
VIEWS
  1-8     Home, Today, To-dos, Email, Reading,
          News, Dashboard, Runs
  tab     between the sidebar and a view
  m       hide / show the sidebar
  [  ]    narrower / wider sidebar
          (left side on the Dashboard)
  {  }    shorter / taller top panel
  =       reset sizes (or drag the gaps)
  click a Home card to open its view
NEWS (Hacker News, ZeroHedge, Wolves, NBA)
  enter   open the story or game
  c       open its comments (Hacker News)
TO-DOS
  a       add (fri, #home, *, a; b)
          (in Reading: save a link)
  l       save a link to read later (or /read)
  p       paste texts: only the to-dos are offered
  space   done
  enter   all actions (or tap)
  e f z   edit, star, snooze
  x       delete
  v  d    mark several, delete them
EMAIL
  enter   open a group / mark an email
  space   mark
  s       mark all trash candidates
  o  d    open in Gmail, delete marked
ANYWHERE
  /       command
  u  r    undo, refresh (latest calendar, email, news)
  ?  q    keys, quit
ADDING
  call dentist fri #home *
  milk; eggs; stamps   several
  fri, 12/4, next week due date
  every wed            repeats
  #home                list
  *                    Top 3
  /wait refund         days waiting
  /todo #home          that list only"""


def fit(words, width, style=""):
    piece = Text(words, style=style)
    piece.truncate(max(1, width), overflow="ellipsis")
    return piece


def due_label(iso):
    """(words, colour) for a due date."""
    days = (date.fromisoformat(iso) - date.today()).days
    if days < 0:
        return f"{-days}d late", ERROR
    if days == 0:
        return "today", WARN
    if days == 1:
        return "tomorrow", ""
    day = date.fromisoformat(iso)
    return (f"{day:%a}" if days < 7 else f"{day:%b} {day.day}"), ""


def handle_label(count):
    """The words after an important-email count."""
    return "email to handle" if count == 1 else "emails to handle"


def run_words(action, note):
    """A run's stored note in plain words, for the Runs view."""
    try:
        data = json.loads(note)
    except ValueError:
        data = None
        if note.startswith(("[{", '{"')):
            # actions.short() cut the JSON off: keep the values that can still be read
            fields, texts = {}, []
            for key, string, bare in re.findall(
                    r'"(\w+)": (?:"((?:[^"\\]|\\u[0-9a-fA-F]{4}|\\["\\/bfnrt])*)|(\d+|true|false))', note):
                value = json.loads(bare or f'"{string}"', strict=False)
                if isinstance(value, str):
                    value = value.encode("utf-8", "ignore").decode()  # half an emoji
                fields.setdefault(key, value)
                if key == "text":
                    texts.append(value)
            if action == "add_todo" and texts:
                return " ".join(f"Added: {', '.join(texts).rstrip('…')}…".splitlines())
            if not fields.keys() & {"text", "title", "url", "trashed"}:
                return "…"
            data = fields
    if not isinstance(data, (dict, list)):
        return " ".join(note.splitlines())
    items = [i for i in (data if isinstance(data, list) else [data]) if isinstance(i, dict)]
    item = items[0] if items else {}
    name = item.get("text") or item.get("title") or reading_list.host(item.get("url") or "")
    if "failed" in item:
        words = str(item["failed"])
    elif action == "trash_email" and "trashed" in item:
        trashed = item["trashed"]
        words = f"Trashed {len(trashed) if isinstance(trashed, list) else trashed}"
        if "asked" in item:
            words += f" of {item['asked']}"
        if item.get("error"):
            words += f": {item['error']}"
    elif action == "add_todo" and name:
        words = "Added: " + ", ".join(i.get("text", "") for i in items)
    elif action == "complete_todo" and name:
        words = f"Done: {name}"
    elif action == "star_todo" and name:
        starred = {True: "Starred", False: "Unstarred"}.get(item.get("star"), "Star changed")
        words = f"{starred}: {name}"
    elif action == "snooze_todo" and "until" in item:
        words = f"Snoozed #{item.get('id')} to {item['until']}"
    elif action == "save_link" and name:
        words = f"Saved: {name}"
    elif action == "mark_link_read" and "id" in item:
        words = f"Marked link #{item['id']} {'read' if item.get('read') else 'unread'}"
    elif action == "add_note" and "saved" in item:
        words = "Note saved"
    else:
        words = name or "…"
    return " ".join(words.splitlines())


def short_date(iso):
    day = date.fromisoformat(iso)
    return f"{day:%b} {day.day}"


def mail_data():
    """Return (rows, notes, {sender: group}, important thread IDs, my address).

    Rows are section heads, sender groups and emails; notes go under the table.
    """
    rows, notes, groups, important, me = [], [], {}, set(), ""
    now = f"{datetime.now():%Y-%m-%d}"

    def head(words, day):
        rows.append({"kind": "head", "text": words if day in (now, None) else f"{words} · {day}"})

    def email(item, group=None):
        rows.append({"kind": "email", "thread": item["thread"], "group": group,
                     "address": item.get("who") or group or "",
                     "who": mail.plain(item.get("who") or group or "?"),
                     "subject": mail.plain(item["subject"]) or "(no subject)",
                     "when": item["when"]})

    handle = cleanup.load(mail.HANDLE)
    if handle:
        me = handle["me"]
        gone = cleanup.trashed_since(handle["date"])
        shown = [item for item in handle["rows"] if item["thread"] not in gone]
        if shown:
            head("TO HANDLE", handle["date"])
        for item in shown:
            email(item)
            important.add(item["thread"])
    else:
        notes.append("No to-handle list yet. Press r to refresh.")

    pending = cleanup.load(cleanup.PENDING)
    if not pending or "total" not in pending:
        notes.append("No unread list yet. Press r to refresh.")
        return rows, notes, groups, important, me
    pending, me = cleanup.visible(pending), pending["me"]
    # a thread already shown under TO HANDLE is not listed again
    kept = [item for item in pending["important"] if item["thread"] not in important]
    if kept:
        head("UNREAD, KEEP", pending["date"])
    for item in kept:
        email(item)
        important.add(item["thread"])
    if pending["groups"]:
        head("TRASH CANDIDATES", pending["date"])
    for group in pending["groups"]:
        groups[group["sender"]] = group
        rows.append({"kind": "group", "group": group["sender"]})
        for item in group["rows"]:
            email(item, group["sender"])
    if pending["waiting"]:
        notes.append(f"{pending['waiting']} more wait for a later list")
    if not pending["complete"]:
        notes.append("some older mail could not be listed")
    unsure = sum(pending["unsure"].values())
    if unsure:
        notes.append(f"{unsure} unsure, kept")
    return rows, notes, groups, important, me


def clock(minutes):
    hour, minute = divmod(minutes, 60)
    return f"{hour % 12 or 12}:{minute:02d}{'a' if hour < 12 else 'p'}"


def refresh_problem(output):
    """A plain-English reason a refresh failed, with what to do about it."""
    text = output.lower()
    if "gmail sign-in" in text:
        return "Gmail needs signing in again. Run: python3 cleanup.py login"
    if "login" in text or "setup-token" in text or "authenticat" in text:
        return "Claude's sign-in has expired. In a terminal run: claude, then /login. Then press r."
    if "calendar not read" in text or "was not fully searched" in text or "/mcp" in text:
        return "Google Calendar or Gmail isn't connected. In a terminal run: claude, then /mcp."
    if "timed out" in text or "timeout" in text:
        return "It took too long; the network may be slow. Press r to try again."
    return output.strip()[-200:] or "Refresh failed. Press r to try again."


def find_command(word):
    """The command a word stands for; any unique start of one works, such as /un."""
    if word in COMMANDS:
        return word
    found = [name for name in COMMANDS if name.startswith(word)]
    return found[0] if len(found) == 1 else None


class Confirm(ModalScreen):
    CSS = """
    Confirm { align: center middle; background: $background 60%; }
    #box { width: 100%; max-width: 64; height: auto; max-height: 100%;
           border: round $warning; background: $surface; border-title-color: $warning; }
    #box VerticalScroll { height: auto; max-height: 24; padding: 0 1; }
    #box Horizontal { height: auto; align: center middle; margin-top: 1; }
    #box Button { margin: 0 1; min-width: 12; }
    """
    BINDINGS = [Binding("escape", "dismiss(False)", "Cancel"), Binding("q", "dismiss(False)")]

    def __init__(self, words, yes=None, no="Cancel", title=""):
        super().__init__()
        self.words, self.yes, self.no, self.title = words, yes, no, title

    def compose(self):
        with Vertical(id="box") as box:
            box.border_title = self.title
            with VerticalScroll():
                yield Static(Text(self.words))
            with Horizontal():
                yield Button(self.no, id="no", compact=True)
                if self.yes:
                    yield Button(self.yes, id="yes", variant="error", compact=True)

    def on_mount(self):
        self.query_one("#no").focus()

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(event.button.id == "yes")


class PasteSheet(ModalScreen):
    """Paste some text; the lines that look like tasks come back as a checklist to confirm."""
    CSS = """
    PasteSheet { align: center middle; background: $background 60%; }
    #paste { width: 100%; max-width: 72; height: auto; max-height: 100%;
             border: round $accent; background: $surface; border-title-color: $accent; }
    #paste TextArea { height: 10; margin: 0 1; }
    #paste SelectionList { height: auto; max-height: 14; margin: 0 1; }
    #paste Static { margin: 0 1; color: $text-muted; }
    #paste Horizontal { height: auto; align: center middle; margin-top: 1; }
    #paste Button { margin: 0 1; min-width: 12; }
    """
    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def compose(self):
        with Vertical(id="paste") as box:
            box.border_title = "Paste texts"
            yield Static("Paste the messages, then Find. Chat that isn't a task is skipped.", id="hint")
            yield TextArea(id="words")
            yield SelectionList(id="found")
            with Horizontal():
                yield Button("Cancel", id="cancel", compact=True)
                yield Button("Find to-dos", id="find", variant="primary", compact=True)
                yield Button("Add", id="add", variant="success", compact=True)

    def on_mount(self):
        self.query_one("#found").display = False
        self.query_one("#add").display = False
        self.query_one("#words").focus()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "cancel":
            self.dismiss(None)
        elif event.button.id == "find":
            tasks = texts.find_tasks(self.query_one("#words", TextArea).text)
            hint = self.query_one("#hint", Static)
            if not tasks:
                hint.update("No to-dos spotted in that. Edit the text or Cancel.")
                return
            found = self.query_one("#found", SelectionList)
            found.clear_options()
            found.add_options([(task, task, True) for task in tasks])
            self.query_one("#words").display = False
            found.display = True
            self.query_one("#find").display = False
            self.query_one("#add").display = True
            hint.update("Untick any you don't want (space), then Add.")
            found.focus()
        else:
            self.dismiss(list(self.query_one("#found", SelectionList).selected))


class ItemSheet(ModalScreen):
    """Everything you can do with one to-do: opens on Enter or a tap."""
    CSS = """
    ItemSheet { align: center middle; background: $background 60%; }
    #sheet { width: 100%; max-width: 50; height: auto; border: round $accent;
             background: $surface; padding: 0 1; border-title-color: $accent; }
    #sheet Static { margin-bottom: 1; }
    #sheet Button { width: 100%; margin: 0; }
    """
    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]

    def __init__(self, item):
        super().__init__()
        self.item = item

    def compose(self):
        item = self.item
        details = [f"#{item['list']}"] if item["list"] else []
        if item["every"]:
            details.append(f"every {item['every']}")
        if item["due"]:
            details.append(f"due {due_label(item['due'])[0]}")
        details.append("from your texts" if item["from"] == "text" else f"added {item['added']}")
        with Vertical(id="sheet") as sheet:
            sheet.border_title = "To-do"
            yield Static(Text.assemble((item["text"], "bold"), "\n", (" · ".join(details), MUTED)))
            if item["done"]:
                yield Button("Not done", id="done", compact=True)
            else:
                yield Button("Done" + ("  (moves to its next date)" if item["every"] else ""),
                             id="done", variant="success", compact=True)
            yield Button("Edit", id="edit", compact=True)
            yield Button("Unstar" if item["star"] else "Star into Top 3", id="star", compact=True)
            if not item["done"]:
                yield Button("Snooze until tomorrow", id="tomorrow", compact=True)
                yield Button("Snooze until next week", id="nextweek", compact=True)
            yield Button("Delete", id="delete", variant="error", compact=True)
            yield Button("Close", id="close", compact=True)

    def on_mount(self):
        self.query_one("#done").focus()

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(None if event.button.id == "close" else event.button.id)


class Panel(Vertical):
    """A card with its title in the top border and its counts in the bottom one."""

    def __init__(self, name, *children):
        super().__init__(*children, id=name)
        self.border_title = VIEWS[name][1]

    def on_click(self, event):
        if event.chain == 2 and event.y == 0 and self.app.view == "dashboard":
            self.app.action_show(self.id)  # double-click a Dashboard title to open that view


class Card(Static):
    """A Home card. A click opens its view."""

    def __init__(self, id, target, section=None):
        super().__init__(id=id, classes="card")
        self.target, self.section = target, section

    def on_click(self, event):
        event.stop()
        self.app.action_show(self.target)
        if self.section:
            self.app.go_to_section(self.section)


class Divider(Widget):
    """The gap between two panels. Drag it to resize them."""
    DEFAULT_CSS = """
    Divider { color: $surface-lighten-2; }
    Divider.across { width: 1fr; height: 1; }
    Divider.down { width: 1; height: 1fr; }
    Divider:hover, Divider.dragging { color: $accent; background: $accent 15%; }
    """
    dragging = False

    def __init__(self, id, down):
        super().__init__(id=id, classes="down" if down else "across")
        self.down = down

    def render(self):
        width, height = self.size
        if self.down:
            middle = height // 2
            return Text("\n".join("┃" if abs(row - middle) <= 1 else " " for row in range(height)))
        grip = "━━━"
        return Text(" " * ((width - len(grip)) // 2) + grip)

    def on_mouse_down(self, event):
        self.dragging = True
        self.add_class("dragging")
        self.capture_mouse()

    def on_mouse_move(self, event):
        if self.dragging:
            self.app.drag(self.id, event.screen_x, event.screen_y)

    def on_mouse_up(self, event):
        if self.dragging:
            self.dragging = False
            self.remove_class("dragging")
            self.release_mouse()
            self.app.save_layout()


class LinkList(OptionList):
    """The reading list: Enter or o opens, space marks read, x removes."""
    BINDINGS = [
        Binding("o", "app.open", "Open", show=False),
        Binding("space", "app.toggle", "Read", show=False),
        Binding("x", "app.remove", "Remove", show=False),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class Table(DataTable):
    """A table in a panel. Its keys work only while it has focus, so typing is never taken."""
    BINDINGS = [
        Binding("space", "app.toggle", "Tick", show=False),
        Binding("o", "app.open", "Open", show=False),
        Binding("c", "app.comments", "Comments", show=False),
        Binding("e", "app.edit", "Edit", show=False),
        Binding("f", "app.star", "Star", show=False),
        Binding("z", "app.snooze", "Snooze", show=False),
        Binding("x", "app.remove", "Delete", show=False),
        Binding("v", "app.mark", "Mark", show=False),
        Binding("s", "app.select_junk", "Mark junk", show=False),
        Binding("d", "app.delete", "Delete marked", show=False),
        Binding("right", "app.fold(True)", "Open group", show=False),
        Binding("left", "app.fold(False)", "Close group", show=False),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]

    def __init__(self, id):
        super().__init__(id=id, cursor_type="row", show_cursor=True)
        self.kinds = []  # what each row is; "head" rows are skipped by the cursor
        self.last_row = 0

    def on_resize(self, event):
        """The News table is drawn to fit its width: draw it again once it has its real size
        (it is drawn while hidden, at no width, when another view is showing)."""
        if self.id == "hn" and event.size.width and self.app.screen_stack:
            self.app.call_after_refresh(self.app.show_news)

    async def _on_click(self, event):
        """One tap acts on a row, as on a phone; DataTable alone wants two.

        DataTable's own click handler runs after this one. Moving the cursor here first makes it
        see a click on the highlighted row, which it treats as a selection.
        """
        row = event.style.meta.get("row")
        if row is not None and 0 <= row < len(self.kinds) and self.kinds[row] != "head":
            self.move_cursor(row=row, column=event.style.meta.get("column", 0), animate=False)


def first_name():
    try:
        return pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].split()[0]
    except (KeyError, IndexError):
        return ""


def on_mac():
    return sys.platform == "darwin"


def in_remote_rex():
    # a Rex session on the VM: a Rex app on the Mac is showing this terminal
    return not on_mac() and bool(os.environ.get("REX_BLOCK"))


def rex_open_url(url):
    """Ask the Rex app showing this session to open url in its browser. Needs the app's Remote Control on."""
    rex = os.path.join(os.environ.get("REX_BIN_DIR") or os.path.expanduser("~/.local/bin"), "rex")

    def app_clients(*scope):
        try:
            out = subprocess.run([rex, "client", "ls", *scope, "--json"], capture_output=True, text=True, timeout=5)
            clients = json.loads(out.stdout or "{}").get("clients") or []
            return [c["client_id"] for c in clients if (c.get("info") or {}).get("kind") == "app"]
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError, KeyError, TypeError):
            return []

    for client in app_clients("-s", os.environ["REX_BLOCK"]) or app_clients():
        try:
            done = subprocess.run([rex, "-C", client, "do", "client.url.open", f"url={url}"],
                                  capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return True
    return False


class Today(App):
    CSS = """
    Screen { layout: vertical; background: $background; }

    #topbar { height: 1; background: $surface; padding: 0 1; }
    #tabs { height: 1; padding: 0; display: none; background: $background; }

    #body { height: 1fr; }
    #sidebar { width: 24; height: 1fr; padding: 0 0 0 1; }
    #nav { height: 1fr; border: round $surface-lighten-2; background: $background; padding: 0;
           border-title-color: $text-muted; }
    #nav:focus { border: round $accent; }
    #nav > .option-list--option-highlighted { background: $surface; text-style: none; }
    #nav:focus > .option-list--option-highlighted { background: $accent 30%; text-style: none; }
    #side-weather { height: auto; padding: 0 1; color: $text-muted; }
    #main { width: 1fr; height: 1fr; }

    #board { height: 1fr; padding: 0 1 0 0; }
    .column { width: 1fr; height: 1fr; }
    Panel { border: round $surface-lighten-2; border-title-color: $text-muted;
            border-subtitle-color: $text-muted; padding: 0 1; height: 1fr; background: $background; }
    Panel:focus-within { border: round $accent; border-title-color: $background;
                         border-title-background: $accent; border-title-style: bold; }
    #news, #runs { margin-right: 1; }
    #runs-scroll { height: 1fr; }
    #runs-text { text-overflow: ellipsis; }  /* one line a run, cut at whatever width it has */

    #home { height: 1fr; padding: 0 2 0 1; scrollbar-size-vertical: 1; }
    #hero { width: 100%; height: auto; content-align: center top; margin-bottom: 1; }
    .row { height: auto; width: 100%; margin-bottom: 1; }
    #hello { width: 1fr; height: auto; }
    #clock { width: auto; color: $accent; margin-right: 2; }
    #greeting { width: 1fr; height: auto; padding-top: 0; }
    #weather { width: auto; height: auto; }
    .day { width: 14; height: 5; border: round $surface-lighten-2; padding: 0 1; margin-left: 1;
           content-align: center middle; text-align: center; }
    .day.now { border: round $warning; }
    .card { width: 1fr; height: auto; min-height: 6; border: round $surface-lighten-2;
            background: $surface 40%; padding: 0 1; margin-right: 1; border-title-color: $accent; }
    .card:hover { border: round $accent; background: $surface; }
    #card-news { width: 100%; margin-right: 0; }
    #card-wolves { width: 2fr; }
    #card-nba { width: 3fr; }
    #home.narrow .row { layout: vertical; }
    #home.narrow .card { width: 100%; margin: 0 0 1 0; }
    #home.narrow .day { width: 1fr; margin: 0; }
    #home.narrow #weather { width: 100%; }

    DataTable { height: 1fr; background: transparent; scrollbar-size-vertical: 1; }
    DataTable > .datatable--header { background: transparent; color: $text-muted; text-style: bold; }
    DataTable > .datatable--cursor { background: $surface; color: $foreground; text-style: none; }
    DataTable:focus > .datatable--cursor { background: $accent 30%; color: $foreground; text-style: none; }
    DataTable > .datatable--hover { background: $boost; }
    DataTable > .datatable--header-hover { background: transparent; }

    #add { border: none; background: $surface; height: 1; padding: 0 1; margin-bottom: 1; }
    #add:focus { background: $accent 20%; }
    #add.editing { background: $warning 20%; }
    #todo-alert { height: auto; }

    #toolbar { height: 1; margin-bottom: 1; }
    #toolbar Button { margin-right: 1; min-width: 0; width: auto; }
    #mail-preview { height: 3; border-top: solid $surface-lighten-1; padding: 0; }
    #mail-notes { height: auto; color: $text-muted; }

    VerticalScroll { scrollbar-size-vertical: 1; }
    Markdown { margin: 0; padding: 0; background: transparent; }
    MarkdownH2, MarkdownH3 { color: $accent; text-style: bold; margin: 1 0 0 0; padding: 0;
                             border: none; background: transparent; content-align: left top; }
    MarkdownListItem MarkdownParagraph { margin: 0; }
    MarkdownBulletList, MarkdownOrderedList { margin: 0 0 1 0; }
    MarkdownBullet { color: $text-muted; }
    #links { height: 1fr; border: none; padding: 0; background: transparent; }
    #links > .option-list--option-highlighted { background: transparent; }
    #links:focus > .option-list--option-highlighted { background: $accent 30%; text-style: none; }

    #commands { height: auto; max-height: 9; border: round $accent; display: none;
                margin: 0 1; background: $surface; }
    #statusbar { height: 1; background: $surface; }
    #mode { width: auto; padding: 0 1; background: $accent; color: $background; text-style: bold; }
    #keys { width: 1fr; padding: 0 1; color: $text-muted; }
    #prompt { width: 1fr; border: none; height: 1; padding: 0 1; background: $surface; display: none; }
    #sync { width: auto; padding: 0 1; color: $text-muted; }
    ToastRack { align: right top; }
    """
    BINDINGS = [
        *[Binding(number, f"show('{name}')", show=False) for name, (number, *_) in VIEWS.items()],
        Binding("a", "add", show=False),
        Binding("p", "paste", show=False),
        Binding("l", "save_link", show=False),
        Binding("slash", "command", show=False),
        Binding("u", "undo", show=False),
        Binding("r", "refresh", show=False),
        Binding("m", "sidebar", show=False),
        Binding("left_square_bracket", "resize('left', -4)", show=False),
        Binding("right_square_bracket", "resize('left', 4)", show=False),
        Binding("left_curly_bracket", "resize('top', -2)", show=False),
        Binding("right_curly_bracket", "resize('top', 2)", show=False),
        Binding("equals_sign", "reset_layout", show=False),
        Binding("question_mark", "keys", show=False),
        Binding("q", "quit", show=False),
        Binding("escape", "back", show=False),
    ]
    ENABLE_COMMAND_PALETTE = False
    building = None
    spinner = None
    job = False  # an email delete or undo in progress
    editing = None  # the to-do being edited in the add field
    only = None  # show only this list
    view = "home"  # what the right side shows
    current = "todos"  # the Dashboard panel with focus
    narrow = False
    spin = 0
    frame = 0
    typing_in = ""
    fetching = False

    def __init__(self):
        super().__init__()
        self.todo_rows, self.marked_todos = [], set()
        self.todo_counts = {"open": 0, "overdue": 0, "today": 0, "snoozed": 0, "lists": {}}
        self.done_today = 0
        self.mail_rows, self.mail_notes, self.groups, self.important, self.me = [], [], {}, set(), ""
        self.shown_mail, self.open_groups = [], set()
        self.marked, self.marked_groups = set(), set()
        self.links, self.events, self.built, self.reading = [], [], None, ""
        self.page_words = ""
        self.top3, self.stories, self.feeds = [], [], feeds.load()
        self.news_rows = []  # what each row of the News table opens (None for headings)
        self.who = first_name()
        self.sizes = {"left": None, "today": None, "todos": None, "sidebar": None,
                      "sidebar_hidden": False}
        try:
            saved = json.loads(LAYOUT_FILE.read_text())
            self.sizes.update({k: v for k, v in saved.items() if k in self.sizes})
        except (OSError, ValueError, AttributeError):
            pass

    @property
    def home(self):
        return self.screen_stack[0]  # the main screen, even while a sheet is open

    def check_action(self, action, parameters):
        focused = self.focused
        if isinstance(focused, Input) and action != "back":
            return False  # these keys type into the field instead
        if action == "open":
            return focused is not None and focused.id in ("mail", "links", "hn")
        if action == "comments":
            return focused is not None and focused.id == "hn"
        if action == "remove":
            return focused is not None and focused.id in ("list", "links")
        if action in ("edit", "star", "snooze", "mark"):
            return focused is not None and focused.id == "list"
        if action in ("select_junk", "fold"):
            return focused is not None and focused.id == "mail"
        return True

    def compose(self):
        yield Static(id="topbar")
        yield Static(id="tabs")
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield OptionList(id="nav")
                yield Static(id="side-weather")
            yield Divider("div-side", down=True)
            with Vertical(id="main"):
                with VerticalScroll(id="home", can_focus=True):
                    yield Static(id="hero")
                    with Horizontal(classes="row"):
                        with Horizontal(id="hello"):
                            yield Digits(id="clock")
                            yield Static(id="greeting")
                        with Horizontal(id="weather"):
                            for index in range(3):
                                yield Static(id=f"day{index}", classes="day")
                    with Horizontal(classes="row"):
                        yield Card("card-top3", "todos")
                        yield Card("card-day", "todos")
                        yield Card("card-inbox", "email")
                    with Horizontal(classes="row"):
                        yield Card("card-wolves", "news", "wolves")
                        yield Card("card-nba", "news", "nba")
                    with Horizontal(classes="row"):
                        yield Card("card-news", "news")
                with Panel("news"):
                    yield Table("hn")
                with Panel("runs"):
                    with VerticalScroll(id="runs-scroll", can_focus=True):
                        yield Static(id="runs-text")
                with Horizontal(id="board"):
                    with Vertical(id="left", classes="column"):
                        with Panel("today"):
                            with VerticalScroll(id="today-scroll", can_focus=True):
                                yield Markdown(id="schedule-text", open_links=False)
                        yield Divider("div-left", down=False)
                        with Panel("reading"):
                            yield LinkList(id="links")
                    yield Divider("div-cols", down=True)
                    with Vertical(id="right", classes="column"):
                        with Panel("todos"):
                            yield Input(placeholder="+ Add a to-do…   fri · #home · * · milk; eggs",
                                        id="add", select_on_focus=False)
                            yield Static(id="todo-alert")
                            yield Table("list")
                        yield Divider("div-right", down=False)
                        with Panel("email"):
                            with Horizontal(id="toolbar"):
                                yield Button("Mark junk", id="select-junk", compact=True)
                                yield Button("Delete", id="delete-marked", variant="error",
                                             compact=True)
                                yield Button("Undo", id="undo-last", compact=True)
                            yield Table("mail")
                            yield Static(id="mail-preview")
                            yield Static(id="mail-notes")
        yield OptionList(id="commands")
        with Horizontal(id="statusbar"):
            yield Static(id="mode")
            yield Static(id="keys")
            yield Input(id="prompt", select_on_focus=False)
            yield Static(id="sync")

    def on_mount(self):
        self.theme = "catppuccin-mocha"
        for button in self.query("#toolbar Button"):
            button.can_focus = False  # a click keeps focus on the table
        self.query_one("#card-top3").border_title = "Top 3"
        self.query_one("#card-day").border_title = "Today's to-dos"
        self.query_one("#card-inbox").border_title = "Inbox"
        self.query_one("#card-news").border_title = "News"
        self.query_one("#card-wolves").border_title = "Timberwolves"
        self.query_one("#card-nba").border_title = "NBA news"
        self.query_one("#nav").border_title = "Start My Day"
        self.layout_for(self.size.width)
        self.show_page()
        self.show_feeds()
        self.query_one("#home").focus()
        self.seen = self.data_stamp()
        self.set_interval(SYNC_SECONDS, self.sync_changes)
        self.set_interval(60, self.tick_minute)  # clock, greeting and "late" labels follow the time
        if MOTION:
            self.set_interval(2, self.animate)
        self.set_interval(5 * 60, self.refresh_feeds)  # only stale feeds are fetched
        self.refresh_feeds()
        if cleanup.busy():
            self.notify("An email delete or undo is still running.")
        path = page_path()
        # a page with warnings is incomplete, so try again
        if not path.exists() or path.read_text().startswith("> **Warning"):
            self.action_refresh()

    def data_stamp(self):
        """When the shared data files last changed, so edits made elsewhere show up here."""
        files = (todo_list.STORE, reading_list.STORE, mail.HANDLE)
        return tuple(path.stat().st_mtime_ns if path.exists() else 0 for path in files)

    def sync_changes(self):
        """Redraw when the to-dos, reading list or emails to handle changed outside this screen
        (the Telegram bot, a schedule, Claude). A dialog being open waits until it closes."""
        stamp = self.data_stamp()
        if stamp != self.seen and len(self.screen_stack) == 1:
            self.seen = stamp
            self.redraw_tables()

    def tick_minute(self):
        self.show_top()
        self.show_home()
        if self.view == "runs":
            self.show_runs()

    def animate(self):
        if self.view == "home" and len(self.screen_stack) == 1:
            self.frame += 1
            self.show_hero()

    # ----- layout

    def on_resize(self, event):
        self.layout_for(event.size.width)

    def layout_for(self, width):
        self.narrow = width < NARROW
        self.apply_layout()

    @property
    def grid(self):
        """True when the Dashboard shows all four panels."""
        return self.view == "dashboard" and not self.narrow

    def apply_layout(self):
        """Show the chosen view: Home, Hacker News, one panel, or the four-panel Dashboard."""
        home, view = self.home, self.view
        sidebar = not self.narrow and not self.sizes["sidebar_hidden"]
        home.query_one("#sidebar").display = home.query_one("#div-side").display = sidebar
        home.query_one("#sidebar").styles.width = self.sizes["sidebar"] or 24
        home.query_one("#tabs").display = self.narrow
        home.query_one("#home").display = view == "home"
        home.query_one("#home").set_class(self.narrow, "narrow")
        home.query_one("#news").display = view == "news"
        home.query_one("#runs").display = view == "runs"
        board = home.query_one("#board")
        board.display = view in PANELS or view == "dashboard"
        board.styles.padding = (0, 1 if not sidebar else 1, 0, 1 if not sidebar else 0)
        if view in PANELS:
            self.current = view
        for divider in ("#div-left", "#div-cols", "#div-right"):
            home.query_one(divider).display = self.grid
        left, right = home.query_one("#left"), home.query_one("#right")
        if not self.grid:
            left.display = self.current in LEFT
            right.display = not left.display
            left.styles.width = right.styles.width = "1fr"
            for name in PANELS:
                panel = home.query_one(f"#{name}")
                panel.display = name == self.current
                panel.styles.height = "1fr"
        else:
            left.display = right.display = True
            for name in PANELS:
                home.query_one(f"#{name}").display = True
            sizes = self.sizes
            left.styles.width = sizes["left"] or "2fr"
            right.styles.width = "1fr" if sizes["left"] else "3fr"
            home.query_one("#today").styles.height = sizes["today"] or "3fr"
            home.query_one("#reading").styles.height = "1fr" if sizes["today"] else "2fr"
            home.query_one("#todos").styles.height = sizes["todos"] or "2fr"
            home.query_one("#email").styles.height = "1fr" if sizes["todos"] else "3fr"
        self.show_tabs()
        self.call_after_refresh(self.redraw_tables)

    def drag(self, divider, x, y):
        home = self.home
        board, left, right = home.query_one("#board"), home.query_one("#left"), home.query_one("#right")
        if divider == "div-side":
            self.sizes["sidebar"] = max(14, min(x - home.query_one("#sidebar").region.x, 40))
        elif divider == "div-cols":
            self.sizes["left"] = max(24, min(x - left.region.x, board.size.width - 36))
        elif divider == "div-left":
            top = home.query_one("#today").region.y
            self.sizes["today"] = max(5, min(y - top, left.size.height - 6))
        elif divider == "div-right":
            top = home.query_one("#todos").region.y
            self.sizes["todos"] = max(7, min(y - top, right.size.height - 8))
        self.apply_layout()

    def action_resize(self, which, step):
        home = self.home
        if which == "left" and not self.grid:
            if self.narrow or self.sizes["sidebar_hidden"]:
                return
            side = home.query_one("#sidebar")
            self.drag("div-side", side.region.x + side.outer_size.width + step, 0)
        elif which == "left":
            left = home.query_one("#left")
            now = self.sizes["left"] or left.size.width
            self.drag("div-cols", left.region.x + now + step, 0)
        elif self.grid:
            name = "today" if self.current in LEFT else "todos"
            panel = home.query_one(f"#{name}")
            now = self.sizes[name] or panel.outer_size.height
            self.drag("div-left" if name == "today" else "div-right", 0, panel.region.y + now + step)
        else:
            self.notify("Panel heights change on the Dashboard (7).")
            return
        self.save_layout()

    def action_reset_layout(self):
        self.sizes = {"left": None, "today": None, "todos": None, "sidebar": None,
                      "sidebar_hidden": False}
        self.save_layout()
        self.apply_layout()

    def save_layout(self):
        try:
            LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAYOUT_FILE.write_text(json.dumps(self.sizes))
            LAYOUT_FILE.chmod(0o600)
        except OSError:
            pass

    def action_sidebar(self):
        if self.narrow:
            return
        self.sizes["sidebar_hidden"] = not self.sizes["sidebar_hidden"]
        self.save_layout()
        self.apply_layout()

    def badges(self):
        return {"todos": self.todo_counts["open"],
                "email": sum(r["kind"] == "email" for r in self.mail_rows),
                "reading": len(self.links), "news": len(self.stories)}

    def show_tabs(self):
        """The sidebar on wide screens, the tab strip on narrow ones."""
        home, badges = self.home, self.badges()
        nav = home.query_one("#nav", OptionList)
        width = max(10, (self.sizes["sidebar"] or 24) - 5)
        options = []
        for name, (number, title, glyph, _) in VIEWS.items():
            count = str(badges[name]) if badges.get(name) else ""
            label = Text.assemble((f"{glyph} ", ACCENT if name == self.view else MUTED),
                                  (title, "bold" if name == self.view else ""))
            label.truncate(width - len(count) - 1, overflow="ellipsis")
            label.pad_right(width - label.cell_len - len(count))
            label.append(count, MUTED)
            options.append(Option(label, id=name))
        at = nav.highlighted
        nav.clear_options()
        nav.add_options(options)
        nav.highlighted = list(VIEWS).index(self.view) if at is None or not nav.has_focus else at
        tabs = []
        for name, (number, title, glyph, short) in VIEWS.items():
            if self.size.width < 60:
                label = f"{glyph} {short}" if name == self.view else glyph
            else:
                label = f"{glyph} {short}"
            style = f"bold {ACCENT} underline" if name == self.view else MUTED
            # the spaces either side are part of the tap target, so a glyph is easy to hit
            tabs.append(f"[@click=app.show('{name}')] [{style}]{escape(label)}[/] [/]")
        home.query_one("#tabs", Static).update("".join(tabs))
        self.show_keys()

    def on_descendant_focus(self, event):
        for node in event.widget.ancestors_with_self:
            if isinstance(node, Panel) and node.id in PANELS and node.id != self.current:
                self.current = node.id
                break
        self.show_keys()

    def action_show(self, name):
        """Open a view on the right."""
        self.view = name
        self.apply_layout()
        target = FOCUS_TARGET[name] or FOCUS_TARGET[self.current]
        self.home.query_one(target).focus()
        if name == "home":
            self.show_home()
        elif name == "runs":
            self.show_runs()

    def show_runs(self):
        """What schedules, Claude and the command line did lately, newest first."""
        runs = actions.recent_runs(40)
        box = self.home.query_one("#runs-text", Static)
        lines = []
        for run in runs:
            when = datetime.fromtimestamp(run["at"])
            stamp = f"{when:%H:%M}" if when.date() == date.today() else f"{when:%b %d}"
            status = ("ok" if run["ok"] else "FAILED", OK if run["ok"] else ERROR)
            action = run["action"].removeprefix("workflow:")
            if self.narrow:
                line = Text.assemble((f"{stamp:<6} ", MUTED), (f"{status[0]:<7}", status[1]))
                line.append_text(fit(action, 8, LABEL))
                line.pad_right(23 - line.cell_len)
            else:
                line = Text.assemble((f"{stamp:>6}  ", MUTED), (f"{status[0]:<6}", status[1]),
                                     (f"  {action:<15} ", LABEL), (f"{run['door']:<9}", MUTED))
            line.append(run_words(run["action"], run["note"]))
            lines.append(line)
        empty = Text("Nothing has run yet. Schedules, Claude (MCP) and `today do` show up here.",
                     style=MUTED)
        box.styles.text_wrap = "nowrap" if lines else "wrap"
        box.update(Text("\n").join(lines) if lines else empty)
        failed = sum(not r["ok"] for r in runs[:10])
        self.home.query_one("#runs").border_subtitle = f" {failed} failed lately " if failed else ""

    def refocus(self):
        """Back to the view after the command line closes."""
        target = FOCUS_TARGET[self.view] or FOCUS_TARGET[self.current]
        self.home.query_one(target).focus()

    def focus_panel(self, name):
        """Focus a panel: in place on the Dashboard, otherwise by opening its view."""
        if self.grid:
            self.current = name
            self.home.query_one(FOCUS_TARGET[name]).focus()
        else:
            self.action_show(name)

    def redraw_tables(self):
        if self.screen_stack:
            self.show_links()
            self.show_todos()
            self.show_mail()
            self.show_news()
            self.show_home()
            self.show_runs()

    # ----- the top bar

    def show_top(self):
        now = datetime.now()
        glyph, hello = (("☀", "Good morning") if now.hour < 12 else
                        ("◐", "Good afternoon") if now.hour < 17 else ("☾", "Good evening"))
        minutes = now.hour * 60 + now.minute
        later = [(at, label) for at, label in self.events if at > minutes]
        current = None if later else running(self.page_words, minutes)
        if later:
            wait = later[0][0] - minutes
            soon = f"{wait // 60}h {wait % 60:02d}m" if wait >= 60 else f"{wait}m"
            nxt = Text.assemble(("next ", MUTED), (clock(later[0][0]), f"bold {WARN}"),
                                f" {later[0][1]}", (f" · in {soon}", MUTED))
        elif current:
            ends, label = clock(current[0] % 1440), current[1]
            nxt = Text.assemble(("now: ", MUTED), f"{label} until {ends}")
        elif self.events:
            nxt = Text("nothing else on the calendar today", style=MUTED)
        else:
            nxt = Text("no timed events today", style=MUTED)
        topbar = self.home.query_one("#topbar", Static)
        width = self.size.width - 2
        if self.narrow:
            line = Text.assemble((f"{glyph} ", WARN), (f"{now:%a} {now.day} {now:%b}", "bold"), "  ")
            if current and line.cell_len + nxt.cell_len > width:  # cut the name, keep the end time
                tail = f" til {ends}"
                name = fit(label, width - line.cell_len - cell_len("now: " + tail))
                nxt = Text.assemble(("now: ", MUTED), name, tail)
            line.append_text(nxt)
            line.truncate(width, overflow="ellipsis")
            topbar.update(line)
            return
        progress = max(0.0, min(1.0, (minutes - 7 * 60) / (15 * 60)))
        filled = round(progress * 12)
        bar = Text.assemble(("━" * filled, ACCENT), ("━" * (12 - filled), DIM),
                            (f" {clock(minutes)}", MUTED))
        counts = self.todo_counts
        junk = sum(len(g["ids"]) for g in self.groups.values())
        mails = len(self.important)
        badges = [(f" {counts['overdue']} overdue ", f"bold {ERROR} reverse") if counts["overdue"] else None,
                  (f" {counts['today']} due today ", f"bold {WARN} reverse") if counts["today"] else None,
                  (f"{counts['open']} to-dos", ""),
                  (f"{mails} {handle_label(mails)}", "") if mails else None,
                  (f"{junk} junk", MUTED) if junk else None]
        brand = Text.assemble((f"{glyph} ", WARN), ("Start My Day", f"bold {ACCENT}"), "   ",
                              (f"{now:%A} {now.day} {now:%B}", "bold"), (f" · {hello}", MUTED))
        def joined(parts):
            words = Text()
            for part in filter(None, parts):
                if words:
                    words.append("  ")
                words.append(*part)
            return words

        full = right = joined(badges)
        middle = [bar, nxt]

        def over():  # columns too many
            return brand.cell_len + sum(p.cell_len + 4 for p in middle) + 2 + right.cell_len - width

        if over() > 0:
            middle.pop(0)  # the progress bar goes first
        if over() > 0 and mails:
            short = (f"{mails} {handle_label(mails).removesuffix(' to handle')}", "")
            right = joined([short if b and b[0].endswith(" to handle") else b for b in badges])
        if over() > 0 and current and cell_len(label) - over() >= 4:
            middle = [Text.assemble(("now: ", MUTED), fit(label, cell_len(label) - over()),
                                    f" until {ends}")]
        if over() > 0:
            middle.clear()  # then the next event, which may leave room for the full words again
            if brand.cell_len + 2 + full.cell_len <= width:
                right = full
        line = brand.copy()
        for piece in middle:
            line.append("    ")
            line.append_text(piece)
        line.append(" " * max(2, width - line.cell_len - right.cell_len))
        line.append_text(right)
        line.truncate(width, overflow="ellipsis")
        topbar.update(line)

    # ----- the status bar: mode, the keys that work here (tap one to run it), sync state

    def show_keys(self):
        home = self.home
        focused = self.focused.id if self.focused else None
        mode = ("COMMAND" if focused == "prompt" else "EDIT" if self.editing else
                "ADD" if focused == "add" else
                VIEWS[self.current if self.grid else self.view][1].upper())
        home.query_one("#mode", Static).update(mode)
        sync = home.query_one("#sync", Static)
        if self.building:
            status = SPINNER[self.spin % len(SPINNER)] + " refreshing…"
            sync.update(status)
        else:
            when = f"updated {self.built}" if self.built else "no briefing yet"
            status = f"⟳ Refresh · {when}" if not self.narrow else "⟳ Refresh"
            sync.update(f"[@click=app.refresh][bold {KEY}]⟳ Refresh[/][/]"
                        + ("" if self.narrow else f" · {escape(when)}"))
        sync.display = True
        if focused in ("prompt", "add"):
            items = [("enter", "save" if self.editing else "run" if focused == "prompt" else "add",
                      None), ("esc", "cancel", "back")]
            if focused == "add":
                items += [("#", "list", None), ("*", "star", None), ("fri", "due", None),
                          (";", "several", None)]
        else:
            reading = (self.current if self.grid else self.view) == "reading"
            marked = (len(self.marked) + len(self.marked_todos)
                      + sum(len(self.groups[s]["ids"]) for s in self.marked_groups if s in self.groups))
            items = []
            if marked:
                items.append(("d", f"delete {marked}", "delete"))
            undo = self.next_undo()
            if self.narrow:  # on a phone, adding and undoing come first; taps do the rest
                items.append(("a", "add link" if reading else "add", "add"))
                if undo:
                    items.append(("u", "undo", "undo"))
            if focused == "list":
                items += [("space", "done", "toggle"), ("enter", "more", "more"),
                          ("e", "edit", "edit"), ("f", "star", "star"), ("z", "snooze", "snooze"),
                          ("x", "delete", "remove"), ("v", "mark", "mark")]
            elif focused == "mail":
                items += [("enter", "open/mark", None), ("space", "mark", "toggle"),
                          ("s", "mark junk", "select_junk"), ("o", "Gmail", "open")]
            elif focused == "links":
                items += [("enter", "open", "open"), ("space", "read", "toggle"), ("x", "remove", "remove")]
            elif focused == "hn":
                items += [("enter", "open", "open"), ("c", "comments", "comments")]
            elif focused == "nav":
                items += [("enter", "open view", None)]
            if not self.narrow:
                items.append(("a", "add link" if reading else "add", "add"))
                if undo:
                    items.append(("u", f"undo {undo[1]}", "undo"))
                items += [("1-8", "views", None), ("m", "sidebar", "sidebar"),
                          ("/", "command", "command"), ("r", "refresh", "refresh")]
            items += [("?", "keys", "keys"), ("q", "quit", "quit")]
        width = max(16, self.size.width - cell_len(mode) - 4
                    - (cell_len(status) + 2 if sync.display else 0))
        reserve = 0 if focused in ("prompt", "add") else cell_len("? keys  q quit") + 2
        used, parts = 0, []
        for key, label, action in items:
            label = label if cell_len(label) <= 22 else label[:21] + "…"
            size = cell_len(f"{key} {label}") + 2
            if key not in ("?", "q") and used + size > width - reserve:
                continue  # what does not fit is still on the ? screen
            used += size
            text = f"[bold {KEY}]{escape(key)}[/] {escape(label)}"
            parts.append(f"[@click=app.{action}]{text}[/]" if action else text)
        home.query_one("#keys", Static).update("  ".join(parts))
        self.show_toolbar()

    def show_toolbar(self):
        home = self.home
        mail_marked = len(self.marked) + sum(len(self.groups[s]["ids"]) for s in self.marked_groups
                                             if s in self.groups)
        delete = home.query_one("#delete-marked", Button)
        delete.label = f"Delete {mail_marked}" if mail_marked else "Delete"
        delete.disabled = not mail_marked or self.job
        junk = home.query_one("#select-junk", Button)
        all_marked = bool(self.groups) and set(self.groups) <= self.marked_groups
        junk.label = "Unmark junk" if all_marked else "Mark junk"
        junk.disabled = not self.groups
        undo = home.query_one("#undo-last", Button)
        last = self.next_undo()
        undo.disabled = not last or self.job
        undo.tooltip = f"Undo {last[1]}" if last else None

    def on_button_pressed(self, event):
        action = {"select-junk": self.action_select_junk, "delete-marked": self.action_delete,
                  "undo-last": self.action_undo}.get(event.button.id)
        if action:
            event.stop()
            self.home.query_one("#mail").focus()
            action()

    # ----- filling the panels

    def show_page(self):
        path = page_path()
        if path.exists():
            words = path.read_text()
            schedule, reading, texted = split_page(words)
            found = BUILT.search(words)
            self.page_words = words
            self.built = found and found.group(1)
            self.events = events_today(words)
            self.top3 = top_three(words)
            if todo_list.import_texts(texted):
                self.notify("New to-dos from your texts are on your list.")
        else:
            schedule = reading = "No briefing yet. Press r to refresh."
            self.events, self.built, self.page_words = [], None, ""
        home = self.home
        home.query_one("#schedule-text", Markdown).update(schedule)
        home.query_one("#today").border_subtitle = f" briefing {self.built} " if self.built else ""
        self.show_links(reading)
        self.show_todos()
        self.show_mail()

    def show_links(self, reading=None):
        """The saved reading list. Briefing links are saved into it once, then stay until read."""
        if reading is None:
            reading = self.reading
        self.reading = reading
        reading_list.import_links([found for line in reading.splitlines()
                                   for found in LINK.findall(line)])
        self.links = reading_list.unread()
        boxes = self.home.query_one("#links", OptionList)
        width = max(10, (boxes.size.width or 40) - 1)
        keep = boxes.highlighted
        boxes.clear_options()
        if not self.links:
            boxes.add_option(Option(Text("Nothing to read. Saved links show up here.", style=MUTED),
                                    disabled=True))
        for number, item in enumerate(self.links, 1):
            host = reading_list.host(item["url"])
            row = Text.assemble((f"{number:>2}. ", MUTED), item["title"] or host)
            if item["title"] not in ("", None, host):
                row.append(f"  ({host})", MUTED)
            if item["reason"]:
                row.append(f"  · {item['reason']}", LABEL)
            row.truncate(width, overflow="ellipsis")
            boxes.add_option(Option(row))
        if self.links:
            boxes.highlighted = min(keep or 0, len(self.links) - 1)
        count = len(self.links)
        self.home.query_one("#reading").border_subtitle = (
            f" {count} link{'s' if count != 1 else ''} " if count else "")

    def save_link(self, words):
        """/read https://example.com/a why: save a link to the reading list, the words are the reason."""
        url, reason = reading_list.split_words(words)
        if not url:
            self.notify("Add a link that starts with http:// or https://, such as /read https://example.com")
            return
        known = any(i["url"] == url for i in reading_list.unread())
        item = reading_list.add(url, "", reason, source="app")
        self.show_links()
        self.show_tabs()
        self.notify("Already saved." if known else f"Saved to read: {item['title'] or reading_list.host(url)}. u undoes it.")

    def highlighted_link(self):
        boxes = self.home.query_one("#links", OptionList)
        index = boxes.highlighted
        return self.links[index] if self.links and index is not None and index < len(self.links) else None

    def link_action(self, choice):
        item = self.highlighted_link()
        if not item:
            return
        if choice == "read":
            reading_list.mark_read(item["id"])
            self.notify("Marked read. u brings it back.")
        else:
            reading_list.remove([item["id"]])
            self.notify("Removed. u brings it back.")
        self.show_links()
        self.show_tabs()

    def table_width(self, table):
        width = table.size.width or table.parent.size.width - 2
        return max(20, width or self.size.width - 6)

    def fill_table(self, table, columns, rows):
        """Rebuild a table: columns are [(label, width)], rows are (key, kind, cells[, height])."""
        at, key = table.cursor_row, None
        if table.row_count and 0 <= at < table.row_count:
            key = table.coordinate_to_cell_key((at, 0)).row_key.value
        table.clear(columns=True)
        for index, (label, width) in enumerate(columns):
            table.add_column(Text(label, style=f"bold {MUTED}"), width=width, key=str(index))
        # the same email can sit in two sections (to handle, and unread); keys must be unique
        seen, unique = {}, []
        for row_key, kind, cells, *height in rows:
            seen[row_key] = seen.get(row_key, 0) + 1
            unique.append((row_key if seen[row_key] == 1 else f"{row_key}#{seen[row_key]}", kind, cells,
                           height[0] if height else 1))
        rows = unique
        table.kinds = []
        for row_key, kind, cells, height in rows:
            table.add_row(*cells, key=row_key, height=height)
            table.kinds.append(kind)
        if not rows:
            return
        keys = [row[0] for row in rows]
        target = keys.index(key) if key in keys else min(at, len(rows) - 1)
        usable = [i for i, kind in enumerate(table.kinds) if kind != "head"]
        if usable:
            target = next((i for i in usable if i >= target), usable[-1])
            table.last_row = target
            table.move_cursor(row=target, animate=False)

    def on_data_table_row_highlighted(self, event):
        if not self.screen_stack:
            return  # the app is closing: a late event has no screen to talk to
        table = event.data_table
        index = event.cursor_row
        if index is None or index >= len(table.kinds) or index != table.cursor_row:
            return  # a stale event from before the table was rebuilt
        if table.kinds[index] == "head":
            step = 1 if index >= table.last_row else -1
            order = (list(range(index + 1, len(table.kinds))) + list(range(index - 1, -1, -1))
                     if step > 0 else
                     list(range(index - 1, -1, -1)) + list(range(index + 1, len(table.kinds))))
            target = next((i for i in order if table.kinds[i] != "head"), None)
            if target is not None:
                table.move_cursor(row=target, animate=False)
            return
        table.last_row = index
        if table.id == "mail":
            self.show_preview()

    # ----- to-dos

    def show_todos(self):
        sections, self.todo_counts = todo_list.view(self.only)
        self.done_today = sum(len(items) for title, items in sections if title == "Done today")
        table = self.home.query_one("#list", Table)
        width = self.table_width(table)
        wide = width >= 56
        ncols = 5 if wide else 4
        fixed = 3 + 1 + 9 + (10 if wide else 0)
        columns = [("", 3), ("", 1), ("TASK", max(8, width - fixed - 2 * ncols - 1))]
        if wide:
            columns.append(("LIST", 10))
        columns.append(("DUE", 9))
        blank = [Text("")] * (ncols - 3)
        rows, self.todo_rows = [], []
        for title, items in sections:
            if len(sections) > 1 or title != "Anytime":
                head = Text(title.upper(), style=f"bold {LABEL}")
                rows.append((f"h:{title}", "head", [Text(""), Text(""), head] + blank))
                self.todo_rows.append(None)
            for item in items:
                rows.append((f"t:{item['id']}", "todo", self.todo_cells(item, columns, wide)))
                self.todo_rows.append(item)
        if not self.todo_rows:
            empty = (f"Nothing in #{self.only}. /todo shows everything." if self.only
                     else "Nothing due. Nice. Press a to add one.")
            rows = [("empty", "empty", [Text(""), Text(""), Text(empty, style=MUTED)] + blank)]
            self.todo_rows = [None]
        self.marked_todos &= {item["id"] for item in self.todo_rows if item}
        self.fill_table(table, columns, rows)
        counts = self.todo_counts
        home = self.home
        alert = home.query_one("#todo-alert", Static)
        alert.update(Text(f"showing #{self.only} · /todo shows all", style=MUTED) if self.only else "")
        alert.display = bool(self.only)
        subtitle = []
        if counts["overdue"]:
            subtitle.append(f"[bold {ERROR}]{counts['overdue']} overdue[/]")
        if counts["today"]:
            subtitle.append(f"[{WARN}]{counts['today']} today[/]")
        subtitle.append(f"{counts['open']} open")
        if counts["snoozed"]:
            subtitle.append(f"{counts['snoozed']} snoozed")
        home.query_one("#todos").border_subtitle = " " + " · ".join(subtitle) + " "
        self.show_top()
        self.show_tabs()

    def todo_cells(self, item, columns, wide):
        marked = item["id"] in self.marked_todos
        if marked:
            box = ("[•]", f"bold {ERROR}")
        elif item["done"]:
            box = ("[x]", OK)
        else:
            box = ("[ ]", MUTED)
        star = ("★", WARN) if item["star"] and not item["done"] else ("", "")
        style = f"{MUTED} strike" if item["done"] else f"bold {ERROR}" if marked else ""
        if item["wait"]:
            due = (f"wait {(date.today() - date.fromisoformat(item['added'])).days}d", MUTED)
        elif item["due"] and not item["done"]:
            words, colour = due_label(item["due"])
            due = (("↻ " if item["every"] else "") + words, colour)
        else:
            due = ("", "")
        cells = [Text(box[0], style=box[1]), Text(star[0], style=star[1]),
                 fit(item["text"], columns[2][1], style)]
        if wide:
            cells.append(fit(f"#{item['list']}" if item["list"] else "", 10, LABEL))
        cells.append(Text(due[0], style=due[1], justify="right"))
        return cells

    # ----- email

    def show_mail(self):
        self.mail_rows, self.mail_notes, self.groups, self.important, self.me = mail_data()
        self.marked &= {r["thread"] for r in self.mail_rows if r["kind"] == "email"}
        self.marked_groups &= set(self.groups)
        self.open_groups &= set(self.groups)
        self.draw_mail()
        junk = sum(len(g["ids"]) for g in self.groups.values())
        parts = []
        if self.important:
            count = len(self.important)
            parts.append(f"[bold]{count} {handle_label(count)}[/]")
        if junk:
            parts.append(f"{junk} junk")
        home = self.home
        home.query_one("#email").border_subtitle = (" " + " · ".join(parts) + " ") if parts else ""
        notes = home.query_one("#mail-notes", Static)
        notes.update(" · ".join(self.mail_notes))
        notes.display = bool(self.mail_notes)
        self.show_top()
        self.show_tabs()

    def draw_mail(self):
        table = self.home.query_one("#mail", Table)
        width = self.table_width(table)
        wide = width >= 56
        if wide:
            sender = max(12, min(28, width * 3 // 10))
            subject = max(8, width - 1 - 3 - sender - 6 - 2 * 5 - 1)
            columns = [("", 1), ("", 3), ("FROM", sender), ("SUBJECT", subject), ("DATE", 6)]
        else:
            columns = [("", 1), ("", 3), ("EMAIL", max(8, width - 1 - 3 - 2 * 3 - 1))]
        self.shown_mail = [r for r in self.mail_rows
                           if r["kind"] != "email" or not r["group"] or r["group"] in self.open_groups]
        rows = []
        for index, item in enumerate(self.shown_mail):
            key = (f"h:{index}" if item["kind"] == "head" else f"g:{item['group']}"
                   if item["kind"] == "group" else f"e:{item['thread']}")
            rows.append((key, item["kind"], self.mail_cells(item, columns, wide)))
        if not rows:
            rows = [("empty", "empty", [Text(""), Text(""), Text("Inbox clear ✓", style=OK)]
                     + [Text("")] * (len(columns) - 3))]
        self.fill_table(table, columns, rows)
        self.show_preview()
        self.show_keys()

    def mail_cells(self, item, columns, wide):
        kind = item["kind"]
        if kind == "head":
            cells = [Text("")] * len(columns)
            cells[2] = Text(item["text"], style=f"bold {LABEL}")
            return cells
        if kind == "group":
            group = self.groups[item["group"]]
            marked = item["group"] in self.marked_groups
            fold = "▾" if item["group"] in self.open_groups else "▸"
            box = ("[•]", f"bold {ERROR}") if marked else ("[ ]", MUTED)
            count = len(group["ids"])
            name = mail.plain(item["group"])
            style = f"bold {ERROR}" if marked else "bold"
            if wide:
                return [Text(fold, style=ACCENT), Text(box[0], style=box[1]),
                        fit(name, columns[2][1], style),
                        Text(f"{count} email{'s' if count != 1 else ''}", style=MUTED),
                        Text(short_date(group["last"]), style=MUTED, justify="right")]
            return [Text(fold, style=ACCENT), Text(box[0], style=box[1]),
                    fit(f"{name} ({count})", columns[2][1], style)]
        marked = item["thread"] in self.marked or item["group"] in self.marked_groups
        box = ("[•]", f"bold {ERROR}") if marked else ("[ ]", MUTED)
        style = ERROR if marked else ""
        if wide:
            who = Text("  └", style=DIM) if item["group"] else fit(item["who"], columns[2][1], style)
            return [Text(""), Text(box[0], style=box[1]), who,
                    fit(item["subject"], columns[3][1], style),
                    Text(short_date(item["when"]), style=MUTED, justify="right")]
        words = ("└ " + item["subject"]) if item["group"] else item["who"]
        return [Text(""), Text(box[0], style=box[1]), fit(words, columns[2][1], style)]

    def highlighted_mail(self):
        index = self.home.query_one("#mail", Table).cursor_row
        if not self.shown_mail or index is None or not 0 <= index < len(self.shown_mail):
            return None
        return self.shown_mail[index]

    def show_preview(self):
        item = self.highlighted_mail()
        first, second = Text(), Text()
        if item and item["kind"] == "group":
            group = self.groups[item["group"]]
            marked = item["group"] in self.marked_groups
            first.append(mail.plain(item["group"]), "bold")
            first.append(f"  {cleanup.dates(group)}", MUTED)
            second.append("marked: the whole group will be deleted" if marked else
                          "enter opens the group · space marks all of it",
                          f"bold {ERROR}" if marked else MUTED)
        elif item and item["kind"] == "email":
            first.append(item["who"], "bold")
            first.append(f"  {short_date(item['when'])}", MUTED)
            if item["thread"] in self.marked or item["group"] in self.marked_groups:
                first.append("  marked", f"bold {ERROR}")
            second.append(item["subject"])
        width = max(10, self.home.query_one("#mail").size.width or 40)
        for line in (first, second):
            line.truncate(width, overflow="ellipsis")
        self.home.query_one("#mail-preview", Static).update(Text("\n").join([first, second]))

    def mark_mail(self, item):
        if item["kind"] == "group":
            self.marked_groups ^= {item["group"]}
            if item["group"] in self.marked_groups:  # the group now covers its emails
                self.marked -= {r["thread"] for r in self.mail_rows
                                if r["kind"] == "email" and r["group"] == item["group"]}
        elif item["group"] in self.marked_groups:
            self.notify("Unmark the whole group first.")
            return
        else:
            self.marked ^= {item["thread"]}
        self.draw_mail()

    def action_select_junk(self):
        if self.groups and set(self.groups) <= self.marked_groups:
            self.marked_groups.clear()
        else:
            self.marked_groups = set(self.groups)
            self.marked -= {r["thread"] for r in self.mail_rows if r["kind"] == "email" and r["group"]}
        self.draw_mail()

    def action_fold(self, opening):
        item = self.highlighted_mail()
        group = item and item["kind"] in ("group", "email") and item["group"]
        if not group:
            return
        if opening:
            self.open_groups.add(group)
        else:
            self.open_groups.discard(group)
            row = next(i for i, r in enumerate(self.shown_mail)
                       if r["kind"] == "group" and r["group"] == group)
            self.home.query_one("#mail", Table).move_cursor(row=row, animate=False)
        self.draw_mail()

    def highlighted_story(self):
        index = self.home.query_one("#hn", Table).cursor_row
        return self.news_rows[index] if index is not None and 0 <= index < len(self.news_rows) else None

    def action_comments(self):
        story = self.highlighted_story()
        if story and story.get("discussion"):
            self.open_link(story["discussion"])
        elif story:
            self.notify("Only Hacker News stories have comments here.")

    def go_to_section(self, key):
        """Put the News cursor on the first row of a section (wolves, nba or a site), once the
        view has its size and the table is redrawn."""
        self.call_after_refresh(self.place_news_cursor, key)

    def place_news_cursor(self, key):
        table = self.home.query_one("#hn", Table)
        try:
            head = table.get_row_index(f"h:{key}")
        except Exception:
            return
        target = next((i for i in range(head + 1, len(table.kinds)) if table.kinds[i] != "head"), None)
        if target is not None:
            table.last_row = target
            table.move_cursor(row=target, animate=False)

    def action_open(self):
        if self.focused and self.focused.id == "hn":
            story = self.highlighted_story()
            if story and story.get("url"):
                self.open_link(story["url"])
            return
        if self.focused and self.focused.id == "links":
            item = self.highlighted_link()
            if item:
                self.open_link(item["url"])
            return
        item = self.highlighted_mail()
        if not item or item["kind"] != "email":
            self.notify("Highlight an email first.")
            return
        self.open_link(f"https://mail.google.com/mail/?authuser={self.me}#all/{item['thread']}")

    def next_undo(self):
        """("todo", "reading" or "mail", description) of the newest change, or None."""
        steps = [(step[0], kind, step[1]) for kind, step in
                 (("todo", todo_list.last_undo()), ("reading", reading_list.last_undo())) if step]
        batch = cleanup.last_batch(emails_only=True)
        if batch:
            steps.append((batch["at"], "mail", cleanup.describe(batch)))
        return max(steps)[1:] if steps else None

    # ----- the add field and the command line

    def action_add(self):
        if (self.current if self.grid else self.view) == "reading":  # a in Reading saves a link
            self.open_prompt("/read ")
            return
        self.focus_panel("todos")
        self.home.query_one("#add", Input).focus()

    def action_command(self):
        self.open_prompt("/")

    def action_save_link(self):
        self.open_prompt("/read ")

    @work
    async def action_paste(self):
        tasks = await self.push_screen_wait(PasteSheet())
        if tasks:
            added = todo_list.add("; ".join(tasks))
            self.notify(f"Added {len(added)} to-do{'s' if len(added) != 1 else ''}")
            self.focus_panel("todos")
            self.show_todos()

    def open_prompt(self, words):
        home = self.home
        prompt = home.query_one("#prompt", Input)
        home.query_one("#keys").display = False
        prompt.display = True
        prompt.value = words
        prompt.cursor_position = len(words)
        prompt.focus()

    def close_prompt(self):
        home = self.home
        prompt = home.query_one("#prompt", Input)
        prompt.value = ""
        prompt.display = False
        home.query_one("#keys").display = True
        home.query_one("#commands").display = False

    def action_back(self):
        """Esc leaves the add field (cancelling an edit) or the command line, or restores."""
        focused = self.focused.id if self.focused else None
        if focused == "add":
            if self.editing:
                self.end_edit()
            self.home.query_one("#add", Input).value = ""
            self.home.query_one("#commands").display = False
            self.home.query_one("#list").focus()
        elif focused == "prompt":
            self.close_prompt()
            self.refocus()

    def on_input_changed(self, event):
        commands = self.query_one("#commands", OptionList)
        value = event.value
        last = value.split(" ")[-1]
        if (event.input.id == "add" or value.startswith(("/todo ", "/wait "))) and last.startswith("#"):
            shown = [Option(Text(f"#{name}  ({n})"), id=f"#{name}")
                     for name, n in self.todo_counts["lists"].most_common()
                     if name.startswith(last[1:].lower())]
        elif event.input.id == "prompt" and value.startswith("/") and " " not in value:
            shown = [Option(Text.assemble((name, f"bold {KEY}"), f"  {COMMANDS[name]}"), id=name)
                     for name in COMMANDS if name.startswith(value.lower())]
        else:
            shown = []
        commands.clear_options()
        commands.add_options(shown)
        commands.display = bool(shown)
        self.typing_in = event.input.id

    def on_input_submitted(self, event):
        words = " ".join(event.value.split())
        event.input.value = ""
        self.query_one("#commands").display = False
        if event.input.id == "add":
            self.submit_add(words)
            return
        self.close_prompt()
        if words and words != "/":
            if not words.startswith("/"):
                words = "/todo " + words  # plain words are a to-do until chat arrives
            word, _, rest = words.partition(" ")
            command = find_command(word.lower())
            if command:
                self.run_command(command, rest)
            else:
                self.notify(f"No command {word}. Type / to see them.")
        if self.focused is None or self.focused.id == "prompt":
            self.refocus()

    def submit_add(self, words):
        if self.editing:
            item_id = self.end_edit()
            if words:
                item = todo_list.update(item_id, words)
                if item:
                    self.notify(f"Saved: {item['text']}")
            self.show_todos()
        elif words:
            self.run_command("/todo", words)
        self.home.query_one("#list").focus()

    def run_command(self, command, rest=""):
        if command in ("/todo", "/wait") and rest:
            if command == "/todo" and re.fullmatch(r"#[\w-]+", rest):
                self.only = rest[1:].lower()
            else:
                added = todo_list.add(rest, wait=command == "/wait")
                if added:
                    names = ", ".join(item["text"] for item in added)
                    self.notify(f"Added {names}" if len(added) == 1 else f"Added {len(added)}: {names}")
            self.focus_panel("todos")
            self.show_todos()
        elif command == "/read":
            self.save_link(rest)
        elif command in ("/todo", "/wait"):
            self.only = None
            self.focus_panel("todos")
            self.show_todos()
        elif command == "/quit":
            self.exit()
        elif command in ("/home", "/news"):
            self.action_show(command[1:])
        else:
            {"/delete": self.action_delete, "/undo": self.action_undo,
             "/sync": self.action_refresh, "/refresh": self.action_refresh, "/keys": self.action_keys,
             "/layout": self.action_reset_layout}[command]()

    def on_option_list_option_selected(self, event):
        which = event.option_list.id
        if which == "commands":
            self.pick_command(event.option.id)
        elif which == "links":
            self.action_open()
        elif which == "nav":
            self.action_show(event.option.id)

    def pick_command(self, name):
        home = self.home
        home.query_one("#commands").display = False
        field = home.query_one("#add" if self.typing_in == "add" else "#prompt", Input)
        if name.startswith("#"):  # a list name
            words = (field.value.rsplit(" ", 1)[0] + " " if " " in field.value else "") + f"{name} "
            field.value = words
            field.cursor_position = len(words)
            field.focus()
        elif name in ("/todo", "/wait", "/read"):  # needs the text, or shows the list on Return
            self.open_prompt(f"{name} ")
        else:
            self.close_prompt()
            self.run_command(name)
            if self.focused is None or self.focused.id == "prompt":
                self.refocus()

    def start_edit(self, item):
        field = self.home.query_one("#add", Input)
        self.editing = item["id"]
        field.add_class("editing")
        field.value = todo_list.as_text(item)
        field.cursor_position = len(field.value)
        field.focus()
        self.home.query_one("#todos").border_title = "2 To-dos · editing"
        self.show_keys()

    def end_edit(self):
        item_id, self.editing = self.editing, None
        self.home.query_one("#add", Input).remove_class("editing")
        self.home.query_one("#todos").border_title = "2 To-dos"
        return item_id

    def action_keys(self):
        self.push_screen(Confirm(HELP, no="Close", title="Keys"))

    # ----- to-do actions

    def highlighted_todo(self):
        index = self.home.query_one("#list", Table).cursor_row
        if index is None or not 0 <= index < len(self.todo_rows):
            return None
        return self.todo_rows[index]

    def todo_action(self, item, choice):
        """Carry out one choice from the to-do sheet or a key."""
        if choice == "done":
            before = self.todo_counts["open"]
            after = todo_list.tick(item["id"])
            if after["every"] and not after["done"]:
                self.notify(f"Next one: {due_label(after['due'])[0]}")
            self.show_todos()
            if before and not self.todo_counts["open"]:
                self.notify("✓ That's everything. Nice work.", title="All done")
            return
        if choice == "edit":
            self.start_edit(item)
            return
        if choice == "star":
            todo_list.star(item["id"])
        elif choice in ("tomorrow", "nextweek"):
            until = todo_list.snooze(item["id"], 1 if choice == "tomorrow" else None)
            self.notify(f"Snoozed until {until:%a} {until.day}.")
        elif choice == "delete":
            todo_list.remove([item["id"]])
            self.notify(f"Deleted {item['text']}. u brings it back.")
        self.show_todos()

    def action_toggle(self):
        focused = self.focused
        if focused and focused.id == "links":
            self.link_action("read")
        elif focused and focused.id == "list":
            item = self.highlighted_todo()
            if item:
                self.todo_action(item, "done")
        elif focused and focused.id == "mail":
            item = self.highlighted_mail()
            if item and item["kind"] in ("email", "group"):
                self.mark_mail(item)

    def action_more(self):
        item = self.highlighted_todo()
        if item:
            self.push_screen(ItemSheet(item), lambda choice: choice and self.todo_action(item, choice))

    def key_action(self, choice):
        item = self.highlighted_todo()
        if item:
            self.todo_action(item, choice)

    def action_edit(self):
        self.key_action("edit")

    def action_star(self):
        self.key_action("star")

    def action_snooze(self):
        self.key_action("tomorrow")

    def action_remove(self):
        if self.focused and self.focused.id == "links":
            self.link_action("remove")
        else:
            self.key_action("delete")

    def action_mark(self):
        item = self.highlighted_todo()
        if item:
            self.marked_todos ^= {item["id"]}
            self.show_todos()

    def on_data_table_row_selected(self, event):
        """Enter or a tap on a row."""
        table = event.data_table
        index = event.cursor_row
        if index is None or index >= len(table.kinds) or table.kinds[index] == "head":
            return
        if table.id == "list" and self.todo_rows[index]:
            if self.marked_todos:  # while marking, a tap marks
                self.action_mark()
            else:
                self.action_more()
        elif table.id == "hn":
            self.action_open()
        elif table.id == "mail" and index < len(self.shown_mail):
            item = self.shown_mail[index]
            if item["kind"] == "group":
                self.action_fold(item["group"] not in self.open_groups)
            elif item["kind"] == "email":
                self.mark_mail(item)

    # ----- delete and undo

    def action_delete(self):
        focused = self.focused.id if self.focused else None
        mail_marked = self.marked or self.marked_groups
        if self.marked_todos and (focused == "list" or not mail_marked):
            count = len(self.marked_todos)
            todo_list.remove(self.marked_todos)
            self.marked_todos.clear()
            self.show_todos()
            self.notify(f"Deleted {count}. u brings them back.")
        elif not mail_marked:
            self.notify("Mark something first: v on a to-do, space on an email.")
        elif self.job or cleanup.busy():
            self.notify("An email delete or undo is still running.")
        else:
            # snapshot what is on screen, so a rebuild cannot add emails you have not seen
            shown = {r["thread"]: r for r in self.mail_rows if r["kind"] == "email"}
            picked = [shown[t] for t in shown if t in self.marked]
            groups = {s: list(self.groups[s]["ids"]) for s in self.groups if s in self.marked_groups}
            self.job = True
            self.show_toolbar()
            self.delete_mail(picked, groups, set(self.important))

    @work
    async def delete_mail(self, picked, groups, important):
        try:
            plan = actions.delete_plan(picked, groups)
            picked_ids, group_ids = plan["picked_ids"], plan["group_ids"]
            states = {}
            if picked_ids or group_ids:
                self.notify(f"Checking {len(picked_ids + group_ids)} conversations...")
                result = await self.run_job("states", {"ids": picked_ids + group_ids}, stop=True)
                if "failed" in result:
                    self.notify(f"Could not check: {result['failed']}", severity="error",
                                timeout=30, markup=False)
                    return
                states = result["states"]
            total, unread, words = actions.delete_preview(picked, plan, states, important)
            yes = f"Trash {total}" if total else None
            if not await self.push_screen_wait(Confirm(words, yes, title="Delete email")):
                return

            self.notify("Trashing. This keeps going if you quit.")
            result = await self.run_job("trash", {"ids": picked_ids, "group_ids": unread})
            actions.log_run("trash_email", "app", "trashed" in result and not result.get("error"),
                            actions.short(result))
            if "failed" in result or result.get("error"):
                self.notify(f"Delete problem: {result.get('failed') or result['error']}",
                            severity="error", timeout=30, markup=False)
            if "trashed" in result:
                self.notify(f"Trashed {result['trashed']} of {result['asked']}. u brings them back.")
                self.marked.clear()
                self.marked_groups.clear()
        finally:
            self.job_done()

    def action_undo(self):
        last = self.next_undo()
        if not last:
            self.notify("Nothing to undo.")
        elif last[0] == "todo":
            self.notify(f"Undid: {todo_list.undo()}")
            self.show_todos()
        elif last[0] == "reading":
            self.notify(f"Undid: {reading_list.undo()}")
            self.show_links()
            self.show_tabs()
        elif self.job or cleanup.busy():
            self.notify("An email delete or undo is still running.")
        else:
            self.job = True
            self.show_toolbar()
            self.undo_mail(last[1])

    @work
    async def undo_mail(self, what):
        try:
            if not await self.push_screen_wait(Confirm(f"Restore {what}?", "Restore", title="Undo")):
                return
            self.notify("Restoring...")
            result = await self.run_job("undo", {})
            self.notify(result.get("message") or f"Undo problem: {result.get('failed')}",
                        timeout=15, markup=False)
        finally:
            self.job_done()

    def job_done(self):
        self.job = False
        if self.screen_stack:  # empty when quitting cancelled the job
            self.show_todos()
            self.show_mail()

    async def run_job(self, command, request, stop=False):
        """Run `cleanup.py <command>` apart from the app, so quitting cannot cut a delete in half.

        Jobs with stop=True only read, and end when the app does.
        """
        today.OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        log = today.OUTPUT_DIR / f"app_{command}.log"
        with log.open("w") as output:
            log.chmod(0o600)
            process = subprocess.Popen(
                [PYTHON, cleanup.__file__, command], stdin=subprocess.PIPE, stdout=output,
                stderr=output, text=True, start_new_session=True)
        process.stdin.write(json.dumps(request))
        process.stdin.close()
        try:
            while process.poll() is None:
                await asyncio.sleep(0.2)
        finally:
            if stop and process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        lines = log.read_text().strip().splitlines()
        try:
            return json.loads(lines[-1])
        except (IndexError, ValueError):
            return {"failed": (lines[-1] if lines else "no answer")[:300]}

    # ----- feeds, News and Home

    @work(thread=True, exclusive=True, group="feeds")
    def refresh_feeds(self, force=False):
        data = feeds.refresh(force=force)
        self.call_from_thread(self.got_feeds, data)

    def got_feeds(self, data):
        self.feeds = data
        if self.screen_stack:
            self.show_feeds()

    def feed_data(self, name):
        return (self.feeds.get(name) or {}).get("data")

    def show_feeds(self):
        self.stories = self.feed_data("hn") or []
        self.show_news()
        self.show_home()
        self.show_side_weather()
        self.show_tabs()

    def forecast(self):
        part = self.feeds.get("weather") or {}
        return part.get("data")

    def feed_status(self, name):
        """"" when fresh, or a note such as "offline · from 08:12"."""
        part = self.feeds.get(name) or {}
        if not part.get("data"):
            return "loading…" if not part.get("error") else "offline · no copy yet"
        if part.get("error"):
            return f"offline · from {datetime.fromtimestamp(part['at']):%H:%M}"
        return ""

    def show_side_weather(self):
        """The weather under the sidebar, then the Wolves' next game."""
        weather = self.forecast()
        box = self.home.query_one("#side-weather", Static)
        if not weather:
            words = Text(f"weather {self.feed_status('weather')}", style=MUTED)
        else:
            today_ = weather["days"][0]
            now = weather["now"]
            words = Text.assemble((f"{feeds.icon(now['kind'])} ", WARN), (f"{now['temp']}°", "bold"),
                                  (f"  {today_['high']}°/{today_['low']}°", MUTED),
                                  "\n", ("Minneapolis", MUTED), "\n", (now["kind"], MUTED))
        wolves = self.feed_data("wolves")
        if wolves and wolves["next"]:
            game = wolves["next"][0]
            words.append_text(Text.assemble("\n\n", ("Wolves ", f"bold {LABEL}"), (wolves["record"], MUTED),
                                            "\n", (feeds.game_line(game), WARN if game["state"] == "in" else "")))
            if game["state"] != "in":
                words.append(f"\n{feeds.game_day(game)}", MUTED)
        box.update(words)

    def news_status(self, key):
        status = self.feed_status(key)
        return Text(f"  {status}", style=MUTED) if status else Text("")

    def story_cells(self, number, story, width, now):
        """Two lines: the title and its site, then points, author and age."""
        host = urlsplit(story["url"]).netloc.removeprefix("www.")
        first = fit(story["title"], width - cell_len(host) - 4, "bold")
        first.append(f"  ({host})", MUTED)
        facts = []
        if story.get("points") is not None:
            facts += [f"{story['points']} points", f"{story['comments']} comments"]
        if story.get("by"):
            facts.append(f"by {story['by']}")
        if story.get("time"):
            facts.append(feeds.age(now - story["time"]))
        second = Text(" · ".join(facts), style=MUTED)
        second.truncate(width, overflow="ellipsis")
        return [Text(f"{number}.", style=ACCENT), Text("\n").join([first, second])]

    def game_cells(self, game, width):
        """Two lines: the result or matchup, then when and on what channel."""
        state = game["state"]
        mark, colour = (("W", OK) if game["won"] else ("L", ERROR)) if state == "post" else \
            (("●", WARN) if state == "in" else ("·", MUTED))
        first = fit(feeds.game_line(game).removeprefix(f"{mark} "), width, "bold")
        when = feeds.game_day(game) if state != "in" else "on now"
        second = fit(" · ".join(w for w in (when, game["tv"]) if w), width, MUTED)
        return [Text(mark, style=f"bold {colour}"), Text("\n").join([first, second])]

    def show_news(self):
        """The News view: each site, then the Timberwolves' games, then NBA news."""
        table = self.home.query_one("#hn", Table)
        width = max(10, self.table_width(table) - 3 - 4 - 1)
        self.home.query_one("#news").border_subtitle = "enter opens · c comments"
        rows, opens, now = [], [], time.time()

        def head(key, title, extra=None):
            label = Text(title, style=f"bold {ACCENT}")
            if extra:
                label.append_text(extra)
            gap = bool(rows)
            rows.append((f"h:{key}", "head", [Text(""), Text("\n").join([Text(""), label]) if gap else label],
                         2 if gap else 1))
            opens.append(None)

        def note(key, words):
            rows.append((f"n:{key}", "note", [Text(""), Text(words, style=MUTED)], 1))
            opens.append(None)

        sections = [(key, name, self.feed_data(key) or []) for key, name, _ in feeds.SITES]
        sections.insert(len(feeds.SITES), ("wolves", "Timberwolves", None))
        sections.append(("nba", "NBA news", self.feed_data("nba") or []))
        for key, name, items in sections:
            if key == "wolves":
                wolves = self.feed_data("wolves")
                summary = Text(f"  {wolves['record']} · {wolves['standing']}".rstrip(" ·"), style=MUTED) \
                    if wolves else Text("")
                head(key, name, summary + self.news_status(key))
                if not wolves:
                    note(key, "No schedule yet.")
                    continue
                for part, games in (("last", wolves["last"]), ("next", wolves["next"])):
                    rows.append((f"h:wolves-{part}", "head",
                                 [Text(""), Text("Last 3" if part == "last" else "Next 3", style=LABEL)], 1))
                    opens.append(None)
                    for index, game in enumerate(games):
                        rows.append((f"g:{part}:{index}", "game", self.game_cells(game, width), 2))
                        opens.append({"url": game["url"]})
                continue
            head(key, name, self.news_status(key))
            if not items:
                note(key, "No stories yet.")
            for number, story in enumerate(items, 1):
                rows.append((f"s:{key}:{number}", "story", self.story_cells(number, story, width, now), 2))
                opens.append(story)
        self.news_rows = opens
        self.fill_table(table, [("", 3), ("", width)], rows)
        table.show_header = False

    def show_hero(self):
        hero = self.home.query_one("#hero", Static)
        width = (self.home.query_one("#home").size.width or self.size.width) - 4
        if width < 30:
            hero.display = False
            return
        hero.display = True
        weather = self.forecast()
        sky = weather["now"]["kind"] if weather else "clear"
        now = datetime.now()
        rows = 12 if self.size.height >= 34 and not self.narrow else 8
        cleared = self.done_today > 0 and not self.todo_counts["open"]
        hero.update(art.scene(min(width, 120), now.hour, now.minute, sky, self.frame, rows, cleared))

    def show_home(self):
        if not self.screen_stack:
            return
        home = self.home
        now = datetime.now()
        home.query_one("#clock", Digits).update(f"{now:%-I:%M}")
        hello = ("Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17
                 else "Good evening")
        counts = self.todo_counts
        if self.done_today and not counts["open"]:
            hello = "All clear"
        greeting = Text.assemble((hello + (f", {self.who}" if self.who else ""), f"bold {ACCENT}"),
                                 "\n", (f"{now:%A} {now.day} {now:%B}", "bold"), "\n")
        minutes = now.hour * 60 + now.minute
        later = [(at, label) for at, label in self.events if at > minutes]
        if later:
            wait = later[0][0] - minutes
            soon = f"{wait // 60}h {wait % 60:02d}m" if wait >= 60 else f"{wait}m"
            greeting.append_text(Text.assemble(("next ", MUTED), (clock(later[0][0]), f"bold {WARN}"),
                                               f" {later[0][1]}", (f"  in {soon}", ACCENT)))
        elif current := running(self.page_words, minutes):
            greeting.append_text(Text.assemble(
                ("now: ", MUTED), f"{current[1]} until {clock(current[0] % 1440)}"))
        else:
            greeting.append("no more timed events today", MUTED)
        home.query_one("#greeting", Static).update(greeting)

        weather = self.forecast()
        for index in range(3):
            box = home.query_one(f"#day{index}", Static)
            box.set_class(index == 0, "now")
            if not weather or index >= len(weather["days"]):
                box.update(Text("—" if index else self.feed_status("weather"), style=MUTED))
                continue
            day = weather["days"][index]
            name = "Today" if index == 0 else f"{date.fromisoformat(day['date']):%a}"
            card = Text.assemble((name, "bold"), "\n", (f"{feeds.icon(day['kind'])} ", WARN),
                                 (day["kind"], MUTED), "\n", (f"{day['high']}°", "bold"),
                                 (f"/{day['low']}°" if self.narrow else f" / {day['low']}°", MUTED))
            if day["rain"] > 20:
                card.append(f"\n{'r' if ASCII else '☂'} {day['rain']}%", KEY)
            box.update(card)

        top = Text()
        picks = self.top3 or [i["text"] for i in todo_list.load()["items"]
                              if i["star"] and not i["done"]][:3]
        for number, words in enumerate(picks, 1):
            top.append(f"{number} ", f"bold {ACCENT}")
            top.append(words + ("\n" if number < len(picks) else ""))
        home.query_one("#card-top3", Static).update(top or Text("Nothing picked yet.", style=MUTED))

        done, total = self.done_today, self.done_today + counts["open"]
        filled = round(16 * done / total) if total else 0
        day_card = Text.assemble(("━" * filled, OK), ("━" * (16 - filled), DIM),
                                 (f"  {done}/{total}", "bold"), "\n", ("done today", MUTED), "\n")
        if counts["overdue"]:
            day_card.append(f"{counts['overdue']} overdue  ", f"bold {ERROR}")
        if counts["today"]:
            day_card.append(f"{counts['today']} due today", WARN)
        home.query_one("#card-day", Static).update(day_card)

        junk = sum(len(g["ids"]) for g in self.groups.values())
        mails = len(self.important)
        inbox = Text.assemble((f"{mails}", f"bold {ACCENT}"), f" {handle_label(mails)}", "\n",
                              (f"{junk}", "bold"), " junk", ("  · s marks it all", MUTED) if junk else "")
        home.query_one("#card-inbox", Static).update(inbox)

        width = max(20, (home.query_one("#card-news").size.width or 60) - 4)
        blocks = []
        for key, name, _ in feeds.SITES:
            block = Text(name, style=f"bold {LABEL}")
            stories = self.feed_data(key) or []
            if not stories:
                block.append(f"  {self.feed_status(key) or 'nothing yet'}", MUTED)
            for number, story in enumerate(stories[:3], 1):
                host = urlsplit(story["url"]).netloc.removeprefix("www.")
                line = Text.assemble((f"{number}. ", ACCENT), story["title"], (f"  ({host})", MUTED))
                line.truncate(width, overflow="ellipsis")
                block.append("\n")
                block.append_text(line)
            blocks.append(block)
        home.query_one("#card-news", Static).update(Text("\n").join(blocks))
        self.show_wolves_card()
        self.show_nba_card()
        self.show_hero()

    def show_wolves_card(self):
        card = self.home.query_one("#card-wolves", Static)
        wolves = self.feed_data("wolves")
        card.border_title = f"Timberwolves · {wolves['record']}" if wolves and wolves["record"] else "Timberwolves"
        if not wolves:
            card.update(Text(self.feed_status("wolves") or "loading…", style=MUTED))
            return
        width = max(20, (card.size.width or 40) - 4)
        out = Text()
        for part, games in (("Last 3", wolves["last"]), ("Next 3", wolves["next"])):
            if out:
                out.append("\n")
            out.append(part, f"bold {LABEL}")
            for game in games:
                state = game["state"]
                colour = (OK if game["won"] else ERROR) if state == "post" else WARN if state == "in" else ""
                line = Text(f"{feeds.game_line(game):<16}", style=colour)
                if state != "in":
                    line.append(f" {feeds.game_day(game)}", MUTED)
                line.truncate(width, overflow="ellipsis")
                out.append("\n")
                out.append_text(line)
            if not games:
                out.append("\nnone scheduled", MUTED)
        card.update(out)

    def show_nba_card(self):
        card = self.home.query_one("#card-nba", Static)
        stories = self.feed_data("nba") or []
        if not stories:
            card.update(Text(self.feed_status("nba") or "loading…", style=MUTED))
            return
        width = max(20, (card.size.width or 50) - 4)
        lines = []
        for number, story in enumerate(stories[:5], 1):
            line = Text.assemble((f"{number}. ", ACCENT), story["title"])
            line.truncate(width, overflow="ellipsis")
            lines.append(line)
        lines.append(Text("click to open · 6 for News", style=MUTED))
        card.update(Text("\n").join(lines))

    # ----- links and syncing

    def on_markdown_link_clicked(self, event):
        self.open_link(event.href)

    def open_link(self, link):
        # always copy. On the Mac the browser opens here. In a Rex session on the VM,
        # the Rex app showing it opens the link. Over plain SSH, copy only.
        self.copy_to_clipboard(link)
        if in_remote_rex():
            self.open_in_rex_app(link)
            return
        if os.environ.get("SSH_CONNECTION") or not on_mac():
            self.notify("Link copied — paste it in your browser")
            return
        self.open_url(link)
        self.notify("Opened on the Mac and copied.")

    @work(thread=True, exclusive=True, group="rex-open")
    def open_in_rex_app(self, link):
        ok = rex_open_url(link)
        message = "Opened in your browser and copied." if ok else "Link copied — paste it in your browser"
        self.call_from_thread(self.notify, message)

    def action_refresh(self):
        if self.building:
            self.notify("Already refreshing.")
            return
        self.building = True
        self.refresh_feeds(force=True)
        self.spinner = self.set_interval(0.1, self.tick_spinner)
        self.show_keys()
        self.build()

    def tick_spinner(self):
        self.spin += 1
        if self.screen_stack:
            self.show_keys()

    @work
    async def build(self):
        self.notify("Refreshing your calendar, email, weather and news. This takes a minute or two.", timeout=10)
        try:
            self.building = await asyncio.create_subprocess_exec(
                PYTHON, *BUILD,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
            output = (await self.building.communicate())[0].decode("utf-8", "replace").strip()
            if self.building.returncode:
                self.notify(refresh_problem(output), severity="error", timeout=30, markup=False)
            else:
                self.show_page()
                warning = next((line for line in page_path().read_text().splitlines()
                                if line.startswith("> **Warning:**")), None)
                if warning:
                    self.notify("Refreshed, but part is missing: "
                                + refresh_problem(warning.removeprefix("> **Warning:** ")),
                                severity="warning", timeout=20, markup=False)
                else:
                    self.notify(f"Up to date as of {datetime.now():%-I:%M %p}.")
        finally:
            # quitting cancels this task: stop the build and the Claude process it started
            process = self.building
            if isinstance(process, asyncio.subprocess.Process) and process.returncode is None:
                os.killpg(process.pid, signal.SIGTERM)
            self.building = None
            if self.spinner:
                self.spinner.stop()
            if self.screen_stack:
                self.show_keys()


if __name__ == "__main__":
    if sys.argv[1:2] == ["do"]:  # `today do add_todo words="..."`: run one action, no screen
        sys.exit(actions.main(sys.argv[2:]))
    # opens the mail reply watcher if it is not running, as the old briefing did
    try:
        from cleanup import start_watcher_tab
        start_watcher_tab()
    except Exception as error:
        print(f"today: mail watcher not started: {error}")
    Today().run()
