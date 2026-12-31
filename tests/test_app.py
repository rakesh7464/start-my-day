# /// script
# requires-python = ">=3.10"
# dependencies = ["textual>=6,<9"]
# ///
import asyncio, json, os, shutil, sys, tempfile, time, subprocess
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parent
home = Path(tempfile.mkdtemp(prefix="today-test-"))
os.environ["HOME"] = str(home)
os.environ.pop("REX_SESSION", None)
(home / ".local/bin").mkdir(parents=True)
shutil.copy(HERE / "fakes/claude", home / ".local/bin/claude")
(home / ".local/bin/claude").chmod(0o755)
(home / ".config/today").mkdir(parents=True)
(home / ".config/today/senders").write_text("@school.org\n")
data = home / ".local/share/today"
data.mkdir(parents=True)
app_copy = home / "app"
shutil.copytree(REPO, app_copy, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests"))
shutil.copy(HERE / "fakes/gmail_api.py", app_copy / "gmail_api.py")
sys.path.insert(0, str(app_copy))
sys.dont_write_bytecode = True
import cleanup, mail, reading_list, today, today_tui, todo_list
import feeds, time as _t
SAMPLE_HN = [{"title": f"Story number {i} about terminals and pixels", "url": f"https://www.site{i}.com/a",
              "discussion": f"https://news.ycombinator.com/item?id={i}", "points": 100 + i, "comments": 10 * i,
              "by": f"user{i}", "time": _t.time() - 3600 * i} for i in range(1, 6)]
SAMPLE_W = feeds.parse_weather({"daily": {"time": ["2026-11-29", "2026-11-30", "2026-12-01"],
    "weather_code": [0, 3, 73], "temperature_2m_max": [28.4, 31, 22], "temperature_2m_min": [14, 19.2, 9],
    "precipitation_probability_max": [0, 10, 60]}, "current": {"temperature_2m": 21.6, "weather_code": 0}})
feeds.hacker_news = lambda: SAMPLE_HN
feeds.weather = lambda: SAMPLE_W


def sample_game(day, mine, theirs, home, us=None, them=None, state="post"):
    side = lambda team, id, where, score, won: {"id": id, "homeAway": where, "winner": won,
        "team": {"abbreviation": team}, **({"score": {"value": score}} if score is not None else {})}
    return {"date": day, "links": [{"rel": ["summary", "desktop", "event"], "href": f"https://espn.example/{theirs}"}],
            "competitions": [{"status": {"type": {"completed": state == "post", "state": state, "shortDetail": "Q3 4:12"}},
                              "broadcasts": [{"media": {"shortName": "NBA TV"}}],
                              "competitors": [side(mine, "16", "home" if home else "away", us, (us or 0) > (them or 0)),
                                              side(theirs, "9", "away" if home else "home", them, (them or 0) > (us or 0))]}]}
SAMPLE_SCHEDULE = {"team": {"id": "16", "recordSummary": "22-12", "standingSummary": "1st in Northwest Division"},
    "events": [sample_game("2026-12-20T01:00Z", "MIN", "LAL", True, 99, 90),
               sample_game("2026-12-26T01:00Z", "MIN", "OKC", True, 107, 114),
               sample_game("2026-12-28T01:30Z", "MIN", "GS", False, 104, 105),
               sample_game("2026-12-29T03:30Z", "MIN", "DEN", False, 113, 101),
               sample_game("2099-01-03T00:00Z", "MIN", "IND", False, state="pre"),
               sample_game("2099-01-04T00:00Z", "MIN", "SA", True, state="pre"),
               sample_game("2099-01-06T00:00Z", "MIN", "PHX", True, state="pre"),
               sample_game("2099-01-08T00:00Z", "MIN", "BOS", True, state="pre")]}
SAMPLE_WOLVES = feeds.parse_schedule(SAMPLE_SCHEDULE)
SAMPLE_NBA = feeds.parse_nba_news({"articles": [
    {"headline": "A preview", "links": {"web": {"href": "http://www.espn.com/nba/preview?gameId=1"}}},
    {"headline": "Other sport", "links": {"web": {"href": "https://www.espn.com/nfl/story/_/id/2/x"}}},
    {"headline": "Wolves win big", "published": "2026-12-31T12:00:00Z",
     "links": {"web": {"href": "https://www.espn.com/nba/story/_/id/1/wolves"}}}]})
SAMPLE_ZH = feeds.parse_feed(b"""<?xml version="1.0"?><rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
<item><title>Markets  slide</title><link>https://www.zerohedge.com/markets/slide</link><dc:creator>Tyler Durden</dc:creator>
<pubDate>Thu, 31 Dec 2026 13:23:59 +0000</pubDate></item><item><title>No link</title></item></channel></rss>""")
feeds.wolves = lambda: SAMPLE_WOLVES
feeds.nba_news = lambda: SAMPLE_NBA
feeds.rss = lambda url: SAMPLE_ZH

assert str(today.OUTPUT_DIR).startswith(str(home))
sent = []
cleanup.send = sent.append

day = f"{datetime.now():%Y-%m-%d}"
def stub(**cfg): (home / "stub.json").write_text(json.dumps(cfg))
def calls():
    p = home / "calls.log"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
def trashed_calls(): return [i for t, ids in calls() if t == "trash" for i in ids]

def reset():
    for p in data.iterdir(): p.unlink()
    (home / "calls.log").unlink(missing_ok=True); sent.clear(); stub()
    group = {"n": 1, "sender": "deals_x@shop.com", "ids": ["a1", "a2", "a3"], "first": day, "last": day,
             "rows": [{"thread": i, "when": day, "subject": f"Sale [bold] {i}"} for i in ["a1", "a2", "a3"]]}
    cleanup.save(cleanup.PENDING, {"total": 5, "important": [{"who": "t@school.org", "subject": "Trip",
        "when": day, "thread": "b1", "reason": "protected sender"}], "groups": [group], "waiting": 0,
        "unsure": {"x@y.com": 1}, "complete": True, "me": "me@gmail.com", "date": day,
        "sent": True, "handled_until": 1})
    mail.HANDLE.write_text(json.dumps({"date": day, "me": "me@gmail.com", "rows": [
        {"thread": "c1", "who": "boss@work.com", "subject": "Review", "when": day, "reason": "starred"}]}))
    today_tui.page_path().write_text("# Day\n\n## To-dos\n- [ ] milk\n- [ ] taxes\n\n## Reading list\nNothing\n")

def visible_threads(app): return [r.get("thread") or r.get("group") for r in app.mail_rows if r["kind"] in ("email", "group")]
def threads(app): return [r.get("thread") or r.get("group") for r in app.mail_rows if r["kind"] in ("email", "group")]
def mark(app, key, kind="email"):
    app.mark_mail(next(r for r in app.mail_rows if r["kind"] == kind and (r["thread"] if kind == "email" else r["group"]) == key))

async def until(pilot, check):
    for _ in range(100):
        if check(): return
        await pilot.pause(0.1)
    raise AssertionError("timed out")

async def confirm(app, pilot, yes=True):
    await until(pilot, lambda: len(app.screen_stack) > 1)
    await pilot.pause()
    words = str(app.screen.query_one("Static").render())
    await pilot.click("#yes" if yes else "#no")
    await until(pilot, lambda: len(app.screen_stack) == 1)
    return words


def keys_for(words):
    return ["space" if c == " " else "number_sign" if c == "#" else "semicolon" if c == ";" else c for c in words]

async def command(pilot, app, words):
    app.open_prompt(""); await pilot.pause()
    await pilot.press(*keys_for(words), "enter"); await pilot.pause()

async def main():
    reset()
    app = today_tui.Today()
    today_tui.on_mac = lambda: True  # link tests expect the Mac, wherever they run
    os.environ.pop("REX_BLOCK", None)  # never reach a real Rex app from a test
    opened = []
    app.open_url = lambda url, **kw: opened.append(url)
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(0.3)
        def texts(): return [i["text"] for i in app.todo_rows if i]
        def row_of(text): return next(n for n, i in enumerate(app.todo_rows) if i and i["text"] == text)
        def item(text): return app.todo_rows[row_of(text)]
        lst = app.query_one("#list")
        def go(text): lst.focus(); lst.move_cursor(row=row_of(text), animate=False)
        assert app.view == "home" and app.focused.id == "home" and not app.narrow
        await until(pilot, lambda: len(app.stories) == 5)
        assert "Story number 1" in str(app.query_one("#card-news").render())
        await until(pilot, lambda: app.feed_data("wolves"))
        assert "Markets slide" in str(app.query_one("#card-news").render())
        wolves_card = str(app.query_one("#card-wolves").render())
        assert "W 113-101 @ DEN" in wolves_card and "L 107-114 vs OKC" in wolves_card and "LAL" not in wolves_card
        assert "@ IND" in wolves_card and "BOS" not in wolves_card, wolves_card
        assert app.query_one("#card-wolves").border_title == "Timberwolves · 22-12"
        assert "Wolves win big" in str(app.query_one("#card-nba").render())
        assert "Wolves 22-12" in str(app.query_one("#side-weather").render())
        assert "28°" in str(app.query_one("#day0").render())
        assert "Rust" not in str(app.query_one("#card-top3").render())
        # a Home card opens its view; the sidebar opens views by click and by keys
        await pilot.click("#card-inbox"); await pilot.pause()
        assert app.view == "email" and app.focused.id == "mail"
        await pilot.click("#nav", offset=(4, 6)); await pilot.pause()  # "News"
        assert app.view == "news" and app.focused.id == "hn", app.view
        await pilot.press("enter"); assert opened[-1] == "https://www.site1.com/a"
        await pilot.press("down", "c"); assert opened[-1].endswith("item?id=2")
        # the Wolves card lands on the newest result; Enter opens the game page
        await pilot.press("1"); await pilot.pause()
        await pilot.click("#card-wolves"); await pilot.pause()
        assert app.view == "news" and app.focused.id == "hn"
        await pilot.press("enter"); assert opened[-1] == "https://espn.example/DEN", opened[-1]
        await pilot.press("1"); await pilot.pause()
        await pilot.click("#card-nba"); await pilot.pause()
        await pilot.press("enter"); assert opened[-1] == "https://www.espn.com/nba/story/_/id/1/wolves"
        count = len(opened)
        await pilot.press("c"); assert len(opened) == count  # no comments outside Hacker News
        await pilot.press("1"); await pilot.pause()
        await pilot.click("#nav", offset=(4, 6)); await pilot.pause()
        app.go_to_section("hn"); await pilot.press("down", "c"); assert opened[-1].endswith("item?id=2")
        # in a Rex session on the VM, Enter asks the Rex app on the Mac to open the link
        rex_opened, real = [], (today_tui.in_remote_rex, today_tui.rex_open_url)
        today_tui.in_remote_rex = lambda: True
        today_tui.rex_open_url = lambda url: rex_opened.append(url) or True
        await pilot.press("up", "enter"); await until(pilot, lambda: rex_opened == ["https://www.site1.com/a"])
        assert opened[-1].endswith("item?id=2")  # the local browser was not used
        today_tui.in_remote_rex, today_tui.rex_open_url = real
        # on the VM outside Rex, Enter only copies
        today_tui.on_mac, before = lambda: False, len(opened)
        await pilot.press("enter"); await pilot.pause()
        assert len(opened) == before and app.clipboard == "https://www.site1.com/a"
        today_tui.on_mac = lambda: True
        await pilot.press("3"); assert app.view == "todos" and app.focused.id == "list"
        assert texts() == ["milk", "taxes"], texts()
        # keys typed into the add field stay text
        await pilot.press("a"); assert app.focused.id == "add"
        await pilot.press("1", "q", "u", "4")
        assert app.query_one("#add").value == "1qu4"
        await pilot.press("escape"); assert app.focused.id == "list" and app.query_one("#add").value == ""

        # email: one row per sender group until opened; section heads are skipped
        await pilot.press("4"); assert app.focused.id == "mail" and app.current == "email"
        mtable = app.query_one("#mail")
        shown = lambda: [r.get("thread") or r.get("group") for r in app.shown_mail if r["kind"] != "head"]
        assert shown() == ["c1", "b1", "deals_x@shop.com"], shown()
        assert "2 emails to handle" in str(app.query_one("#email").border_subtitle)
        assert "2 emails to handle" in str(app.query_one("#topbar").render())
        assert "2 emails to handle" in str(app.query_one("#card-inbox").render())
        assert "Minneapolis\n" in str(app.query_one("#side-weather").render())
        assert mtable.kinds[mtable.cursor_row] != "head"
        await pilot.press("o"); assert opened[-1].endswith("#all/c1")
        await pilot.press("down", "down"); assert app.highlighted_mail()["kind"] == "group"
        await pilot.press("enter"); assert shown()[-3:] == ["a1", "a2", "a3"]
        await pilot.press("down"); assert app.highlighted_mail()["thread"] == "a1"
        await pilot.press("left"); assert "a1" not in shown() and app.highlighted_mail()["kind"] == "group"
        await pilot.press("up"); await pilot.press("space"); assert app.marked == {"b1"}
        assert "Delete 1" in str(app.query_one("#delete-marked").label)
        await pilot.press("space"); assert not app.marked
        assert app.query_one("#delete-marked").disabled
        # toolbar: mark all junk, then clear
        await pilot.click("#select-junk"); await pilot.pause()
        assert app.marked_groups == {"deals_x@shop.com"} and app.focused.id == "mail"
        await pilot.press("s"); assert not app.marked_groups
        stub(read=["a2", "c1"])
        mark(app, "c1"); mark(app, "b1"); mark(app, "deals_x@shop.com", "group")
        await pilot.press("d")
        words = await confirm(app, pilot, yes=False)
        assert "READ, IMPORTANT: boss@work.com" in words and "Move 4 conversations" in words, words
        assert not trashed_calls()
        await pilot.click("#delete-marked"); await confirm(app, pilot)
        await until(pilot, lambda: not app.job)
        assert sorted(trashed_calls()) == ["a1", "a3", "b1", "c1"], trashed_calls()
        assert threads(app) == ["deals_x@shop.com", "a2"], threads(app)
        await pilot.press("u"); words = await confirm(app, pilot)
        assert "4 emails deleted in the app" in words, words
        await until(pilot, lambda: not app.job)
        assert len(threads(app)) == 6

        # to-dos: the add field, several at once, a command, plain words in the command line
        await pilot.press("3"); assert app.focused.id == "list"
        await pilot.press("a")
        app.query_one("#add").value = "renew tabs by fri #errands; call dentist tomorrow *; trash out every wed"
        await pilot.press("enter"); await pilot.pause()
        assert app.focused.id == "list"
        assert item("renew tabs")["list"] == "errands" and item("call dentist")["star"]
        assert item("trash out")["every"] == "wed"
        assert texts()[0] == "call dentist", texts()
        assert lst.kinds[0] == "head"  # TOP 3
        await command(pilot, app, "buy stamps")
        assert "buy stamps" in texts()
        assert not app.query_one("#prompt").display and app.query_one("#keys").display
        # enter opens the sheet; Done ticks it
        go("milk"); await pilot.press("enter")
        await until(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.pause(); await pilot.click("#done"); await pilot.pause()
        assert item("milk")["done"]
        # edit fills the add field
        go("taxes"); await pilot.press("e")
        assert app.focused.id == "add" and app.query_one("#add").value == "taxes"
        await pilot.press("space", "number_sign", "h", "enter"); await pilot.pause()
        assert item("taxes")["list"] == "h", item("taxes")
        # star, snooze, undo, repeat
        go("taxes"); await pilot.press("f"); assert item("taxes")["star"]
        go("renew tabs"); await pilot.press("z")
        assert "renew tabs" not in texts() and app.todo_counts["snoozed"] == 1
        assert "snoozed" in app.query_one("#todos").border_subtitle
        await pilot.press("u"); assert "renew tabs" in texts()
        due = item("trash out")["due"]
        go("trash out"); await pilot.press("space")
        assert item("trash out")["due"] > due and not item("trash out")["done"]
        # lists and waiting
        await command(pilot, app, "/todo #errands")
        assert texts() == ["renew tabs"], texts()
        await command(pilot, app, "/todo")
        await command(pilot, app, "/wait refund from vendor")
        assert item("refund from vendor")["wait"]
        # save a link to read later from inside the app
        before = len(reading_list.unread())
        await command(pilot, app, "/read https://example.com/post worth a look")
        saved = [i for i in reading_list.unread() if i["url"] == "https://example.com/post"]
        assert len(saved) == 1 and saved[0]["reason"] == "worth a look", saved
        assert len(reading_list.unread()) == before + 1
        await command(pilot, app, "/read https://example.com/post")  # already saved: no copy
        assert len(reading_list.unread()) == before + 1
        await command(pilot, app, "/read not a link")  # no link: nothing saved
        assert len(reading_list.unread()) == before + 1
        await pilot.press("l"); await pilot.pause()
        assert app.query_one("#prompt").value == "/read ", app.query_one("#prompt").value
        await pilot.press("escape"); await pilot.pause()
        reading_list.undo()  # undo the saved link
        assert len(reading_list.unread()) == before
        # mark several, delete, undo
        go("call dentist"); await pilot.press("v")
        go("refund from vendor"); await pilot.press("v")
        assert "delete 2" in str(app.query_one("#keys").render())
        await pilot.press("d")
        assert "call dentist" not in texts()
        await pilot.press("u")
        assert "call dentist" in texts() and "refund from vendor" in texts()
        go("milk"); await pilot.press("x")
        assert todo_list.import_texts(["milk", "taxes", "new thing"]) == 1
        await pilot.press("question_mark"); await until(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("escape"); await pilot.pause(); assert len(app.screen_stack) == 1

        # the sidebar: drag its width, hide it with m
        side = app.query_one("#sidebar")
        await pilot.mouse_down("#div-side")
        await pilot.hover("#div-side", offset=(6, 0)); await pilot.pause()
        await pilot.mouse_up("#div-side"); await pilot.pause()
        assert side.outer_size.width == 30, side.outer_size
        await pilot.press("m"); await pilot.pause()
        assert not side.display and json.loads(today_tui.LAYOUT_FILE.read_text())["sidebar_hidden"]
        await pilot.press("m"); await pilot.pause(); assert side.display
        # resizing the Dashboard: drag the column gap, keys, reset
        await pilot.press("7"); await pilot.pause()
        assert app.view == "dashboard" and all(app.query_one(f"#{n}").display for n in today_tui.PANELS)
        assert app.query_one("#list").kinds  # marks and tables carry over: same widgets
        left = app.query_one("#left")
        before = left.size.width
        div = app.query_one("#div-cols")
        await pilot.mouse_down("#div-cols")
        await pilot.hover("#div-cols", offset=(-12, 0)); await pilot.pause()
        await pilot.mouse_up("#div-cols"); await pilot.pause()
        assert left.size.width < before - 6, (before, left.size.width)
        saved = json.loads(today_tui.LAYOUT_FILE.read_text())
        assert saved["left"] == left.size.width, saved
        await pilot.press("right_square_bracket"); await pilot.pause()
        assert left.size.width == saved["left"] + 4
        todos_h = app.query_one("#todos").size.height
        await pilot.press("right_curly_bracket"); await pilot.pause()
        assert app.query_one("#todos").size.height == todos_h + 2
        # a double-click on a Dashboard title opens that view
        await pilot.click("#email", offset=(3, 0), times=2); await pilot.pause()
        assert app.view == "email" and not app.query_one("#todos").display, app.view
        await pilot.press("equals_sign"); await pilot.pause()
        assert json.loads(today_tui.LAYOUT_FILE.read_text())["left"] is None
    print("wide flows ok")

    # sizes come back next time
    today_tui.LAYOUT_FILE.write_text(json.dumps({"left": 50, "today": None, "todos": 12}))
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("7"); await pilot.pause()
        assert app.query_one("#left").size.width == 50 and app.query_one("#todos").outer_size.height == 12
    print("layout restore ok")

    # changes made elsewhere (the Telegram bot, a schedule) show up without touching the screen
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause()
        added = todo_list.add("from the phone")[0]
        await until(pilot, lambda: any(i and i["text"] == "from the phone" for i in app.todo_rows))
        todo_list.tick(added["id"])
        await until(pilot, lambda: any(i and i["text"] == "from the phone" and i["done"] for i in app.todo_rows))
        todo_list.remove([added["id"]])
        await until(pilot, lambda: not any(i and i["text"] == "from the phone" for i in app.todo_rows))
    print("sync ok")

    # a failed refresh says what to do in plain words
    problem = today_tui.refresh_problem
    assert "claude, then /login" in problem('... run `claude login` to sign in again, or use `claude setup-token` ...')
    assert "/mcp" in problem("Calendar not read (Family). Run claude, then /mcp, to check it.")
    assert "cleanup.py login" in problem("Gmail sign-in needed. Run: cleanup.py login")
    assert problem("") == "Refresh failed. Press r to try again."
    assert today_tui.find_command("/ref") == "/refresh" and today_tui.find_command("/s") == "/sync"
    print("refresh messages ok")

    # pasted texts: only the lines that look like tasks are offered, and nothing saves until Add
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("p"); await pilot.pause()
        sheet = app.screen
        assert isinstance(sheet, today_tui.PasteSheet)
        sheet.query_one("#words").text = "Anna: can you pick up the dry cleaning?\nok love you\nDon't forget to call the school"
        await pilot.click("#find"); await pilot.pause()
        found = sheet.query_one("#found")
        assert [o.value for o in found.options] == ["Pick up the dry cleaning", "Call the school"], found.options
        assert not any(i["text"] == "Pick up the dry cleaning" for i in todo_list.load()["items"])
        found.deselect("Call the school")
        await pilot.click("#add"); await pilot.pause()
        texts_now = [i["text"] for i in todo_list.load()["items"]]
        assert "Pick up the dry cleaning" in texts_now and "Call the school" not in texts_now
        await pilot.press("p"); await pilot.pause()
        app.screen.query_one("#words").text = "lol see you at 6"
        await pilot.click("#find"); await pilot.pause()
        assert isinstance(app.screen, today_tui.PasteSheet) and "No to-dos" in str(app.screen.query_one("#hint").render())
        await pilot.press("escape"); await pilot.pause()
    print("paste ok")

    # phone width: one panel at a time with a tab strip
    app = today_tui.Today()
    async with app.run_test(size=(40, 30)) as pilot:
        await pilot.pause()
        assert app.narrow and app.query_one("#tabs").display
        assert app.query_one("#home").display and not app.query_one("#sidebar").display
        assert app.query_one("#home").has_class("narrow")
        await pilot.press("4"); await pilot.pause()
        assert app.query_one("#email").display and not app.query_one("#todos").display
        await pilot.click("#tabs", offset=(8, 0)); await pilot.pause()  # tap the to-dos tab (" ⌂  ◷  ✓  ✉ Mail")
        assert app.view == "todos" and app.query_one("#todos").display, app.view
        await pilot.press("7"); await pilot.pause()  # the Dashboard is one panel at a time here
        assert not app.query_one("#div-cols").display and sum(
            app.query_one(f"#{n}").display for n in today_tui.PANELS) == 1
        await pilot.press("3"); await pilot.pause()
        lst = app.query_one("#list"); lst.move_cursor(row=0)
        await pilot.click("#list", offset=(12, 5)); await pilot.pause()  # one tap on a to-do opens its sheet
        assert len(app.screen_stack) == 2, app.screen_stack  # exactly one sheet
        await pilot.press("escape"); await pilot.pause()
        # one tap on an email marks it; one tap on a group opens it
        await pilot.press("4"); await pilot.pause()
        mtable = app.query_one("#mail")
        row = next(i for i, r in enumerate(app.shown_mail) if r["kind"] == "email")
        await pilot.click("#mail", offset=(10, row + 1)); await pilot.pause()
        assert app.marked == {app.shown_mail[row]["thread"]}, app.marked
        row = next(i for i, r in enumerate(app.shown_mail) if r["kind"] == "group")
        await pilot.click("#mail", offset=(10, row + 1)); await pilot.pause()
        assert app.open_groups == {"deals_x@shop.com"}, app.open_groups
    print("phone ok")

    # the next event comes from today's schedule
    page = "## Schedule\n- 09:00 Standup\n- **4:00–4:30 PM:** Home Sleep Test, Edina\n- All day: Prep\n\n## Tomorrow\n- 8:00 AM x\n"
    assert today_tui.events_today(page) == [(540, "Standup"), (960, "Home Sleep Test")], today_tui.events_today(page)
    sched = lambda *lines: "## Schedule\n" + "".join(f"- {line}\n" for line in lines)
    # the free-blocks list under the schedule is not events
    free = page.replace("\n\n## Tomorrow", "\n\n**Free blocks (30 minutes or more):**\n- 12:00 AM–9:00 AM, before standup\n- 8:00 PM–11:59 PM\n\n## Tomorrow")
    assert today_tui.events_today(free) == [(540, "Standup"), (960, "Home Sleep Test")], today_tui.events_today(free)
    for words, start in (("4:00–4:30 PM", 960), ("11:30–1:00 PM", 690), ("10pm-12am", 1320)):
        assert today_tui.events_today(sched(f"{words} X"))[0][0] == start, words
    running = today_tui.running
    assert running(page, 970) == (990, "Home Sleep Test"), running(page, 970)
    assert running(sched("11:30–1:00 PM Lunch"), 720) == (780, "Lunch")
    two = sched("1:00-4:00 PM Long", "2:00-3:00 PM Short")
    assert running(two, 870) == (900, "Short")
    assert running(sched("10pm-12am Late"), 1380) == (1440, "Late")
    assert running(sched("11pm-1am Flight"), 1410) == (1500, "Flight")
    assert running(sched("1:00-3:00 PM Free time"), 840) is None
    assert running(sched("9:00 AM Call") + "### Free blocks\n- 1:00-3:00 PM Deep work\n", 840) is None
    assert running(sched("9:00 AM Call"), 540) is None  # no end time
    assert running(page, 990) is None and running(page, 600) is None and running("", 600) is None

    # feeds: parsing, cache freshness and the offline fallback
    assert feeds.kind(0) == "clear" and feeds.kind(73) == "snow" and feeds.kind(61) == "rain"
    assert SAMPLE_W["days"][2] == {"date": "2026-12-01", "kind": "snow", "high": 22, "low": 9, "rain": 60}
    calls_ = []
    cached = feeds.refresh(fetchers={"hn": lambda: calls_.append(1) or SAMPLE_HN})
    assert not calls_, "fresh copy should not be refetched"
    def broken(): raise OSError("no network")
    cached = feeds.refresh(force=True, fetchers={"hn": broken})
    assert cached["hn"]["data"] == SAMPLE_HN and cached["hn"]["error"] == "no network"
    # the Wolves, NBA news and RSS sites
    assert [g["opponent"] for g in SAMPLE_WOLVES["last"]] == ["DEN", "GS", "OKC"]
    assert [g["opponent"] for g in SAMPLE_WOLVES["next"]] == ["IND", "SA", "PHX"]
    assert feeds.game_line(SAMPLE_WOLVES["last"][0]) == "W 113-101 @ DEN"
    assert feeds.game_line(SAMPLE_WOLVES["next"][1]) == "vs SA"
    assert SAMPLE_WOLVES["next"][0]["tv"] == "NBA TV" and SAMPLE_WOLVES["record"] == "22-12"
    on_now = feeds.parse_schedule({"team": {"id": "16"}, "events": [
        sample_game("2026-12-31T21:00Z", "MIN", "DEN", True, 54, 50, state="in")]})
    assert feeds.game_line(on_now["next"][0]) == "LIVE 54-50 vs DEN · Q3 4:12"
    assert feeds.live({"wolves": {"data": on_now}}) and not feeds.live({"wolves": {"data": SAMPLE_WOLVES}})
    assert [a["title"] for a in SAMPLE_NBA] == ["Wolves win big", "A preview"], SAMPLE_NBA
    assert SAMPLE_ZH == [{"title": "Markets slide", "url": "https://www.zerohedge.com/markets/slide",
                          "discussion": None, "points": None, "comments": None, "by": "Tyler Durden",
                          "time": 1798723439.0}], SAMPLE_ZH
    atom = feeds.parse_feed(b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title>
        <link href="https://a.example/1"/><updated>2026-12-31T10:00:00Z</updated><author><name>Ann</name></author></entry></feed>""")
    assert atom[0]["url"] == "https://a.example/1" and atom[0]["by"] == "Ann" and atom[0]["time"] > 0
    calls_ = []
    feeds.refresh(force=True, only=("nba",), fetchers={"hn": lambda: calls_.append("hn"), "nba": lambda: calls_.append("nba") or []})
    assert calls_ == ["nba"], calls_
    import art
    for width in (30, 64, 120):
        for hour in (3, 7, 12, 17):
            lines = art.scene(width, hour, 0, "snow", 1).plain.split("\n")
            assert len(lines) == 12 and all(len(l) == width for l in lines)
    assert art.period(7) == "dawn" and art.period(12) == "day" and art.period(22) == "night"
    page = "## Top 3\n1. **Delete the emails.** Because.\n2. Call mom\n\n## Other\n"
    assert today_tui.top_three(page) == ["Delete the emails", "Call mom"], today_tui.top_three(page)
    print("feeds and art ok")

    # moving over from stage 2's files
    reset(); today_tui.page_path().unlink()
    (data / "added.txt").write_text(f"{day}\tcall mom fri\n{day}\told one\n")
    (data / "hidden.txt").write_text(f"{day}\told one\n")
    assert [i["text"] for i in todo_list.load()["items"]] == ["call mom"]
    assert todo_list.import_texts(["old one"]) == 0
    print("migration ok")

    # quitting mid-delete does not stop it
    reset(); stub(delay=3)
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("4"); await pilot.pause()
        mark(app, "c1"); await pilot.press("d"); await confirm(app, pilot)
        await until(pilot, lambda: cleanup.busy())
    time.sleep(4)
    assert not cleanup.busy() and cleanup.trashed_since(day) == {"c1"}
    # the same email in two sections (to handle, and unread) must not crash the table
    reset()
    mail.HANDLE.write_text(json.dumps({"date": day, "me": "me@gmail.com", "rows": [
        {"thread": "b1", "who": "t@school.org", "subject": "Trip", "when": day, "reason": "starred"}]}))
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("4"); await pilot.pause()
        assert [r.get("thread") for r in app.shown_mail if r["kind"] == "email"] == ["b1"]
        assert not any("UNREAD, KEEP" in r["text"] for r in app.mail_rows if r["kind"] == "head")
        await pilot.press("space"); assert app.marked == {"b1"}
        assert "1 email to handle" in str(app.query_one("#email").border_subtitle)
        assert "1 email to handle" in str(app.query_one("#topbar").render())
        assert "1 email to handle" in str(app.query_one("#card-inbox").render())
    # the status bar says when the briefing was built; a running event shows when none is later
    reset()
    today_tui.page_path().write_text("# Day\n\n*Built 06:31*\n\n## Schedule\n- 1:00–3:00 PM Workshop\n")
    real_datetime = today_tui.datetime
    class Afternoon(real_datetime):
        @classmethod
        def now(cls, tz=None): return real_datetime.today().replace(hour=14, minute=0)
    today_tui.datetime = Afternoon
    # a top bar too narrow for the full words says just the count of emails
    class LongDate(real_datetime):
        @classmethod
        def now(cls, tz=None): return real_datetime(2026, 9, 23, 14, 0)  # Wednesday ... September
    today_tui.datetime = LongDate
    async with today_tui.Today().run_test(size=(90, 30)) as pilot:
        await pilot.pause()
        bar = str(pilot.app.query_one("#topbar").render())
        assert "2 emails" in bar and "to handle" not in bar and "3 junk" in bar, bar
    today_tui.datetime = Afternoon
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause()
        assert str(app.query_one("#sync").render()) == "⟳ Refresh · updated 06:31"
        clicked = []
        app.action_refresh = lambda: clicked.append(True)  # the label is a button
        await pilot.click("#sync", offset=(2, 0)); await pilot.pause()
        assert clicked, "clicking Refresh did not refresh"
        del app.action_refresh
        for spot in ("#topbar", "#greeting"):
            words = str(app.query_one(spot).render())
            assert "now: Workshop until 3:00p" in words, words
        today_tui.page_path().unlink()
        app.show_page(); await pilot.pause()
        assert str(app.query_one("#sync").render()) == "⟳ Refresh · no briefing yet"
        assert "now:" not in str(app.query_one("#topbar").render())
    # a busy top bar: "N emails" before the next event goes; a long running event keeps its end time
    class Early(real_datetime):
        @classmethod
        def now(cls, tz=None): return real_datetime(2026, 11, 30, 7, 0)
    today_tui.datetime = Early
    def busy_bar(app, events, page=""):
        app.todo_counts = {**app.todo_counts, "overdue": 1, "today": 1, "open": 4}
        app.important, app.groups = set(range(14)), {"s": {"ids": list(range(120))}}
        app.events, app.page_words = events, page
        app.show_top()
        return str(app.query_one("#topbar").render())
    long_event = "## Schedule\n- 6:00 AM-3:00 PM Quarterly planning workshop with the platform team\n"
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause()
        bar = busy_bar(app, [(540, "Standup")])
        assert "next 9:00a Standup" in bar and "14 emails" in bar and "to handle" not in bar, bar
        assert "120 junk" in bar, bar
        bar = busy_bar(app, [(360, "Quarterly")], long_event)
        assert "now: Quar" in bar and "… until 3:00p" in bar and "120 junk" in bar, bar
    app = today_tui.Today()
    async with app.run_test(size=(40, 30)) as pilot:
        await pilot.pause()
        bar = busy_bar(app, [(360, "Quarterly")], long_event)
        assert "now: Quar" in bar and bar.endswith("… til 3:00p") and len(bar) <= 38, bar
    today_tui.datetime = real_datetime
    # reading list: briefing links are saved once; space marks read, x removes, u undoes
    reset()
    today_tui.page_path().write_text("# Day\n\n## Reading list\n- [Story A](https://a.com/x) why\n"
                                     "- [Story B](https://b.com/y)\n")
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("5"); await pilot.pause()
        assert app.focused.id == "links" and len(app.links) == 2, app.focused
        await pilot.press("space"); await pilot.pause()
        assert len(app.links) == 1 and len(reading_list.unread()) == 1
        await pilot.press("u"); await pilot.pause()
        assert len(app.links) == 2
        await pilot.press("x"); await pilot.pause()
        assert len(app.links) == 1, (app.focused, len(app.links), reading_list.load())
    app = today_tui.Today()  # reopening does not bring the removed link back
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause()
        assert len(app.links) == 1
    reset()
    reading_list.add("https://www.untitled.org/z")
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause()
        boxes = app.query_one("#links")
        rows = [str(boxes.get_option_at_index(i).prompt) for i in range(boxes.option_count)]
        row = next(r for r in rows if "untitled.org" in r)
        assert row.count("untitled.org") == 1, row
    print("reading ok")

    # the Runs view lists what ran, failures first to the eye
    reset()
    import actions
    actions.log_run("workflow:morning", "schedule", False, "claude not signed in")
    actions.log_run("add_todo", "mcp", True, "renew passport")
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("8"); await pilot.pause()
        words = str(app.query_one("#runs-text").render())
        assert "FAILED" in words and "morning" in words and "renew passport" in words, words
        assert app.query_one("#runs").border_subtitle == " 1 failed lately "
        assert app.focused.id == "runs-scroll"
    long_words = "pick up the parcel from the front desk before it closes " * 4
    row = {"id": 7, "text": long_words, "due": None, "list": "", "star": False, "every": "", "done": False}
    actions.log_run("add_todo", "mcp", True, actions.short([{**row, "text": "buy milk"},
                                                            {**row, "text": "eggs"}]))
    actions.log_run("add_todo", "mcp", True, actions.short([row]))
    actions.log_run("trash_email", "app", False,
                    actions.short({"asked": 4, "trashed": 2, "error": "quota\nreached"}))
    words_for = today_tui.run_words
    assert words_for("add_todo", actions.short([row])).startswith("Added: pick up the parcel")
    assert words_for("complete_todo", json.dumps(row | {"text": "tax"})) == "Done: tax"
    assert words_for("star_todo", json.dumps(row | {"text": "tax"})) == "Unstarred: tax"
    assert words_for("star_todo", json.dumps(row | {"text": "tax", "star": True})) == "Starred: tax"
    assert words_for("snooze_todo", '{"id": 3, "until": "2026-12-07"}') == "Snoozed #3 to 2026-12-07"
    assert words_for("save_link", '{"id": 1, "url": "https://www.a.com/x", "title": ""}') == "Saved: a.com"
    assert words_for("mark_link_read", '{"id": 2, "read": null}') == "Marked link #2 unread"
    assert words_for("add_note", '{"saved": "x.md"}') == "Note saved"
    assert words_for("trash_email", '{"trashed": 3, "error": null}') == "Trashed 3"
    assert words_for("trash_email", '{"failed": "no answer"}') == "no answer"
    assert words_for("snooze_todo", '{"id": 3, "unti…') == "…"
    three = actions.short([{**row, "text": words} for words in ("milk", "eggs", "bread")])
    assert words_for("add_todo", three) == "Added: milk, eggs…", words_for("add_todo", three)
    for asked, start in (({"asked": 4}, "Trashed 2 of 4: quota"), ({}, "Trashed 2: quota")):
        cut = actions.short({**asked, "trashed": 2, "error": "quota " * 60})
        assert words_for("trash_email", cut).startswith(start), words_for("trash_email", cut)
    cut = actions.short(row | {"text": long_words})  # too long for the "star" field to survive
    assert words_for("star_todo", cut).startswith("Star changed: pick up"), words_for("star_todo", cut)
    assert words_for("notify", "[Errno 2] gone\nagain") == "[Errno 2] gone again"
    app = today_tui.Today()
    async with app.run_test(size=(40, 30)) as pilot:
        box = app.query_one("#runs-text")
        count = len(actions.recent_runs(40))
        async def one_line_each():
            await pilot.pause(); await pilot.pause()
            words = str(box.render())
            assert box.size.height == count, (box.size, count, words)
            assert "{" not in words and "Added: " in words and "Trashed" in words, words
        def drawn(): return [box.render_line(y).text.rstrip() for y in range(box.size.height)]
        await pilot.press("8"); await one_line_each()
        assert app.query_one("#runs").display and all(line.endswith("…") for line in drawn()[:3]), drawn()
        assert "Added" in drawn()[1], drawn()
        assert "mcp" not in str(box.render())  # a narrow screen has no door column
        await pilot.resize_terminal(150, 40); await one_line_each()
        assert "mcp" in str(box.render()), str(box.render())  # so the resize redrew the runs
        assert any(line.endswith("Added: buy milk, eggs") for line in drawn()), drawn()
        assert "Added: buy milk, eggs" in str(box.render())
        assert "Trashed 2 of 4: quota reached" in str(box.render())
        await pilot.resize_terminal(40, 30); await one_line_each()
        for _ in range(40):  # enough to bring a scrollbar
            actions.log_run("add_todo", "mcp", True, actions.short([row]))
        count = 40
        app.show_runs(); await pilot.pause()
        app.show_runs(); await pilot.pause()
        assert box.size.height == count, box.size
        assert drawn()[0].endswith("…"), drawn()[0]
        for line in drawn()[:3] + drawn()[-3:]: print("  |" + line + "|")
    # on a phone an older row, dated instead of timed, keeps a space before its words
    reset()
    actions.RUNS.write_text(json.dumps({"at": time.time() - 3 * 86400, "action": "complete_todo",
        "door": "mcp", "ok": True, "note": json.dumps(row | {"text": "taxes"})}) + "\n")
    app = today_tui.Today()
    async with app.run_test(size=(40, 30)) as pilot:
        await pilot.pause(); await pilot.press("8"); await pilot.pause(); await pilot.pause()
        line = app.query_one("#runs-text").render_line(0).text
        assert "complet… Done:" in line, line
    # a note cut by short() in the middle of an escape must not crash run_words or the Runs view
    special = "é’\"\n😀\\"
    cut_notes = []
    for k in range(260):
        for action, result in (("add_todo", [row | {"text": "x" * k + special * 3}]),
                               ("complete_todo", row | {"text": "x" * k + special * 3})):
            note = actions.short(result)
            words = words_for(action, note)
            assert isinstance(words, str) and "\n" not in words, (action, k, note)
            cut_notes.append(note)
    def after_lone_backslash(note):
        body = note[:-1]
        return note.endswith("…") and (len(body) - len(body.rstrip("\\"))) % 2 == 1
    lone = [note for note in cut_notes if after_lone_backslash(note)]
    assert lone, "no note was cut right after a lone backslash"
    reset()
    actions.log_run("add_todo", "mcp", True, lone[0])
    app = today_tui.Today()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(); await pilot.press("8"); await pilot.pause(); await pilot.pause()
        assert app.view == "runs" and "Added: " in str(app.query_one("#runs-text").render())
    print("runs ok")
    print("all ok")
    shutil.rmtree(home)

asyncio.run(main())
