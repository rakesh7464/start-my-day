import io, json, os, socket, sys, tempfile, urllib.error, urllib.parse, threading, urllib.request
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gmail_api as g
tmp = Path(tempfile.mkdtemp(prefix="today-test-"))
g.TOKEN_FILE = tmp / "gmail_token.json"
login_port = os.environ.pop("TODAY_LOGIN_PORT", None)
try: g.states(["a1"]); raise AssertionError
except RuntimeError as e: assert "sign-in needed" in str(e)

seen, tries = [], {}
real = urllib.request.urlopen
class R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): pass
def fake(req, timeout):
    url = req.full_url
    if url.startswith("http://127.0.0.1"): return real(req, timeout=timeout)
    seen.append((req.get_method(), url))
    if url == g.TOKEN_URL:
        return R(json.dumps({"access_token": "A", "refresh_token": "R"}).encode())
    if url.endswith("profile"): return R(b'{"emailAddress": "me@gmail.com"}')
    tid = url.split("threads/")[1].split("?")[0].split("/")[0]
    tries[tid] = tries.get(tid, 0) + 1
    code = {"dead": 404, "down": 500}.get(tid) or (429 if tid == "busy" and tries[tid] == 1 else None)
    if code: raise urllib.error.HTTPError(url, code, "x", {}, None)
    labels = [["UNREAD"], []] if tid == "read" else [["UNREAD"]]
    return R(json.dumps({"messages": [{"labelIds": l} for l in labels]}).encode())
urllib.request.urlopen = fake

client = tmp / "client.json"
client.write_text(json.dumps({"installed": {"client_id": "c", "client_secret": "s"}}))
def browser(url):
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert q["scope"] == g.SCOPE and q["code_challenge_method"] == "S256"
    def go():
        for query in ("code=forged&state=wrong", f"code=ok&state={q['state']}"):
            real(f"{q['redirect_uri']}/?{query}", timeout=5).read()
    threading.Thread(target=go).start()
g.webbrowser.open = browser
try: g.sign_in(client, "other@gmail.com", lambda a, b: a == b); raise AssertionError
except RuntimeError as e: assert "Nothing saved" in str(e) and not g.TOKEN_FILE.exists()
assert g.sign_in(client, "me@gmail.com", lambda a, b: a == b) == "me@gmail.com"
assert g.TOKEN_FILE.stat().st_mode & 0o777 == 0o600
assert g.states(["a1", "read", "dead"]) == {"a1": True, "read": False}
assert g.change("trash", ["a1", "dead", "busy"]) == ["a1", "busy"]
assert ("POST", g.API + "threads/a1/trash") in seen
try: g.change("untrash", ["down"]); raise AssertionError
except urllib.error.HTTPError: pass
g.TOKEN_FILE.write_text(json.dumps({"client_id": "c", "client_secret": "s", "refresh_token": "old"}))
assert g.sign_in(None, "me@gmail.com", lambda a, b: a == b) == "me@gmail.com"
assert json.loads(g.TOKEN_FILE.read_text())["refresh_token"] == "R"

# A fixed port (SSH tunnel): the printed URL is opened elsewhere, not by a browser here.
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
opened, printed = [], []
def show(text):
    printed.append(text.splitlines()[-1])
    browser(printed[-1])
g.webbrowser.open, g.print = opened.append, show
os.environ["TODAY_LOGIN_PORT"] = str(port)
try: assert g.sign_in(None, "me@gmail.com", lambda a, b: a == b) == "me@gmail.com"
finally:
    del g.print
    del os.environ["TODAY_LOGIN_PORT"]
    if login_port is not None: os.environ["TODAY_LOGIN_PORT"] = login_port
q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(printed[0]).query))
assert q["redirect_uri"] == f"http://127.0.0.1:{port}"
assert not opened
print("api client ok")
import shutil; shutil.rmtree(tmp)
