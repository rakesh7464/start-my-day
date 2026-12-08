"""The action layer and the reading list, offline in a throwaway home folder."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="today-test-"))
os.environ["HOME"] = str(home)
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
import actions, briefing, feeds, reading_list, todo_list

try:
    # every door except the app is kept away from destructive actions, and chat only reads
    for door in ("cli", "mcp", "schedule", "capture", "chat"):
        try:
            actions.run("trash_email", door, ids=["abc"]); raise AssertionError(door)
        except actions.Refused as problem:
            assert "destructive" in str(problem)
    names = lambda door: {a["name"] for a in actions.allowed(door)}
    assert "trash_email" in names("app") and "trash_email" not in names("mcp")
    assert "add_todo" in names("mcp") and "add_todo" not in names("chat")
    assert "list_todos" in names("chat")
    try:
        actions.run("add_todo", "chat", words="x"); raise AssertionError
    except actions.Refused: pass

    # inputs are checked
    for bad in ({}, {"words": ""}, {"words": "x", "extra": 1}):
        try:
            actions.run("add_todo", "cli", **bad); raise AssertionError(bad)
        except actions.Refused: pass
    try:
        actions.run("complete_todo", "cli", todo_id="seven"); raise AssertionError
    except actions.Refused as problem: assert "int" in str(problem)
    try:
        actions.run("complete_todo", "cli", todo_id=99); raise AssertionError
    except actions.Refused as problem: assert "no to-do" in str(problem)

    # to-dos through actions, the same list the app shows
    added = actions.run("add_todo", "mcp", words="call dentist fri #home; buy milk *")
    assert [a["text"] for a in added] == ["call dentist", "buy milk"] and added[0]["list"] == "home"
    first = added[0]["id"]
    assert actions.run("complete_todo", "cli", todo_id=str(first))["done"]  # CLI strings become ints
    assert todo_list.undo().startswith("tick")
    assert actions.run("star_todo", "cli", todo_id=first)["star"] is True
    assert actions.run("snooze_todo", "cli", todo_id=first, days=2)["until"]
    titles = [s["title"] for s in actions.run("list_todos", "chat")["sections"]]
    assert titles == ["Top 3"], titles  # the snoozed one is hidden

    # reading list: save, keep the reason, no duplicates, read, undo, import once
    item = actions.run("save_link", "capture", url="https://example.com/a", reason="for the trip")
    again = actions.run("save_link", "capture", url="https://example.com/a")
    assert again["id"] == item["id"] and len(reading_list.unread()) == 1
    try:
        actions.run("save_link", "cli", url="ftp://x"); raise AssertionError
    except ValueError: pass
    assert reading_list.split_words("look at https://x.com/a, later") == ("https://x.com/a", "look at , later")
    assert reading_list.split_words("no link here") == (None, "no link here")
    actions.run("mark_link_read", "mcp", link_id=item["id"])
    assert actions.run("list_reading", "chat") == []
    assert reading_list.undo().startswith("read")
    assert [r["reason"] for r in actions.run("list_reading", "chat")] == ["for the trip"]
    assert reading_list.import_links([("Story", "https://b.org/x"), ("Again", "https://example.com/a")]) == 1
    assert reading_list.import_links([("Story", "https://b.org/x")]) == 0  # once only
    reading_list.mark_read(reading_list.unread()[0]["id"])
    assert reading_list.import_links([("Story", "https://b.org/x")]) == 0  # read stays read
    reading_list.remove([i["id"] for i in reading_list.load()["items"]])
    assert reading_list.unread() == [] and reading_list.undo().startswith("remove")

    # today_summary reads the briefing page
    briefing.page_path().parent.mkdir(parents=True, exist_ok=True)
    briefing.page_path().write_text("# Day\n\n## Top 3\n1. **Call mom** today\n\n"
                                    "## Schedule\n- 11:59pm Late thing\n\n*Built 07:10*\n")
    summary = actions.run("today_summary", "chat")
    assert summary["top3"] == ["Call mom"] and summary["briefing_built"] == "07:10", summary
    assert summary["events_left"] == [{"at": "23:59", "what": "Late thing"}], summary
    assert summary["reading_unread"] == 1  # b.org was marked read

    # feeds come from the cache when fresh, with no network
    feeds.save({"weather": {"at": 9e12, "data": {"days": [], "now": None}, "error": None},
                "hn": {"at": 9e12, "data": [{"title": "T"}], "error": None}})
    assert actions.run("hacker_news", "mcp")["stories"] == [{"title": "T"}]

    # the delete dialog's checks
    picked = [{"thread": "r1", "who": "Ann", "subject": "Hi", "address": "ann@x.com"},
              {"thread": "u1", "who": "Bo", "subject": "Sale", "address": "bo@shop.com"}]
    plan = {"picked_ids": ["r1", "u1"], "group_ids": ["g1", "g2"], "blocked": ["mom@x.com"],
            "protected": []}
    total, unread, words = actions.delete_preview(picked, plan, {"r1": False, "u1": True, "g1": True},
                                                  important={"u1"})
    assert total == 3 and unread == ["g1"]
    assert "! READ: Ann: Hi" in words and "! IMPORTANT: Bo: Sale" in words
    assert "skipped (read or not checked): 1" in words and "mom@x.com" in words

    # the run log keeps changes and refusals, not reads, and is private
    runs = actions.recent_runs(200)
    assert runs[0]["action"] == "save_link" or runs[0]["action"] == "mark_link_read"
    assert any(r["action"] == "trash_email" and not r["ok"] for r in runs)
    assert not any(r["action"] == "list_todos" for r in runs)
    assert oct(actions.RUNS.stat().st_mode & 0o777) == "0o600"

    # command line
    assert actions.main(["add_todo", "words=from the shell"]) == 0
    assert actions.main(["trash_email", "ids=x"]) == 2
    assert actions.main(["add_todo", "oops"]) == 2
    # many processes writing at once never lose each other's change
    shared = home / "shared"
    shared.mkdir()
    writer = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.dont_write_bytecode = True
import reading_list, todo_list
n = sys.argv[2]
while not (Path.home() / "go").exists():
    time.sleep(0.01)
for i in range(50):
    todo_list.add(f"writer{n} todo{i}")
    reading_list.add(f"https://example.com/{n}/{i}")
todo_list.import_texts([f"writer{n} texted"])
"""
    writers = [subprocess.Popen([sys.executable, "-I", "-c", writer, str(REPO), str(n)],
                                env={**os.environ, "HOME": str(shared)}) for n in range(8)]
    (shared / "go").touch()
    assert [w.wait(timeout=120) for w in writers] == [0] * 8
    for name, expected in (("todos.json", 8 * 51), ("reading.json", 8 * 50)):
        items = json.loads((shared / ".local/share/today" / name).read_text())["items"]
        assert len(items) == expected, (name, len(items))
        assert len({i["id"] for i in items}) == expected, name
    print("actions ok")
finally:
    shutil.rmtree(home)
