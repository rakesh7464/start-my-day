# Start My Day

A terminal morning briefing for one person: today's schedule, mail triage, to-dos, a reading list and reminders in a single [Textual](https://textual.textualize.io/) app, with a Telegram bot for the same actions from a phone.

It is a personal tool, shared as a worked example of a human-in-the-loop agent workflow. Every action that changes something (archive, trash, add a to-do) is previewed, logged and undoable, and nothing runs without a tap or a keypress.

## Screenshots

All screenshots are the real app, rendered from this code with invented sample data.

![Home: clock, weather, top three, to-dos, inbox and Hacker News](docs/screenshots/01-home.webp)

### Dashboard: every view side by side

![Dashboard with today's schedule, to-dos, reading list and email in one screen](docs/screenshots/02-dashboard.webp)

### Email triage

![Email view: to handle, unread and keep, trash candidates grouped by sender](docs/screenshots/03-email.webp)

### Zoomed in

<img src="docs/screenshots/04-dashboard-todos-and-email-zoom.webp" alt="Zoom on the dashboard's to-do list and email panes" width="420" align="right">

The dashboard's to-do list and email panes. Mark junk, delete and undo sit above the table; every change is undoable.

<br clear="right">

![Home clock with the next event and a three-day forecast](docs/screenshots/05-home-clock-and-weather-zoom.webp)

![Runs log: every action a schedule or Claude took, with time, job and result](docs/screenshots/06-runs-log-zoom.webp)

The Runs view logs everything a schedule or Claude did, so nothing happens out of sight.

### On a phone

Narrow terminals swap the sidebar for a row of view icons.

<img src="docs/screenshots/07-phone-home.webp" alt="Home screen at phone width" width="300"> <img src="docs/screenshots/08-phone-email.webp" alt="Email view at phone width" width="300">

## What is in here

- `today_tui.py`: the Textual app. Eight views, keyboard-driven, works at laptop and phone widths.
- `actions.py`: the registry of allowed actions. The app, the bot and the MCP server all go through it, so each action has one definition and one run log.
- `today.py`, `briefing.py`: build the daily briefing with a headless Claude run limited to read-only connector tools.
- `mail.py`, `gmail_api.py`, `cleanup.py`: mail triage and cleanup.
- `telegram_bot.py`, `capture.py`, `texts.py`, `inbox.py`, `shortcut_server.py`: capture to-dos from pasted or forwarded text. Only the to-dos are offered; nothing is added until you confirm.
- `todo_list.py`, `reading_list.py`, `reminders.py`, `feeds.py`, `notify.py`: the smaller pieces.
- `mcp_server.py`: exposes the same allowed actions to an MCP client.
- `deploy/`: example service and backup files.
- `tests/`: offline tests with fakes for mail, Claude and the network.

## Run it

```
uv run --script today_tui.py        # the app
uv run --script tests/run.py        # all tests, offline
```

Set your own calendar IDs in `today.py` (`CALENDARS`) and create a Telegram bot token and Gmail OAuth client for your own account. No credentials are stored in this repository; they live in `~/.config/today/` on your machine.

## License

No license is granted yet. Read it freely; ask before reusing.
