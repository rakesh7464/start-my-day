"""Workflows, the run log they leave, and the crontab block, offline."""
import contextlib, io, json, os, shutil, subprocess, sys, tempfile, time
from datetime import date, datetime, timedelta
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="today-test-"))
os.environ["HOME"] = str(home)
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "workflows"))
sys.dont_write_bytecode = True
import run as workflows
import actions, briefing, feeds, gmail_api, reading_list, telegram_bot, todo_list
# the other feeds never touch the network in tests
feeds.wolves = lambda: {"record": "1-0", "standing": "", "last": [], "next": []}
feeds.nba_news = lambda: []
feeds.rss = lambda url: []

try:
    feeds.hacker_news = lambda: [{"title": "T"}]
    feeds.weather = lambda: {"days": [], "now": None}
    assert workflows.run("feeds") == 0
    assert feeds.load()["hn"]["data"] == [{"title": "T"}]

    def offline():
        raise OSError("no network")
    feeds.hacker_news = offline
    feeds.save({})
    assert workflows.run("feeds") == 1  # a failure is logged, not hidden

    todo_list.add("pay bill; call mom *")
    first = todo_list.load()["items"][0]["id"]
    todo_list.tick(first)
    reading_list.add("https://example.com/a", "Long read")
    assert workflows.run("wrap_up") == 0
    page = (actions.OUTPUT_DIR / f"{date.today().isoformat()}-wrap-up.md").read_text()
    assert "## Done today (1)\n- pay bill" in page and "- call mom · Top 3" in page, page
    assert "[Long read](https://example.com/a)" in page

    # the briefing needs Claude; with none here the build fails and says so in the log
    assert workflows.run("morning") == 1

    runs = actions.recent_runs(10)
    assert [(r["action"], r["ok"]) for r in runs[:4]] == [
        ("workflow:morning", False), ("workflow:wrap_up", True),
        ("workflow:feeds", False), ("workflow:feeds", True)], runs
    assert all(r["door"] == "schedule" for r in runs[:4])
    assert "no network" in runs[2]["note"]

    # the crontab block is added once, replaced in place, and removed cleanly
    block = workflows.cron_block("/usr/bin/python3")
    assert block.count("\n") == len(workflows.SCHEDULE) + 1 and "run.py morning" in block
    mine = "MAILTO=\"\"\n0 1 * * * backup\n"
    once = workflows.merged(mine, block)
    assert once.startswith(mine) and once.count(workflows.BEGIN) == 1
    assert workflows.merged(once, block) == once
    assert workflows.merged(once, "") == mine
    assert workflows.merged("", "") == ""
    assert workflows.main(["nope"]) == 2
    assert ("0 7 * * *", "gmail") in workflows.SCHEDULE

    # from here the bot is paired and Telegram is faked
    sent, markups = [], []
    def fake_call(method, params, timeout=20):
        assert method == "sendMessage" and params["chat_id"] == 111
        sent.append(params["text"])
        markups.append(params.get("reply_markup", ""))
        return {}
    telegram_bot.call = fake_call
    telegram_bot.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    telegram_bot.TOKEN_FILE.write_text("123:fake\n")
    telegram_bot.TOKEN_FILE.chmod(0o600)
    telegram_bot.save({"owner": 111, "offset": 0})
    feeds.hacker_news = lambda: [{"title": "T"}]
    feeds.weather = lambda: {"days": [], "now": None}
    alerts = actions.OUTPUT_DIR / "alerts.json"

    def fresh():
        sent.clear()
        alerts.unlink(missing_ok=True)

    todo_list.add("water plants; file taxes")
    data = todo_list.load()
    data["items"][-2]["due"] = date.today().isoformat()
    data["items"][-1]["due"] = (date.today() - timedelta(days=1)).isoformat()
    todo_list.save(data)

    # a successful morning: the day summary, with no email details or links
    built = """> **Warning:** Calendar not read (secretname). Run claude, then /mcp, to check it.

# Today

## Schedule
- **All day**: [Holiday](https://h.example/x)
- 9:30 AM Standup
- 14:00 Review https://meet.example/z
- All-day — School closed (Family)

## Emails to handle
- **Zed Sender**, Mon Nov 30: Zebra invoice *(starred)* [open](https://mail.google.com/a)
- **Zed Sender**, Mon Nov 30: Zebra receipt *(starred)* [open](https://mail.google.com/b)

## Unread cleanup
- 40 from a shop

## Top 3
1. [Call dentist](https://dentist.example/x)
2. Read https://bare.example/y today
"""

    def build_with(page, code=0, stderr=""):
        def fake_run(args, **kwargs):
            if not code:
                briefing.page_path().write_text(page)
            return subprocess.CompletedProcess(args, code, "", stderr)
        workflows.subprocess.run = fake_run

    real_run = subprocess.run
    try:
        fresh()
        build_with(built)
        assert workflows.run("morning") == 0
        summary = f"""Morning, {datetime.now():%a %b %d}

Top 3
1. Call dentist
2. Read today

Calendar
All day Holiday
All day School closed
09:30 Standup
14:00 Review

To-dos due: 2
Email: 2 to handle
Reading: 1 saved"""
        calendar_alert = "Start My Day: Morning briefing: calendar not read."
        assert sent == [summary, calendar_alert], sent
        for private in ("Zed", "Zebra", "secretname", "http"):
            assert not any(private in text for text in sent), private
        sent.clear()
        assert workflows.run("morning") == 0
        assert sent == [summary], sent  # the same warning alerts once a day

        fresh()
        build_with("> **Warning:** Email not read: secretname\n\n"
                   "> **Warning:** Unread cleanup not listed: secretname\n\n# Today\n")
        assert workflows.run("morning") == 0
        assert "Top 3\nnone\n\nCalendar\nnone\n" in sent[0] and "Email: not read" in sent[0], sent
        assert sent[1:] == ["Start My Day: Morning briefing: email not read.",
                            "Start My Day: Morning briefing: unread cleanup not listed."], sent

        # a page with only an all-day event still has a calendar
        fresh()
        build_with("# Today\n\n## Schedule\n- All day: Holiday\n")
        assert workflows.run("morning") == 0
        assert "Calendar\nAll day Holiday\n" in sent[0] and "Calendar\nnone" not in sent[0], sent

        # a failed morning alerts once, in fixed words
        fresh()
        build_with("", 1, "zebra-stderr")
        assert workflows.run("morning") == 1
        assert sent == ["Start My Day: morning failed. Details are in cron.log on today-vm."], sent
        assert workflows.run("morning") == 1
        assert len(sent) == 1, sent
    finally:
        workflows.subprocess.run = real_run

    # wrap-up: counts, capped lists, no links
    fresh()
    for number in range(11):
        todo_list.tick(todo_list.add(f"chore {number}")[0]["id"])
    todo_list.tick(todo_list.add("sent https://done.example/q form")[0]["id"])
    todo_list.add("see https://open.example/q soon *; one; two; three")
    assert workflows.run("wrap_up") == 0
    assert len(sent) == 1 and "http" not in sent[0] and "example" not in sent[0], sent
    # the buttons: up to 5 open to-dos to tick, star or snooze, then the shortcuts; no raw addresses
    pad = json.loads(markups[-1])["inline_keyboard"]
    assert len(pad) == 6 and [b["callback_data"][0] for b in pad[0]] == ["d", "s", "z"], pad
    assert [b["callback_data"] for b in pad[-1]] == ["n:t", "n:r"]
    assert "http" not in markups[-1] and "example" not in markups[-1], markups[-1]
    blocks = sent[0].split("\n\n")
    assert blocks[0] == f"Wrap-up, {datetime.now():%a %b %d}", blocks
    assert blocks[1].startswith("Done today: 13\n- pay bill\n") and blocks[1].count("\n- ") == 10, blocks
    assert blocks[2].startswith("Still open: 7\n") and blocks[2].count("\n- ") == 5, blocks
    assert "- see soon" in blocks[2] and blocks[3] == "Reading: 1 saved", blocks

    saved_items = todo_list.load()
    todo_list.save({**saved_items, "items": []})
    assert "Done today: 0\nnone\n\nStill open: 0\nnone" in workflows.wrap_up_message()
    todo_list.save(saved_items)

    # a to-do that is only an address still says where it goes
    todo_list.save({**saved_items, "items": []})  # alone, so the list cap cannot hide it
    todo_list.add("https://user:secret@www.dentist.test:8443/book/slot?t=abc")
    message = workflows.wrap_up_message()
    assert "- dentist.test (link)" in message.splitlines(), message
    for private in ("http", "www", "user", "secret", "8443", "book", "slot", "abc"):
        assert private not in message, (private, message)
    todo_list.save(saved_items)

    # titles for the phone
    for words, expected in [
        # Markdown links keep their words
        ("[Call dentist](https://dentist.example/x)", "Call dentist"),
        ("[Docs](HtTpS://example.com/a) today", "Docs today"),
        ("[Wiki](https://en.wikipedia.org/wiki/Foo_(bar))", "Wiki"),
        ("([Wiki](https://x.com/Foo_(bar)))", "(Wiki)"),
        ("[Site](www.example.com/page)", "Site"),
        # bare addresses go, the sentence stays
        ("Read https://bare.example/y today", "Read today"),
        ("Read HTTP://bare.example/y today", "Read today"),
        ("Call dentist: https://x.com", "Call dentist:"),
        ("read (see https://x.com/a), ok", "read (see), ok"),
        ("go to https://x.com/a, then home.", "go to, then home."),
        ("read https://en.wikipedia.org/wiki/Foo_(bar) now", "read now"),
        ("filter https://x.com/p?f[id]=3 later", "filter later"),
        ("see www.example.com/page soon", "see soon"),
        ("see WWW.example.com soon", "see soon"),
        # brackets left empty go too; brackets that were already empty stay
        ("pay (https://x.com) now", "pay now"),
        ("pay [https://x.com] now", "pay now"),
        ("pay <https://x.com>, now", "pay, now"),
        ("fix main() https://x.com", "fix main()"),
        # nothing but an address: its host
        ("https://example.com", "example.com (link)"),
        ("https://user:secret@example.com/p?t=abc", "example.com (link)"),
        ("www.example.com/page", "example.com (link)"),
        ("https://www.example.com/page", "example.com (link)"),
        ("http://host:8080/x", "host (link)"),
        ("https://example.com?t=abc#top", "example.com (link)"),
        ("<https://example.com/a>.", "example.com (link)"),
        ("(www.example.com)", "example.com (link)"),
        ("**https://example.com**", "example.com (link)"),
        ("https://one.test/a https://two.test/b", "one.test (link)"),
        ("[https://x.com/a](https://x.com/a)", "x.com (link)"),
        # bare domains are left alone, as are titles with no address
        ("lnkd.in/abc", "lnkd.in/abc"),
        ("read lnkd.in/abc", "read lnkd.in/abc"),
        ("awww.so cute", "awww.so cute"),
        ("  plain   words ", "plain words"),
        ("", ""),
    ]:
        assert workflows.title(words) == expected, (words, workflows.title(words))
    assert workflows.all_day_events("## Schedule\n- All day:\n") == ["All day event"]

    fresh()
    def broken():
        raise RuntimeError("zebra-wrap")
    saved_wrap_up = workflows.WORKFLOWS["wrap_up"]
    workflows.WORKFLOWS["wrap_up"] = broken
    assert workflows.run("wrap_up") == 1
    workflows.WORKFLOWS["wrap_up"] = saved_wrap_up
    assert sent == ["Start My Day: wrap_up failed. Details are in cron.log on today-vm."], sent

    # a message that cannot be built is logged by type only and changes nothing else
    fresh()
    def unbuildable():
        raise ValueError("zebra-build")
    saved_message = workflows.wrap_up_message
    workflows.wrap_up_message = unbuildable
    assert workflows.run("wrap_up") == 0
    workflows.wrap_up_message = saved_message
    note, line = actions.recent_runs(2)
    assert (note["action"], note["note"]) == ("notify:wrap_up", "ValueError"), note
    assert (line["action"], line["ok"]) == ("workflow:wrap_up", True), line
    assert "zebra-build" not in actions.RUNS.read_text() and sent == []

    # a feed alerts only when it has not updated for over 3 hours
    feeds.hacker_news = offline
    def feed_age(hours):
        good = {"at": time.time(), "data": [], "error": None}
        old = {"data": [], "error": "zebra-feed"}
        if hours:
            old["at"] = time.time() - hours * 3600
        feeds.save({"hn": old, "weather": good})
        fresh()
        assert workflows.run("feeds") == 1
        return list(sent)
    stale = ["Start My Day: hn feed has not updated for over 3 hours."]
    assert feed_age(0.01) == [] and feed_age(2) == []
    assert feed_age(4) == stale
    assert feed_age(None) == stale  # never fetched
    assert workflows.run("feeds") == 1 and sent == stale
    feeds.hacker_news = lambda: [{"title": "T"}]

    # the gmail check never shows the token, and says how to sign in again
    fresh()
    saved_access = gmail_api.access_token
    try:
        gmail_api.access_token = lambda: "zebra-access-token"
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            assert workflows.run("gmail") == 0
        assert output.getvalue() == "gmail: Gmail sign-in ok\n" and sent == []
        assert "zebra-access-token" not in actions.RUNS.read_text()

        def expired():
            raise RuntimeError(gmail_api.SIGN_IN_AGAIN)
        gmail_api.access_token = expired
        assert workflows.run("gmail") == 1 and workflows.run("gmail") == 1
        assert sent == ["Start My Day: " + workflows.GMAIL_SIGN_IN], sent
        assert "ssh -t -L 8765:127.0.0.1:8765 today-vm" in sent[0]
        assert "TODAY_LOGIN_PORT=8765 python3 ~/start-my-day/cleanup.py login" in sent[0]

        sent.clear()
        def unreachable():
            raise OSError("zebra-gmail")
        gmail_api.access_token = unreachable
        assert workflows.run("gmail") == 1
        assert sent == ["Start My Day: Gmail check failed."], sent
    finally:
        gmail_api.access_token = saved_access

    # Telegram being down never fails a workflow
    fresh()
    def down(method, params, timeout=20):
        raise RuntimeError("cannot reach Telegram")
    telegram_bot.call = down
    assert workflows.run("wrap_up") == 0
    feeds.hacker_news = offline
    feeds.save({})
    assert workflows.run("feeds") == 1
    telegram_bot.call = fake_call
    # without glow the briefing opens in less; nothing here really execs
    class Execed(Exception):
        pass

    calls = []
    def fake_exec(*args):
        calls.append(args[:2])  # never keep the environment: a failure would print it
        raise Execed  # a real exec never returns
    import today, cleanup
    saved = today.GLOW, today.build, os.execv, os.execve, cleanup.start_watcher_tab, sys.argv
    try:
        today.GLOW = str(home / "no-glow")
        today.build = lambda path: path.write_text("briefing\n")
        os.execv = os.execve = fake_exec
        cleanup.start_watcher_tab = lambda: None
        sys.argv = ["today", "--refresh"]
        try:
            today.main()
        except Execed:
            pass
        page = today.OUTPUT_DIR / f"{date.today().isoformat()}.md"
        assert calls == [("/usr/bin/less", ["less", "-R", str(page)])], calls
    finally:
        today.GLOW, today.build, os.execv, os.execve, cleanup.start_watcher_tab, sys.argv = saved
    print("workflows ok")
finally:
    shutil.rmtree(home)
