import json, time
from pathlib import Path
home = Path.home()
def cfg(): return json.loads((home / "stub.json").read_text()) if (home / "stub.json").exists() else {}
def log(kind, ids):
    with (home / "calls.log").open("a") as f: f.write(json.dumps([kind, ids]) + "\n")
def states(ids):
    log("get", ids)
    return {i: i not in cfg().get("read", []) for i in ids}
def change(action, ids):
    log(action, ids)
    time.sleep(cfg().get("delay", 0))
    if action in cfg().get("crash", []): raise OSError("network down")
    return [i for i in ids if i not in cfg().get("fail", [])]
