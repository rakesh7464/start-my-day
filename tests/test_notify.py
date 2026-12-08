"""Messages and once-a-day alerts to the phone, with Telegram faked out."""
import http.client, json, os, shutil, sys, tempfile
from pathlib import Path

home = Path(tempfile.mkdtemp(prefix="today-test-"))
os.environ["HOME"] = str(home)
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
import actions, notify, telegram_bot as bot

ME = 111
sent, broken = [], []


def fake_call(method, params, timeout=20):
    bot.token()  # as the real call does, so a missing token raises SystemExit
    if broken:
        raise broken[0]
    assert method == "sendMessage"
    sent.append((params["chat_id"], params["text"]))
    return {}


def last_note():
    return actions.recent_runs(1)[0]["note"]


try:
    bot.call = fake_call
    bot.TOKEN_FILE.parent.mkdir(parents=True)
    bot.TOKEN_FILE.write_text("123:fake\n")
    bot.TOKEN_FILE.chmod(0o600)

    # unpaired: nothing is sent and no alert is recorded
    assert notify.send("hello") is False
    assert notify.alert("a", "A broke.") is False
    assert sent == [] and not notify.ALERTS.exists()

    bot.save({"owner": ME, "offset": 0})
    assert notify.send("hello") is True and sent == [(ME, "hello")]

    # no token file: False, no exception
    bot.TOKEN_FILE.rename(home / "token.away")
    assert notify.send("hello") is False and notify.alert("a", "A broke.") is False
    assert last_note().startswith("No bot token yet")
    (home / "token.away").rename(bot.TOKEN_FILE)
    assert len(sent) == 1 and not notify.ALERTS.exists()

    # errors: RuntimeError text is logged, anything else only by type, so the token stays out
    broken[:] = [RuntimeError("cannot reach Telegram: down")]
    assert notify.send("hello") is False and last_note() == "cannot reach Telegram: down"
    broken[:] = [http.client.InvalidURL("URL can't contain control characters. '/bot123:fake/x'")]
    assert notify.send("hello") is False and last_note() == "InvalidURL"
    assert notify.alert("a", "A broke.") is False
    assert "123:fake" not in actions.RUNS.read_text()

    # a log that cannot be written does not raise either
    real_log = actions.log_run
    def no_log(*args):
        raise OSError("disk full")
    actions.log_run = no_log
    assert notify.send("hello") is False and notify.alert("a", "A broke.") is False
    actions.log_run = real_log
    broken.clear()

    # a corrupt telegram.json
    bot.STATE.write_text("{not json")
    assert notify.send("hello") is False and notify.alert("a", "A broke.") is False
    bot.save({"owner": ME, "offset": 0})

    # a failed send was not recorded, so it is retried; then once a day per key
    sent.clear()
    assert not notify.ALERTS.exists()
    assert notify.alert("a", "A broke.") is True
    assert notify.alert("a", "A broke.") is False
    assert sent == [(ME, "Start My Day: A broke.")]
    assert notify.alert("b", "B broke.") is True and len(sent) == 2
    assert notify.ALERTS.stat().st_mode & 0o777 == 0o600
    assert set(json.loads(notify.ALERTS.read_text())) == {"a", "b"}

    # yesterday's record does not hold today's alert back
    notify.ALERTS.write_text(json.dumps({"a": "2000-01-01"}))
    assert notify.alert("a", "A broke.") is True and len(sent) == 3

    # a corrupt alerts.json counts as empty and is replaced
    for junk in ("{not json", "[1]"):
        notify.ALERTS.write_text(junk)
        assert notify.alert("a", "A broke.") is True
        assert list(json.loads(notify.ALERTS.read_text())) == ["a"]
    assert len(sent) == 5

    # sent but not recordable: still True, no exception
    notify.ALERTS.unlink()
    notify.ALERTS.mkdir()
    assert notify.alert("a", "A broke.") is True and len(sent) == 6

    print("notify ok")
finally:
    shutil.rmtree(home)
