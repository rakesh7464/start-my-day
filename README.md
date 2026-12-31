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

## Showcase deck

A 13-slide walk-through of how this was built: [PDF](docs/showcase/Start-My-Day-showcase.pdf), or [download the slide file](docs/showcase/Start-My-Day-showcase.html?raw=1) and open it in a browser (arrow keys move, N shows speaker notes, F is full screen; it works offline).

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

## Build your own copy

This is a one-person tool, so a few settings are hard-coded for its owner. The steps below get it running for you. Budget an hour, most of it in the Google Cloud console.

### How it fits together

- **The app** (`today_tui.py`) reads files in `~/.local/share/today/` and shows them. It does no thinking of its own.
- **The briefing** (`today.py --build`) runs Claude Code headless (`claude -p`) with only the read-only Google Calendar and Gmail search tools allowed. Claude reads your calendars and writes the day's page as Markdown. Email lists are built from the raw tool results, never from Claude's wording.
- **Changing email** (trash, restore) goes straight to the Gmail API with your own OAuth token. No model is involved, so email text cannot steer what gets deleted.
- **Every action** the app, the phone bot, the schedule or Claude (via MCP) can take is defined once in `actions.py`. Each one is logged in the Runs view, and agents are only offered actions that can be undone.
- **A schedule** (plain cron) builds the briefing on weekday mornings, refreshes weather, the news sites and the team scores, and saves an end-of-day wrap-up.

### 1. What you need

- A Mac or Linux machine. An always-on Linux box (a small VM) works best, since the schedule and the phone bot run there and you can SSH in from a laptop or a phone.
- Python 3.10 or later, and [uv](https://docs.astral.sh/uv/). The scripts declare their own dependencies (Textual, the MCP SDK), so `uv run --script` installs them; there is no requirements file.
- [Claude Code](https://code.claude.com), installed at `~/.local/bin/claude` (the default; otherwise change `CLAUDE` in `today.py`) and signed in with a Claude account.
- The **Google Calendar** and **Gmail** connectors turned on for that Claude account (claude.ai → Settings → Connectors). Run `claude`, then `/mcp`, to check that both are connected.
- A Google account, and access to the [Google Cloud console](https://console.cloud.google.com/) to make an OAuth client.
- Optional: a Telegram account for the phone bot, and [glow](https://github.com/charmbracelet/glow) to read the briefing as styled Markdown outside the app (Mac).

### 2. Get the code and check it

```
git clone https://github.com/rakesh7464/start-my-day.git ~/start-my-day
cd ~/start-my-day
uv run --script tests/run.py      # offline; should end with "all tests passed"
```

### 3. Make it yours

Edit these before the first real run:

| Where | What to change |
|---|---|
| `today.py`, `CALENDARS` | Your calendars. `"primary"` is your main one; add others by their ID (Google Calendar → the calendar's settings → *Integrate calendar* → Calendar ID). |
| `feeds.py`, `WEATHER` | `latitude`, `longitude`, `timezone` and `temperature_unit` for your town. Open-Meteo needs no key. |
| `feeds.py`, `SITES` | The news sites shown beside Hacker News: one line each, with the site's RSS or Atom feed. |
| `feeds.py`, `SCHEDULE` | Your NBA team: change `16` (Minnesota Timberwolves) to your team's ESPN id. ESPN's public feed needs no key. |
| `today.py`, `PROMPT` | Optional: how the briefing is written and what counts as a top-three item. |
| `deploy/*.service` | The user name and paths (`/home/exedev/...`) if you run the bot as a service. |

Private settings go in `~/.config/today/` (create it with `mkdir -m 700 -p ~/.config/today`). Nothing in it belongs in git:

| File | Purpose |
|---|---|
| `senders` | Optional. One address or `@domain` per line that is always important and never offered for trash. Start a line with `!` to ignore a sender. |
| `keep` | Optional. Senders never offered for trash, but not marked important either. |
| `config` | Mac only: your own phone number or Apple ID, one per line, so notes you text yourself in Messages feed the briefing. Leave it out on Linux. |
| `gmail_token.json`, `telegram_token` | Written for you by the sign-in steps below. |

### 4. Build your first briefing

```
python3 today.py --build
uv run --script today_tui.py
```

The first build also works out your own address and your frequent contacts from your sent mail (saved in `~/.local/share/today/contacts.json`), so it takes a minute or two. If a section fails, the page starts with a **Warning** line that says what went wrong. "Calendar not read" usually means a connector is off: run `claude`, then `/mcp`.

At this point the app can show your day, to-dos, reading list, news (Hacker News, ZeroHedge, NBA scores and news) and weather, and list email. To pull in the latest information at any time, press `r` or click **⟳ Refresh** in the bottom-right corner. Press `?` in the app for every key.

### 5. Let it change Gmail (optional)

Listing email goes through the Claude connector; trashing and restoring needs your own Gmail API token.

1. In the Google Cloud console, create a project and enable the **Gmail API**.
2. Under *Google Auth Platform*, set up the consent screen as **External**, and add yourself as a **test user**. The app asks for `gmail.modify`, the narrowest scope that can trash.
3. Under *Clients*, create an OAuth client of type **Desktop app**, and download its JSON file.
4. Sign in:
   ```
   python3 cleanup.py login ~/Downloads/client_secret_XXXX.json
   ```
   A browser opens; sign in with the same Google account the connector uses (the app refuses any other). The token is saved to `~/.config/today/gmail_token.json` with owner-only permissions, and the downloaded file can be deleted.
   - **On a remote machine:** pick a port, forward it, and sign in from your laptop's browser:
     ```
     ssh -L 8765:127.0.0.1:8765 you@your-server
     TODAY_LOGIN_PORT=8765 python3 cleanup.py login ~/client_secret_XXXX.json
     ```
     Then open the printed link on your laptop.
5. Trashing starts in preview mode. When the lists look right, turn it on with `python3 cleanup.py trashing on` (`off` turns it back off). Everything trashed can be restored with `u` in the app, and Gmail keeps trash for 30 days.

While the consent screen is in *Testing*, Google expires the token after 7 days. The `gmail` workflow checks the sign-in every morning and tells you when to run `python3 cleanup.py login` again (no file needed after the first time).

### 6. Phone bot (optional)

```
python3 telegram_bot.py token     # paste the token from @BotFather (/newbot); input is hidden
python3 telegram_bot.py pair      # prints a code; send "/start CODE" to your bot
python3 telegram_bot.py run       # keep it running
```

Only the paired chat is listened to; messages from anyone else are dropped unread. To keep it running on Linux, copy `deploy/today-bot.service` to `/etc/systemd/system/`, fix the paths, then `sudo systemctl enable --now today-bot`.

### 7. Run it on a schedule

```
python3 workflows/run.py list           # what runs when
python3 workflows/run.py install-cron   # adds a marked block to your crontab
python3 workflows/run.py morning        # try one by hand
```

Output goes to `~/.local/share/today/cron.log`, and every run appears in the app's Runs view. `remove-cron` takes the block out again.

**Unattended Claude sign-in:** a normal `claude` login can expire, and the morning build then fails until you sign in again. For cron, run `claude setup-token` once and make `CLAUDE_CODE_OAUTH_TOKEN` available to the cron jobs (for example by adding it to the crontab block).

### 8. Let Claude use it (optional)

`mcp_server.py` offers the same read and undoable actions to any MCP client. Trashing email is never offered.

```
claude mcp add today -- uv run --script ~/start-my-day/mcp_server.py
```

Then ask Claude things like "what's on today?" or "add 'book dentist' to my to-dos".

### Where things live

| Path | Contents |
|---|---|
| `~/.config/today/` | Your tokens and settings (owner-only). |
| `~/.local/share/today/` | Daily pages (`YYYY-MM-DD.md` and `-wrap-up.md`), to-dos, reading list, reminders, the run log (`runs.jsonl`) and `cron.log`. |

### Troubleshooting

- **Morning build failed, "login" in `cron.log`:** the Claude sign-in expired. Run `claude` and `/login`, or set up `claude setup-token` (step 7).
- **"Calendar not read" or "Gmail was not fully searched":** a connector is disconnected. Run `claude`, then `/mcp`.
- **"Gmail sign-in needed":** run `python3 cleanup.py login`.
- **Started from cron, works by hand:** cron has a bare environment. Check that `claude` is at `~/.local/bin/claude` and that the token variable is set in the crontab.

## License

MIT. See [LICENSE](LICENSE).
