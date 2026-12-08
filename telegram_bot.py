"""Capture from your phone through your own Telegram bot.

Setup, once:
  1. In Telegram, message @BotFather, send /newbot and follow its steps.
  2. python3 telegram_bot.py token    asks for the token BotFather gave you and saves it
     privately (nothing shows as you paste). Never paste it into a chat.
  3. python3 telegram_bot.py pair     prints a code; send "/start CODE" to your bot.
  4. python3 telegram_bot.py run      keeps checking for messages (a server service later).

Only the paired chat is listened to. Messages from anyone else are dropped without being
stored or logged. How messages are sorted is in capture.py.
"""

import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

import actions
import capture
import inbox
import texts
import reading_list
import reminders

TOKEN_FILE = Path.home() / ".config/today/telegram_token"
STATE = actions.OUTPUT_DIR / "telegram.json"
API = "https://api.telegram.org/bot{token}/{method}"
POLL_SECONDS = 50
LISTEN_SECONDS = 20  # while running: look again this often, so reminders go out on time
PAIR_MINUTES = 10
MAX_PHOTO_BYTES = 10_000_000
FILE_API = "https://api.telegram.org/file/bot{token}/{path}"
PHOTOS = actions.OUTPUT_DIR / "photos"
KEEP_EDITABLE = 50  # to-do messages whose replies still edit the to-do


def token():
    if not TOKEN_FILE.exists():
        raise SystemExit(f"No bot token yet. See the setup steps: python3 {Path(__file__).name} help")
    if TOKEN_FILE.stat().st_mode & 0o077:
        raise SystemExit(f"{TOKEN_FILE} can be read by others; run: chmod 600 {TOKEN_FILE}")
    return TOKEN_FILE.read_text().strip()


def call(method, params, timeout=20):
    """One Bot API call. Errors never include the token, which sits in the address."""
    secret = token()
    request = urllib.request.Request(API.format(token=secret, method=method),
                                     data=urllib.parse.urlencode(params).encode())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            data = json.loads(answer.read())
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Telegram said {error.code} to {method}") from None
    except (urllib.error.URLError, OSError) as error:
        raise RuntimeError(f"cannot reach Telegram: {str(error).replace(secret, '***')}") from None
    if not data.get("ok"):
        raise RuntimeError(f"Telegram refused {method}: {data.get('description', '')[:100]}")
    return data["result"]


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else {"owner": None, "offset": 0}


def save(state):
    actions.OUTPUT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = STATE.with_name(f"{STATE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(state))
    temp.chmod(0o600)
    os.replace(temp, STATE)


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def pair():
    code = f"{secrets.randbelow(10**6):06d}"
    state = load()
    state["pair"] = {"hash": digest(code), "until": time.time() + PAIR_MINUTES * 60}
    save(state)
    return code


def fetch_file(path):
    """The bytes of a file Telegram holds. Errors never include the token."""
    secret = token()
    try:
        with urllib.request.urlopen(FILE_API.format(token=secret, path=path), timeout=30) as answer:
            return answer.read(MAX_PHOTO_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Telegram said {error.code} to the file download") from None
    except (urllib.error.URLError, OSError) as error:
        raise RuntimeError(f"cannot reach Telegram: {str(error).replace(secret, '***')}") from None


def save_photo(message):
    """Keep the largest size of a photo and note where it is. Returns the capture.Reply."""
    biggest = max(message["photo"], key=lambda p: (p.get("file_size") or 0, p.get("width", 0)))
    if (biggest.get("file_size") or 0) > MAX_PHOTO_BYTES:
        return capture.Reply("That photo is too big to keep (10 MB at most).")
    info = call("getFile", {"file_id": biggest["file_id"]})
    data = fetch_file(info["file_path"])
    if len(data) > MAX_PHOTO_BYTES:
        return capture.Reply("That photo is too big to keep (10 MB at most).")
    PHOTOS.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{time.strftime('%Y-%m-%d')}-{message['message_id']}.jpg"
    (PHOTOS / name).write_bytes(data)
    (PHOTOS / name).chmod(0o600)
    return capture.photo_note(name, message.get("caption") or "")


def forwarded_from(message):
    """Who a forwarded message came from, or None when it was not forwarded."""
    origin = message.get("forward_origin")
    if not origin and not (message.get("forward_date") or message.get("forward_from_chat")):
        return None
    origin = origin or {}
    user = origin.get("sender_user") or message.get("forward_from") or {}
    chat = origin.get("chat") or message.get("forward_from_chat") or {}
    return (user.get("first_name") or origin.get("sender_user_name")
            or message.get("forward_sender_name") or chat.get("title") or "someone")


def remember_editable(state, message_id, todo_id):
    """A reply to this message with new words changes that to-do."""
    edits = state.setdefault("edits", {})
    edits[str(message_id)] = todo_id
    for old in list(edits)[:-KEEP_EDITABLE]:
        del edits[old]
    save(state)


def deliver_due():
    """Send the reminders and event heads-ups that are due. Never stops the listening."""
    owner = load().get("owner")
    if not owner:
        return
    try:
        for item in reminders.due():
            late = time.time() - item["at"] > reminders.LATE_MINUTES * 60
            view = capture.reminder_message(item, late)
            try:
                reply(owner, view.text, view.rows, html=True)
            except RuntimeError as problem:
                if reminders.attempt(item["id"]) >= 5:  # a reminder Telegram will never take
                    reminders.mark_sent(item["id"])
                    actions.log_run("telegram:remind", "schedule", False, f"gave up: {problem}")
                continue
            reminders.mark_sent(item["id"])
        for key, minutes, start, label in reminders.nudges():
            view = capture.nudge_message(minutes, start, label)
            try:
                reply(owner, view.text, view.rows, html=True)
            except RuntimeError:
                continue  # tried again next time, until the event starts
            reminders.mark_nudged(key)
    except Exception as problem:  # a bad file or page must not stop messages arriving
        actions.log_run("telegram:remind", "schedule", False, type(problem).__name__)


def deliver_inbox():
    """Turn texts from the Shortcut into the to-do checklist. Never stops the listening."""
    state = load()
    owner = state.get("owner")
    if not owner:
        return
    try:
        for path in inbox.waiting():
            text = inbox.read(path).strip()
            key = "i" + path.name.split("-")[0][-9:]
            tasks = texts.find_tasks(text)
            pending = state.setdefault("pending", {})
            if tasks:
                pending[key] = {"tasks": tasks, "on": [True] * len(tasks)}
                view = capture.task_view(key, tasks, pending[key]["on"])
                words, rows = "📲 From your phone.\n" + view.text, view.rows
            else:
                pending[key] = text
                words = ("📲 From your phone. I didn't spot a to-do in this:\n"
                         + capture.esc(text[:600]) + "\n\nWhat should I do with it?")
                rows = capture.ask_rows(key)
            try:
                reply(owner, words, rows, html=True)
            except RuntimeError:
                pending.pop(key, None)
                continue  # the file stays: tried again next time
            for old in list(pending)[:-30]:
                del pending[old]
            save(state)
            inbox.done(path)
            actions.log_run("telegram:inbox", "capture", True, "found to-dos" if tasks else "asked")
    except Exception as problem:  # a bad file must not stop messages arriving
        actions.log_run("telegram:inbox", "capture", False, type(problem).__name__)


def markup(rows):
    """Inline buttons: rows of (label, callback data). Telegram allows 64 bytes of data."""
    def button(label, data):  # a web address opens the link; anything else is a tap for us
        return {"text": label, **({"url": data} if data.startswith(("http://", "https://"))
                                  else {"callback_data": data})}
    return json.dumps({"inline_keyboard": [[button(*b) for b in row] for row in rows]})


def chunks(text, size=4000):
    """Split at line ends so each part fits in one message (and an HTML tag never splits)."""
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:size])
            line = line[size:]
        if len(current) + len(line) + 1 > size and current:
            parts.append(current)
            current = ""
        current += ("\n" if current else "") + line
    return parts + [current] if current or not parts else parts


def reply(chat, text, rows=(), html=False, to=None):
    """Send text (split if long); buttons go on the last part. Returns the last message."""
    parts, sent = chunks(text), None
    for number, part in enumerate(parts):
        params = {"chat_id": chat, "text": part, "disable_web_page_preview": "true"}
        if html:
            params["parse_mode"] = "HTML"
        if rows and number == len(parts) - 1:
            params["reply_markup"] = markup(rows)
        if to and number == 0:
            params["reply_to_message_id"] = to
        sent = call("sendMessage", params)
    return sent


def edit(chat, message_id, text, rows=()):
    """Replace a message with new HTML text and buttons (none when rows is empty)."""
    params = {"chat_id": chat, "message_id": message_id, "text": text[:4000],
              "parse_mode": "HTML", "disable_web_page_preview": "true"}
    if rows:
        params["reply_markup"] = markup(rows)
    try:
        call("editMessageText", params)
    except RuntimeError as problem:
        if "not modified" not in str(problem):
            raise


def set_menu():
    """Show the / menu in Telegram. Never raises: the menu is only a convenience."""
    try:
        call("setMyCommands", {"commands": json.dumps(
            [{"command": name, "description": about} for name, about in capture.COMMANDS])})
    except RuntimeError:
        pass


def handle_press(state, query):
    """A button tap. Only the paired owner's taps count; anyone else's are dropped silently."""
    chat = (query.get("message") or {}).get("chat") or {}
    owner = state.get("owner")
    if owner is None or (query.get("from") or {}).get("id") != owner or chat.get("id") != owner:
        return False
    data, message_id = query.get("data") or "", query["message"]["message_id"]
    kind, _, arg = data.partition(":")
    if kind == "p":  # an answer to "what should I do with this?"
        key, _, choice = arg.partition(":")
        text = state.get("pending", {}).pop(key, None)
        save(state)
        if text is None:
            note, view = "That one expired.", capture.Reply("That one expired. Send it again.")
        else:
            view = capture.file_as(choice, text)
            note = view.text[:190]
    elif kind == "c":  # the to-do checklist
        key, _, choice = arg.partition(":")
        entry = state.get("pending", {}).get(key)
        if not isinstance(entry, dict):
            note, view = "That one expired.", capture.Reply("That one expired. Send it again.")
        elif choice.isdigit() and int(choice) < len(entry["on"]):
            entry["on"][int(choice)] = not entry["on"][int(choice)]
            save(state)
            note, view = "", capture.task_view(key, entry["tasks"], entry["on"])
        else:
            state["pending"].pop(key, None)
            save(state)
            chosen = [t for t, on in zip(entry["tasks"], entry["on"]) if on]
            if choice == "a" and chosen:
                view = capture.add_tasks(chosen)
                note = view.text[:190]
            else:
                note, view = "Nothing added.", capture.Reply("Nothing added.")
    else:
        note, view = capture.press(data)
    try:
        call("answerCallbackQuery", {"callback_query_id": query["id"], "text": note})
    except RuntimeError:
        pass  # only stops the spinner; the change is done
    if view and view.new:
        reply(chat["id"], view.text, view.rows, html=True)
    elif view:
        edit(chat["id"], message_id, view.text, view.rows)
        if view.todo:
            remember_editable(state, message_id, view.todo)
    actions.log_run("telegram:button", "capture", True, kind)
    return True


def handle_update(state, update):
    """Handle one update; returns True when it was from the owner."""
    if "callback_query" in update:
        return handle_press(state, update["callback_query"])
    message = update.get("message") or {}
    chat = (message.get("chat") or {})
    text = message.get("text") or message.get("caption") or ""
    if chat.get("type") != "private":
        return False
    if state.get("owner") is None:
        offer = state.get("pair")
        word, _, code = text.partition(" ")
        sent_at = message.get("date") or time.time()  # when you sent it, not when we read it
        if (word == "/start" and offer and sent_at < offer["until"]
                and secrets.compare_digest(digest(code.strip()), offer["hash"])):
            state["owner"], state["pair"] = chat["id"], None
            save(state)
            actions.log_run("telegram:pair", "capture", True, "paired")
            reply(chat["id"], "Paired. " + capture.HELP)
            set_menu()
        return False
    if chat.get("id") != state["owner"]:
        return False
    forwarder = forwarded_from(message)
    if forwarder and text:  # a forwarded link is saved with where it came from as the reason
        url, reason = reading_list.split_words(text)
        if url and not reason:
            text = f"{text} forwarded from {forwarder}"
    target = str((message.get("reply_to_message") or {}).get("message_id"))
    if message.get("photo"):
        answer = save_photo(message)
    elif text and not text.startswith("/") and target in state.get("edits", {}):
        answer = capture.edit_reply(state["edits"][target], text)
    else:
        answer = capture.respond(text)
    rows = answer.rows
    if answer.tasks:  # to-dos spotted in the text: a checklist to confirm
        key = str(message["message_id"])
        picked = [True] * len(answer.tasks)
        pending = state.setdefault("pending", {})
        pending[key] = {"tasks": list(answer.tasks), "on": picked}
        for old in list(pending)[:-30]:
            del pending[old]
        save(state)
        answer = capture.task_view(key, answer.tasks, picked)
        rows = answer.rows
        actions.log_run("telegram:message", "capture", True, "found to-dos")
        reply(chat["id"], answer.text, rows, html=True, to=message["message_id"])
        return True
    if answer.ask:  # plain words: keep them aside until a button says what they are
        key = str(message["message_id"])
        pending = state.setdefault("pending", {})
        pending[key] = text
        for old in list(pending)[:-30]:
            del pending[old]
        save(state)
        rows = capture.ask_rows(key)
        actions.log_run("telegram:message", "capture", True, "asked what to do")
    else:
        actions.log_run("telegram:message", "capture", not answer.text.startswith("Not saved"),
                        answer.text)
    sent = reply(chat["id"], answer.text, rows, html=True,
                 to=message["message_id"] if answer.ask else None)
    if answer.todo and sent:
        remember_editable(state, sent["message_id"], answer.todo)
    return True


def poll_once(wait=POLL_SECONDS):
    """Fetch and handle new messages once. Each is handled once, even after a restart."""
    state = load()
    updates = call("getUpdates", {"offset": state["offset"], "timeout": wait,
                                  "allowed_updates": '["message", "callback_query"]'}, timeout=wait + 15)
    for update in updates:
        state["offset"] = update["update_id"] + 1
        save(state)  # moved on first: a message that breaks something is not retried forever
        try:
            handle_update(state, update)
        except Exception as problem:
            actions.log_run("telegram:message", "capture", False, problem)
    return len(updates)


def run():
    print("Listening for your Telegram messages. Ctrl+C stops.", flush=True)
    set_menu()
    pause = 5
    while True:
        try:
            deliver_due()
            deliver_inbox()
            poll_once(wait=LISTEN_SECONDS)
            pause = 5
        except RuntimeError as problem:
            print(f"{time.strftime('%H:%M')} {problem}; trying again in {pause}s", flush=True)
            time.sleep(pause)
            pause = min(pause * 2, 300)


def save_token():
    import getpass
    secret = getpass.getpass("Paste the bot token from BotFather (it won't show), then Return: ").strip()
    if ":" not in secret or " " in secret:
        print("That doesn't look like a bot token (it has a colon in it, like 123456:ABC...).")
        return 1
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    TOKEN_FILE.touch(mode=0o600)
    TOKEN_FILE.chmod(0o600)
    TOKEN_FILE.write_text(secret + "\n")
    try:
        name = call("getMe", {})["username"]
    except RuntimeError as problem:
        print(f"Saved, but Telegram didn't accept it: {problem}")
        return 1
    print(f"Saved. Your bot is @{name}. Next: python3 telegram_bot.py pair")
    return 0


def main(argv):
    if argv[:1] == ["token"]:
        return save_token()
    if argv[:1] == ["pair"]:
        token()  # fail early if there is no token
        code = pair()
        print(f"Send this to your bot within {PAIR_MINUTES} minutes:\n\n  /start {code}\n\n"
              "Then run: python3 telegram_bot.py once   (or run, to keep listening)")
    elif argv[:1] == ["once"]:
        print(f"Handled {poll_once(wait=5)} updates.")
    elif argv[:1] == ["run"]:
        run()
    elif argv[:1] == ["unpair"]:
        state = load()
        state["owner"] = None
        save(state)
        print("Unpaired. Run pair again to link a chat.")
    else:
        print(__doc__.strip())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(0)
