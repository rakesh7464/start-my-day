# Start My Day

A terminal morning briefing for one person: today's schedule, mail triage, to-dos, a reading list and reminders in a single [Textual](https://textual.textualize.io/) app, with a Telegram bot for the same actions from a phone.

It is a personal tool, shared as a worked example of a human-in-the-loop agent workflow. Every action that changes something (archive, trash, add a to-do) is previewed, logged and undoable, and nothing runs without a tap or a keypress.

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
