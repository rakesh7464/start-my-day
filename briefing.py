"""Reading the morning briefing page: its schedule, reading links, to-dos and Top 3.

No dependencies, so the app, the command line and the MCP server can all use it.
"""

import re
from datetime import datetime

import today

TODO = re.compile(r"^\s*- \[[ xX]\] (.+)$", re.MULTILINE)
BUILT = re.compile(r"^\*Built (\d\d:\d\d)\*$", re.MULTILINE)
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def page_path():
    return today.OUTPUT_DIR / f"{datetime.now():%Y-%m-%d}.md"


def split_page(markdown):
    """Return (schedule text, reading text, to-do items) from a briefing page."""
    intro, *parts = re.split(r"^(?=## )", markdown, flags=re.MULTILINE)
    schedule, reading, todos = [], [], []
    for part in parts:
        title = part.splitlines()[0][3:].lower()
        if title.startswith(("email", "unread")):
            continue  # the Email panel shows these as a table
        elif title.startswith("to-do"):
            todos.append(part)
        elif title.startswith("reading"):
            reading.append(part.split("\n", 1)[-1])
        else:
            schedule.append(part)
    schedule.insert(0, re.sub(r"^# .*$", "", intro, flags=re.MULTILINE).strip())
    tidy = lambda chunks: BUILT.sub("", "\n".join(chunks)).strip() or "Nothing"
    return tidy(schedule), tidy(reading), list(dict.fromkeys(TODO.findall("".join(todos))))


EVENT = re.compile(r"^(\d{1,2})(?::(\d\d))?\s*([ap]\.?m\.?)?\s*(?:[–—-]\s*(\d{1,2})(?::(\d\d))?\s*"
                   r"([ap]\.?m\.?)?)?\s*:?\s*(.*)$", re.IGNORECASE)


def schedule_lines(markdown):
    """The lines of today's schedule section."""
    found = re.search(r"^## (?:schedule|today)[^\n]*\n(.*?)(?=^## |\Z)", markdown,
                      re.MULTILINE | re.DOTALL | re.IGNORECASE)
    return found.group(1).splitlines() if found else []


def minutes_after_midnight(hour, minute, half):
    hour, minute = int(hour), int(minute or 0)
    half = (half or "").lower()[:1]
    if half == "p" and hour < 12:
        hour += 12
    elif half == "a" and hour == 12:
        hour = 0
    return hour * 60 + minute if hour < 24 and minute < 60 else None


def parse_event(line):
    """(start, end or None, label) from a timed bullet, else None. Times are minutes after midnight."""
    line = line.strip()
    if not line.startswith(("-", "*", "•")):
        return None
    plain = re.sub(r"[*_`]", "", line.lstrip("-*• ")).strip()
    parts = EVENT.match(plain)
    if not parts or not (parts.group(2) or parts.group(3) or parts.group(6)):
        return None
    hour, minute, own_half, end_hour, end_minute, end_half, rest = parts.groups()
    start = minutes_after_midnight(hour, minute, own_half or end_half)
    end = minutes_after_midnight(end_hour, end_minute, end_half) if end_hour else None
    if start is None:
        return None
    # "11:30–1:00 PM": the am/pm belongs to the end, so the start is in the other half of the day
    if not own_half and end_half and end is not None and start > end:
        start = (start + 720) % 1440
    return start, end, re.split(r",| \(|\. ", rest)[0].strip() or "event"


def events_today(markdown):
    """[(minutes after midnight, label)] from the bullets of today's schedule section."""
    lines = []
    for line in schedule_lines(markdown):
        if "free block" in line.lower():  # what follows is free time, not events
            break
        lines.append(line)
    events = filter(None, map(parse_event, lines))
    return sorted((start, label) for start, _, label in events)


def running(markdown, minutes):
    """(end, label) of the event under way at `minutes` that ends first, or None.

    An end past midnight is more than 1440. Free time is not an event.
    """
    under_way = []
    for line in schedule_lines(markdown):
        if "free block" in line.lower():
            break
        event = parse_event(line)
        if not event or event[1] is None or event[2].lower().startswith("free"):
            continue
        start, end, label = event
        if end < start:
            end += 1440
        if start <= minutes < end:
            under_way.append((end, label))
    return min(under_way, default=None)


def top_three(markdown):
    """The briefing's Top 3, as short titles."""
    found = re.search(r"^## Top 3[^\n]*\n(.*?)(?=^## |\Z)", markdown, re.MULTILINE | re.DOTALL)
    items = []
    for line in (found.group(1).splitlines() if found else []):
        number = re.match(r"\s*\d+\.\s+(.*)", line)
        if number:
            bold = re.match(r"\*\*(.+?)\*\*", number.group(1))
            words = bold.group(1) if bold else number.group(1)
            items.append(re.sub(r"[*_`]", "", words).rstrip(". "))
    return items[:3]
