"""Reading the time out of a reminder, and keeping reminders and event heads-ups."""
import os, shutil, sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="today-test-"))
os.environ["HOME"] = str(home)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True
import reminders

try:
    now = datetime(2026, 12, 3, 16, 0)  # a Thursday, 4 pm
    cases = {
        "me to call dentist at 3pm": ((2026, 12, 4, 15, 0), "call dentist"),  # 3 pm has passed: tomorrow
        "3pm call dentist": ((2026, 12, 4, 15, 0), "call dentist"),
        "5:30pm call mom": ((2026, 12, 3, 17, 30), "call mom"),
        "me in 20 minutes to take bread out": ((2026, 12, 3, 16, 20), "take bread out"),
        "x in 2 hours": ((2026, 12, 3, 18, 0), "x"),
        "tomorrow 9am pay rent": ((2026, 12, 4, 9, 0), "pay rent"),
        "pay rent tomorrow at 8:15": ((2026, 12, 4, 8, 15), "pay rent"),
        "call mom friday": ((2026, 12, 4, 9, 0), "call mom"),
        "thu 3pm x": ((2026, 12, 10, 15, 0), "x"),  # this Thursday's 3 pm is over: next week
        "x on monday": ((2026, 12, 7, 9, 0), "x"),
        "water plants tonight": ((2026, 12, 3, 20, 0), "water plants"),
        "at 18:45 stretch": ((2026, 12, 3, 18, 45), "stretch"),
        "12am check": ((2026, 12, 4, 0, 0), "check"),
        "in 1 day x": ((2026, 12, 4, 16, 0), "x"),
    }
    for words, (when, what) in cases.items():
        assert reminders.parse(words, now) == (datetime(*when), what), (words, reminders.parse(words, now))
    for words in ("call 3 people", "later", "at 13pm call", "at 0pm x", "5:75pm x", ""):
        try:
            reminders.parse(words, now); raise AssertionError(words)
        except ValueError:
            pass

    # add, list in time order, cancel, snooze, due, send once, old ones dropped
    live = datetime.now().replace(second=0, microsecond=0)  # the store prunes by the real clock, so use it here
    first = reminders.add("in 5 minutes first", live)
    second = reminders.add("in 1 minute second", live)
    assert [i["text"] for i in reminders.waiting()] == ["second", "first"]
    assert reminders.cancel(first["id"])["text"] == "first" and reminders.cancel(first["id"]) is None
    assert reminders.due(live) == [] and [i["text"] for i in reminders.due(live + timedelta(minutes=2))] == ["second"]
    copy = reminders.snooze(second["id"], 10, live)
    assert copy["text"] == "second" and copy["at"] == (live + timedelta(minutes=10)).timestamp()
    reminders.mark_sent(second["id"])
    assert [i["id"] for i in reminders.waiting()] == [copy["id"]] and reminders.get(second["id"])["sent"]
    assert reminders.snooze(999, 5) is None
    assert reminders.attempt(copy["id"]) == 1 and reminders.attempt(copy["id"]) == 2
    try:
        for n in range(reminders.MAX_OPEN + 1):
            reminders.add(f"in 1 hour r{n}", live)
        raise AssertionError("no limit")
    except ValueError:
        pass
    assert oct(reminders.STORE.stat().st_mode & 0o777) == "0o600"
    print("reminders ok")
finally:
    shutil.rmtree(home)
