"""Phone capture through the Telegram bot, with Telegram faked out."""
import json, os, shutil, sys, tempfile, time
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="today-test-"))
os.environ["HOME"] = str(home)
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
import actions, briefing, capture, cleanup, feeds, gmail_api, mail, notify, reading_list, reminders
import telegram_bot as bot, todo_list
from datetime import datetime, timedelta

ME, STRANGER = 111, 999
inbox, sent, number = [], [], [0]
markups, edits, toasts, menus = [], [], [], []


def fake_call(method, params, timeout=20):
    if method == "sendMessage":
        assert len(params["text"]) <= 4000
        sent.append((params["chat_id"], params["text"]))
        markups.append(json.loads(params["reply_markup"]) if "reply_markup" in params else None)
        return {"message_id": 1000 + len(sent)}
    if method == "editMessageText":
        edits.append((params["message_id"], params["text"],
                      json.loads(params["reply_markup"]) if "reply_markup" in params else None))
        return {}
    if method == "answerCallbackQuery":
        toasts.append(params["text"])
        return True
    if method == "getFile":
        return {"file_path": "photos/file_1.jpg"}
    if method == "setMyCommands":
        menus.append(json.loads(params["commands"]))
        return True
    assert method == "getUpdates"
    return [u for u in inbox if u["update_id"] >= params["offset"]]


def message(text, chat=ME, kind="private", **extra):
    number[0] += 1
    inbox.append({"update_id": number[0], "message": {"message_id": number[0], "text": text,
                                                       "chat": {"id": chat, "type": kind}, **extra}})


def press(data, who=ME, message_id=2000):
    number[0] += 1
    inbox.append({"update_id": number[0], "callback_query": {
        "id": f"q{number[0]}", "from": {"id": who}, "data": data,
        "message": {"message_id": message_id, "chat": {"id": who, "type": "private"}}}})


def buttons(markup):
    return [(b["text"], b.get("callback_data") or b["url"]) for row in markup["inline_keyboard"] for b in row]


def replies(chat=ME):
    return [text for c, text in sent if c == chat]


try:
    bot.call = fake_call
    bot.TOKEN_FILE.parent.mkdir(parents=True)
    bot.TOKEN_FILE.write_text("123:fake\n")
    bot.TOKEN_FILE.chmod(0o644)
    try:
        bot.token(); raise AssertionError
    except SystemExit as problem: assert "chmod 600" in str(problem)
    bot.TOKEN_FILE.chmod(0o600)

    # before pairing, nothing is handled; a wrong or expired code does not pair
    code = bot.pair()
    message("todo buy milk"); message("/start 000000" if code != "000000" else "/start 111111")
    bot.poll_once()
    assert bot.load()["owner"] is None and sent == [] and todo_list.load()["items"] == []
    message(f"/start {code}", chat=ME)
    inbox[-1]["message"]["date"] = int(time.time())
    state = bot.load(); state["pair"]["until"] = time.time() + 1; bot.save(state)
    time.sleep(1.2)  # read after the code expired, but it was sent in time
    bot.poll_once()
    assert bot.load()["owner"] == ME and replies()[-1].startswith("Paired.")
    assert bot.load()["pair"] is None  # the code works once

    # messages from you are sorted; strangers and groups are dropped silently
    message("https://example.com/story for the flight")
    message("todo call dentist fri #home")
    message("note gate code changed")
    message("trash all")  # data, not a command
    message("todo buy milk", chat=STRANGER)
    message("todo group thing", kind="group")
    message("/today")
    bot.poll_once()
    mine = replies()
    assert mine[1] == "Saved to read: example.com", mine
    assert mine[2].startswith("Added to-do: call dentist (due ") and "#home" in mine[2]
    assert mine[3] == "Noted." and mine[4] == "What should I do with this?"
    assert mine[5].startswith("<b>Today:</b> 1 to-dos open, 1 to read."), mine[5]
    assert replies(STRANGER) == [] and len(mine) == 6
    assert [i["reason"] for i in reading_list.unread()] == ["for the flight"]
    # plain words are not saved until a button says what they are
    assert [i["text"] for i in todo_list.load()["items"]] == ["call dentist"]
    ask = buttons(markups[sent.index((ME, mine[4]))])
    assert [label for label, _ in ask] == ["To-do", "Note", "Ignore"], ask
    assert menus and [c["command"] for c in menus[-1]] == [
        "today", "todos", "read", "undo", "remind", "reminders", "email", "hn", "news", "wolves", "weather", "help"]
    notes = (actions.OUTPUT_DIR / "notes").glob("*.md")
    assert "gate code changed" in next(notes).read_text()

    # tapping To-do saves it as plain text, never as a command; the prompt turns into the result
    press(ask[0][1]); press(ask[0][1])  # the second tap finds it already used
    bot.poll_once()
    assert sorted(i["text"] for i in todo_list.load()["items"]) == ["call dentist", "trash all"]
    assert edits[-2][1] == "Added to-do: trash all" and buttons(edits[-2][2])[0][0] == "↩ Undo"
    assert toasts[-1] == "That one expired." and edits[-1][1].startswith("That one expired")
    # Undo takes it back; a stale Undo is refused
    undo_data = buttons(edits[-2][2])[0][1]
    press(undo_data); press(undo_data); bot.poll_once()
    assert [i["text"] for i in todo_list.load()["items"]] == ["call dentist"]
    assert edits[-1][1] == "Undone: add trash all" and toasts[-1].startswith("something else changed")
    # Note and Ignore, and a stranger's tap does nothing
    message("gate is 4411"); message("ignore me"); message("<b>hi</b> & bye")
    bot.poll_once()
    keys = [buttons(m) for m in markups[-3:]]
    press(keys[0][1][1]); press(keys[1][2][1]); press(keys[2][0][1], who=STRANGER)
    before = (len(edits), len(toasts))
    bot.poll_once()
    assert edits[-2][1] == "Noted." and edits[-1][1] == "Ignored. Nothing was saved."
    assert (len(edits), len(toasts)) == (before[0] + 2, before[1] + 2)  # the stranger got neither
    assert toasts[-1] == "Ignored. Nothing was saved."
    assert sorted(i["text"] for i in todo_list.load()["items"]) == ["call dentist"]
    assert "gate is 4411" in "".join(p.read_text() for p in (actions.OUTPUT_DIR / "notes").glob("*.md"))
    assert replies(STRANGER) == []
    # HTML in your words is shown as text, not read as formatting
    press(keys[2][0][1]); bot.poll_once()
    assert edits[-1][1] == "Added to-do: &lt;b&gt;hi&lt;/b&gt; &amp; bye"
    press(buttons(edits[-1][2])[0][1]); bot.poll_once()

    # /todos has tick, star and snooze buttons that change the list and can be undone
    todo_list.add("water plants; pay rent")
    message("/todos"); bot.poll_once()
    shown = replies()[-1]
    assert "<b>" in shown and "call dentist" in shown and "water plants" in shown
    pad = buttons(markups[-1])
    ids = {text.split(" ", 1)[1]: data.split(":")[1] for text, data in pad if text.startswith("✓")}
    rent = ids["pay rent"]
    press(f"d:{rent}"); bot.poll_once()
    assert ". pay rent" not in edits[-1][1] and toasts[-1] == "Done: pay rent"
    press(f"d:{rent}"); bot.poll_once()  # stale button: no second toggle
    assert toasts[-1] == "Already done." and next(
        i for i in todo_list.load()["items"] if i["text"] == "pay rent")["done"]
    press(f"s:{ids['water plants']}"); bot.poll_once()
    assert toasts[-1] == "Starred: water plants"
    press(f"z:{ids['call dentist']}"); bot.poll_once()
    assert toasts[-1].startswith("Snoozed") and ". call dentist" not in edits[-1][1]
    press(buttons(edits[-1][2])[-1][1]); bot.poll_once()  # undo the snooze
    assert ". call dentist" in edits[-1][1] and toasts[-1].startswith("Undone: snooze")
    press("d:99999"); bot.poll_once()
    assert toasts[-1] == "That to-do is gone."
    press("nonsense"); bot.poll_once()
    assert toasts[-1] == "I don't know that button."

    # /read: each link has Open (a web link) and Read (a tap); Read can be undone
    reading_list.add("https://example.org/two", "Two", "later", source="app")
    message("/read"); bot.poll_once()
    pad = markups[-1]["inline_keyboard"]
    assert replies()[-1].startswith("1. ") and "(for the flight)" in replies()[-1]
    assert [b["text"] for b in pad[0]] == ["1. 🔗 Open", "1. ✓ Read"] and pad[0][0]["url"].startswith("https://")
    link_id = pad[0][1]["callback_data"]
    press(link_id); press(link_id); bot.poll_once()
    assert toasts[-2].startswith("Read: ") and toasts[-1] == "Already read, or gone."
    assert len(reading_list.unread()) == 1
    undo_read = [b for b in buttons(edits[-2][2]) if b[0] == "↩ Undo"][0][1]
    press(undo_read); bot.poll_once()
    assert len(reading_list.unread()) == 2 and toasts[-1].startswith("Undone: ")

    # /undo offers the newest change, then takes it back on a tap; a stale tap is refused
    message("/undo"); bot.poll_once()
    offer = buttons(markups[-1])
    assert replies()[-1].startswith("Newest change:") and offer[0][0] == "↩ Undo it"
    reading_list.add("https://example.org/three", "Three", source="app")  # changes before the tap
    press(offer[0][1]); bot.poll_once()
    assert toasts[-1].startswith("something else changed")
    message("/undo"); bot.poll_once()
    press(buttons(markups[-1])[0][1]); bot.poll_once()
    assert toasts[-1] == "Undone: save Three" and len(reading_list.unread()) == 2

    # morning message: plain words with to-do buttons and shortcuts; shortcuts send new messages
    rows = capture.briefing_rows()
    assert rows[-1] == (("📋 All to-dos", "n:t"), ("📖 Reading list", "n:r"))
    assert 1 <= sum(r[0][1].startswith("d:") for r in rows) <= 5
    assert notify.send("Morning, test\n<not html>", rows) is True
    assert sent[-1][1] == "Morning, test\n<not html>" and ("📋 All to-dos", "n:t") in buttons(markups[-1])
    used = (len(edits), len(sent))
    press("n:t", message_id=3000); press("n:r", message_id=3000); bot.poll_once()
    assert len(edits) == used[0] and len(sent) == used[1] + 2  # the briefing is left alone
    assert "call dentist" in sent[-2][1] and sent[-1][1].startswith("1. ")
    assert notify.send("no buttons") and markups[-1] is None

    # reminders: set by message, listed, cancelled, sent when due with snooze buttons
    message("remind me to call mom tomorrow at 3pm"); message("/remind tomorrow 9am pay rent")
    message("remind me to nothing at all"); message("/reminders"); bot.poll_once()
    mine = replies()
    assert mine[-4].startswith("⏰ Reminder set for ") and mine[-4].endswith("call mom")
    assert "9:00 AM: pay rent" in mine[-3] and mine[-2].startswith("I couldn't find a time")
    assert [t for t, _ in buttons(markups[-1])] == ["1. ❌ Cancel", "2. ❌ Cancel"]
    assert mine[-1].count("\n") == 1 and mine[-1].startswith("1.") and "pay rent" in mine[-1]
    press(buttons(markups[-1])[0][1]); bot.poll_once()  # cancel the first from the list
    assert edits[-1][1].startswith("Cancelled: pay rent") and len(reminders.waiting()) == 1
    item = reminders.waiting()[0]
    data = reminders.load(); data["items"][0]["at"] = time.time() - 60; reminders.save(data)
    before = len(sent)
    bot.deliver_due(); bot.deliver_due()  # goes out once
    assert len(sent) == before + 1 and sent[-1][1] == "⏰ call mom"
    pad = buttons(markups[-1])
    assert [t for t, _ in pad] == ["💤 10 min", "💤 1 hour", "➕ To-do", "✓ OK"], pad
    press(pad[0][1]); press(pad[2][1]); press(pad[3][1]); bot.poll_once()
    assert edits[-3][1].startswith("💤 call mom\nI'll remind you again at ")
    assert edits[-2][1].startswith("Added to-do: call mom") and edits[-1][1] == "✓ call mom"
    assert len(reminders.waiting()) == 1 and reminders.waiting()[0]["id"] != item["id"]
    # late ones say so; one Telegram refuses is dropped after a few tries, not retried forever
    data = reminders.load(); data["items"][-1]["at"] = time.time() - 3600; reminders.save(data)
    bot.deliver_due(); assert "(was due " in sent[-1][1]
    reminders.add("in 1 minute broken"); data = reminders.load(); data["items"][-1]["at"] = 1; reminders.save(data)
    real = bot.call
    bot.call = lambda m, p, timeout=20: (_ for _ in ()).throw(RuntimeError("Telegram refused")) if m == "sendMessage" else real(m, p, timeout)
    for _ in range(5): bot.deliver_due()
    bot.call = real
    assert reminders.due() == []
    # a heads-up goes out once, 15 minutes or less before an event
    real_nudges = reminders.nudges
    reminders.nudges = lambda now=None: real_nudges(datetime.now().replace(hour=10, minute=20))  # 10:20
    briefing.page_path().write_text("## Schedule\n- 10:30 Standup\n- 23:59 Late thing\n\n**Free blocks:**\n- 1:00 AM-2:00 AM\n")
    before = len(sent)
    bot.deliver_due(); bot.deliver_due()
    assert len(sent) == before + 1 and sent[-1][1] == "⏰ In 10 min (10:30): Standup", sent[-1]
    reminders.nudges = real_nudges

    # email: open / to-do / trash with a confirm tap; trashing must be switched on; undo is exact
    asked, undone = [], []
    mail.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    mail.HANDLE.write_text(json.dumps({"date": datetime.now().strftime("%Y-%m-%d"), "me": "me@x", "rows": [
        {"thread": "aaaa1111aaaa1111", "who": "teacher@school.example", "subject": "Field trip <b>form</b>", "when": "2026-12-02", "reason": "protected sender"},
        {"thread": "bbbb2222bbbb2222", "who": "clinic@example.org", "subject": "Appointment", "when": "2026-12-02", "reason": "mentions appointment"}]}))
    gmail_api.change = lambda action, ids: (asked.append((action, list(ids))), list(ids))[1]
    message("/email"); bot.poll_once()
    pad = buttons(markups[-1])
    assert "Field trip &lt;b&gt;form&lt;/b&gt;" in replies()[-1] and "1. teacher@school.example" in replies()[-1]
    assert pad[0] == ("1. 🔗", "https://mail.google.com/mail/u/0/#inbox/aaaa1111aaaa1111")
    press("e:a:aaaa1111aaaa1111"); bot.poll_once()
    assert edits[-1][1].startswith("Added to-do: Reply: Field trip") and "teacher@school.example" in edits[-1][1]
    press("e:a:ffff0000ffff0000"); bot.poll_once()
    assert toasts[-1] == "that email is not on today's list"
    press("e:t:aaaa1111aaaa1111"); bot.poll_once()  # trashing is off: nothing moves
    assert toasts[-1] == "Trashing is off." and "switched off" in edits[-1][1] and asked == []
    cleanup.ENABLED.parent.mkdir(parents=True, exist_ok=True); cleanup.ENABLED.touch()
    press("e:t:aaaa1111aaaa1111"); bot.poll_once()
    assert edits[-1][1].startswith("Trash this email?") and asked == []  # asks first
    assert [t for t, _ in buttons(edits[-1][2])] == ["🗑 Yes, trash it", "Cancel"]
    press("e:y:aaaa1111aaaa1111"); bot.poll_once()
    assert asked == [("trash", ["aaaa1111aaaa1111"])] and toasts[-1] == "Trashed."
    assert "1. clinic@example.org" in edits[-1][1] and "teacher" not in edits[-1][1].split("\n", 1)[1]
    restore = [d for t, d in buttons(edits[-1][2]) if t == "↩ Restore"][0]
    press("e:y:ffff0000ffff0000"); bot.poll_once()  # not on the list: refused
    assert toasts[-1] == "that email is not on today's list" and len(asked) == 1
    press("e:u:1"); press(restore); bot.poll_once()  # a stale stamp is refused, the real one restores
    assert asked[-1] == ("untrash", ["aaaa1111aaaa1111"]) and toasts[-2].startswith("something else changed")
    assert "1. teacher@school.example" in edits[-1][1]
    # the phone's doors cannot trash anything else
    for door, name in (("capture", "trash_one_email"), ("confirmed", "add_todo"), ("confirmed", "trash_email")):
        try:
            actions.run(name, door, **({"thread": "aaaa1111aaaa1111"} if name == "trash_one_email" else {"words": "x"} if name == "add_todo" else {"ids": ["aaaa1111aaaa1111"]})); raise AssertionError(name)
        except actions.Refused: pass
    cleanup.ENABLED.unlink()
    # the morning message links to email only when there is some
    assert ("📧 Email", "n:e") in [b for r in capture.briefing_rows() for b in r]

    # reply to a to-do message to change it
    message("todo water the plant"); bot.poll_once()
    added_id = sent[-1][0] and max(i["id"] for i in todo_list.load()["items"])
    prompt_id = 1000 + len(sent)
    message("water the big plant fri #home", reply_to_message={"message_id": prompt_id}); bot.poll_once()
    item = next(i for i in todo_list.load()["items"] if i["id"] == added_id)
    assert item["text"] == "water the big plant" and item["list"] == "home" and item["due"], item
    assert replies()[-1].startswith("Updated: water the big plant (due ") and buttons(markups[-1])[0][0] == "↩ Undo"
    message("/todos", reply_to_message={"message_id": prompt_id}); bot.poll_once()  # commands still run
    assert "<b>" in replies()[-1]

    # photos are kept and noted; forwarded links say who they came from
    files = {}
    bot.fetch_file = lambda path: b"JPEGDATA"
    message("", photo=[{"file_id": "s", "file_size": 10, "width": 10}, {"file_id": "L", "file_size": 99, "width": 99}], caption="gate code sticker")
    message("", photo=[{"file_id": "x", "file_size": 20_000_000, "width": 9}])
    message("https://example.net/forwarded-story", forward_origin={"type": "user", "sender_user": {"first_name": "Sam"}})
    bot.poll_once()
    saved = list(bot.PHOTOS.glob("*.jpg"))
    assert len(saved) == 1 and saved[0].read_bytes() == b"JPEGDATA" and oct(saved[0].stat().st_mode & 0o777) == "0o600"
    assert replies()[-3] == "Noted, with the photo." and replies()[-2].startswith("That photo is too big")
    assert f"[photo {saved[0].name}] gate code sticker" in "".join(p.read_text() for p in (actions.OUTPUT_DIR / "notes").glob("*.md"))
    assert any(l["reason"] == "forwarded from Sam" for l in reading_list.unread())

    # /hn and /weather
    feeds.save({"weather": {"at": 9e12, "data": {"days": [{"date": "2026-12-04", "kind": "rain", "high": 48, "low": 42, "rain": 89}], "now": {"temp": 45, "kind": "cloudy"}}, "error": None},
                "hn": {"at": 9e12, "data": [{"title": "A <story>", "url": "https://a.example/x?a=1&b=2", "discussion": "https://news.ycombinator.com/item?id=1", "points": 5, "comments": 2}], "error": None}})
    message("/hn"); message("/weather"); bot.poll_once()
    assert replies()[-2] == '1. <a href="https://a.example/x?a=1&amp;b=2">A &lt;story&gt;</a> (5 pts, <a href="https://news.ycombinator.com/item?id=1">2 comments</a>)'
    assert replies()[-1] == "<b>Now:</b> 45° cloudy\nFri: 48°/42° rain, rain 89%"

    # /news (the other sites) and /wolves
    game = {"when": 0, "opponent": "DEN", "home": False, "state": "post", "us": 113, "them": 101, "won": True,
            "detail": "12/28 - 9:30 PM", "tv": "", "url": "https://espn.example/g?a=1&b=2"}
    feeds.save({"zh": {"at": 9e12, "data": [{"title": "Gold & <oil>", "url": "https://zh.example/a"}], "error": None},
                "wolves": {"at": 9e12, "data": {"record": "22-12", "standing": "1st", "last": [game],
                                                 "next": [{**game, "state": "pre", "home": True, "tv": "NBC", "url": ""}]}, "error": None},
                "nba": {"at": 9e12, "data": [{"title": "Big trade", "url": "https://espn.example/n"}], "error": None}})
    message("/news"); message("/wolves"); bot.poll_once()
    assert replies()[-2] == '<b>ZeroHedge</b>\n1. <a href="https://zh.example/a">Gold &amp; &lt;oil&gt;</a>', replies()[-2]
    assert replies()[-1] == ('<b>Timberwolves</b> 22-12 · 1st\n\n<b>Last 3</b>\n'
                             '<a href="https://espn.example/g?a=1&amp;b=2">W 113-101 @ DEN</a> · 12/28 - 9:30 PM\n\n'
                             '<b>Next 3</b>\nvs DEN · 12/28 - 9:30 PM · NBC\n\n'
                             '<b>NBA news</b>\n1. <a href="https://espn.example/n">Big trade</a>'), replies()[-1]

    # texts passed on from someone else: only the lines that look like tasks are offered
    import texts
    assert texts.find_tasks("Hey can you pick up milk on your way home? Also don't forget to call the school.\nok love you\nrunning late") == ["Pick up milk on your way home", "Call the school"]
    assert texts.find_tasks("We're out of coffee. We need eggs and bread!") == ["Buy coffee", "Get eggs and bread"]
    assert texts.find_tasks("Anna: lol\nAnna: please book the dentist; thanks") == ["Book the dentist"]
    assert texts.find_tasks("ok love you\nrunning late\nlol that's funny\nCan you believe it?") == []
    before_items = len(todo_list.load()["items"])
    message("Can you grab milk? Also remind the kids about homework.\nlove you"); bot.poll_once()
    assert replies()[-1].startswith("Looks like to-dos.") and "☑ Grab milk" in replies()[-1]
    check = buttons(markups[-1])
    assert [t for t, _ in check] == ["☑ Grab milk", "☑ Remind the kids about homework", "Add 2", "Not to-dos"], check
    assert len(todo_list.load()["items"]) == before_items  # nothing saved yet
    press(check[1][1]); bot.poll_once()  # untick the second
    assert [t for t, _ in buttons(edits[-1][2])][1:3] == ["☐ Remind the kids about homework", "Add 1"]
    press(buttons(edits[-1][2])[2][1]); bot.poll_once()
    assert [i["text"] for i in todo_list.load()["items"]][before_items:] == ["Grab milk"]
    press(check[2][1]); bot.poll_once()  # used already
    assert toasts[-1] == "That one expired."
    message("Please call the vet"); message("lol nothing here, see you at 6"); bot.poll_once()
    press(buttons(markups[-2])[-1][1]); bot.poll_once()  # Not to-dos
    assert toasts[-1] == "Nothing added." and replies()[-1] == "What should I do with this?"

    # texts from the iPhone Shortcut: the endpoint only queues; the bot sends the checklist
    import inbox as spool, shortcut_server as server, threading, urllib.request, urllib.error
    shortcut_server_key = server.make_key()
    assert oct(server.KEY_FILE.stat().st_mode & 0o777) == "0o600" and server.make_key() == shortcut_server_key
    httpd = server.serve(port=0, host="127.0.0.1")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(path, body, key=shortcut_server_key, kind="text/plain"):
        headers = {"Content-Type": kind, **({"X-Capture-Key": key} if key is not None else {})}
        try:
            with urllib.request.urlopen(urllib.request.Request(url + path, body, headers), timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as problem:
            return problem.code

    assert post("/texts", b"Can you grab milk?", key=None) == 401 and post("/texts", b"x", key="nope") == 401
    assert post("/other", b"x") == 404 and post("/texts", b"   ") == 400
    assert post("/texts", b"x" * (spool.MAX_BYTES + 1)) == 413
    assert spool.waiting() == []  # nothing got in without the key
    assert post("/texts", b"Please call the vet\nok love you") == 200
    assert post("/texts", json.dumps({"text": "lol see you at 6 <b>"}).encode(), kind="application/json") == 200
    assert post("/texts", b"{}", kind="application/json") == 400
    assert len(spool.waiting()) == 2 and oct(spool.waiting()[0].stat().st_mode & 0o777) == "0o600"
    assert "vet" not in actions.RUNS.read_text()  # the text never reaches the log
    count = len(sent)
    bot.deliver_inbox()
    assert len(sent) == count + 2 and spool.waiting() == []
    assert sent[-2][1].startswith("📲 From your phone.\nLooks like to-dos.") and "☑ Call the vet" in sent[-2][1]
    assert "didn't spot a to-do" in sent[-1][1] and "&lt;b&gt;" in sent[-1][1]
    before_items = len(todo_list.load()["items"])
    check = buttons(markups[-2]); press(check[-2][1]); bot.poll_once()
    assert [i["text"] for i in todo_list.load()["items"]][before_items:] == ["Call the vet"]
    # a send that fails leaves the text in the spool to try again
    post("/texts", b"Please book the dentist")
    real_reply = bot.reply
    bot.reply = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    bot.deliver_inbox(); assert len(spool.waiting()) == 1
    bot.reply = real_reply
    bot.deliver_inbox(); assert spool.waiting() == []
    for _ in range(server.FAIL_LIMIT): post("/texts", b"x", key="bad")
    assert post("/texts", b"x") == 429  # too many wrong keys: everyone waits a minute
    server.failures.clear()
    httpd.shutdown()

    # long replies are split, not cut
    big = "x" * 3000
    bot.reply(ME, big + "\n" + big + "\n" + "end", rows=[[("a", "b")]])
    assert [len(t) for c, t in sent[-2:]] == [3000, 3004]  # split at a line end, nothing lost
    assert markups[-2] is None and markups[-1] is not None
    bot.reply(ME, "y" * 9000)
    assert sum(len(t) for c, t in sent[-3:]) == 9000

    # handled once, even after a restart; the stranger's words are not in the log
    before = len(sent)
    bot.poll_once()
    assert len(sent) == before
    runs = actions.RUNS.read_text()
    assert "buy milk" not in runs and "group thing" not in runs and "gate is 4411" not in runs
    assert oct(bot.STATE.stat().st_mode & 0o777) == "0o600"

    # replies and refusals
    assert capture.handle("todo ").startswith("Not saved")
    assert capture.handle("") .startswith("That one was empty")
    assert "Call" not in capture.handle("/read") and "example.com" in capture.handle("/read")
    assert "call dentist" in capture.handle("/todos")
    try:
        actions.run("trash_email", "capture", ids=["x"]); raise AssertionError
    except actions.Refused: pass
    print("telegram ok")
finally:
    shutil.rmtree(home)
