#!/usr/bin/env python3
"""A tiny web endpoint so an iPhone Shortcut can hand a text to the bot in one tap.

  POST /texts      body: the text (plain, or JSON {"text": "..."})
  header           X-Capture-Key: <your key>

It does one thing: checks the key and puts the text in the spool (inbox.py). The Telegram bot
then sends you the checklist of to-dos it found, and nothing is added until you tap Add. The text
is data: it is never run as a command, and never written to the log.

Two locks: exe.dev keeps the address private (a token is needed to reach it at all), and this
server wants its own key too. Both must be right.

  python3 shortcut_server.py key     make (or show) the key to paste into the Shortcut
  python3 shortcut_server.py run     listen (the today-capture service does this)
"""

import hmac
import json
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

import actions  # noqa: E402
import inbox  # noqa: E402

KEY_FILE = Path.home() / ".config/today/shortcut_key"
PORT = 8765
TIMEOUT = 10  # seconds a client may take, so a stalled connection cannot hold us
FAIL_LIMIT = 10  # wrong keys per minute before everyone is told to wait
failures = []


def get_key():
    try:
        return KEY_FILE.read_text().strip()
    except OSError:
        return ""


def make_key():
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not get_key():
        KEY_FILE.touch(mode=0o600)
        KEY_FILE.chmod(0o600)
        KEY_FILE.write_text(secrets.token_urlsafe(32) + "\n")
    return get_key()


def locked_out():
    now = time.time()
    failures[:] = [t for t in failures if now - t < 60]
    return len(failures) >= FAIL_LIMIT


def pull_text(body, content_type):
    if "json" in content_type:
        data = json.loads(body.decode("utf-8"))
        return data.get("text") if isinstance(data, dict) else None
    return body.decode("utf-8")


class Handler(BaseHTTPRequestHandler):
    timeout = TIMEOUT
    server_version = "today"
    sys_version = ""

    def answer(self, code, **fields):
        body = json.dumps(fields).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/texts":
            return self.answer(404, ok=False)
        key = get_key()
        sent = self.headers.get("X-Capture-Key", "")
        if locked_out():
            return self.answer(429, ok=False, error="slow down")
        if not key or not hmac.compare_digest(sent.encode(), key.encode()):
            failures.append(time.time())
            actions.log_run("shortcut:text", "capture", False, "wrong or missing key")
            return self.answer(401, ok=False)
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.answer(411, ok=False, error="send a Content-Length")
        if size > inbox.MAX_BYTES:
            return self.answer(413, ok=False, error="too long")
        try:
            text = pull_text(self.rfile.read(size), self.headers.get("Content-Type", ""))
            inbox.queue(text)
        except (ValueError, UnicodeDecodeError, AttributeError) as problem:
            return self.answer(400 if str(problem) != "full" else 429, ok=False,
                               error="full" if str(problem) == "full" else "no text")
        actions.log_run("shortcut:text", "capture", True, "queued")
        self.answer(200, ok=True)

    def do_GET(self):
        self.answer(404, ok=False)

    def log_message(self, *args):
        pass  # nothing about the request is printed or kept


def serve(port=PORT, host="0.0.0.0"):
    return ThreadingHTTPServer((host, port), Handler)


def main(argv):
    if argv[:1] == ["key"]:
        print("Paste this key into the Shortcut as the X-Capture-Key header:\n\n  " + make_key())
    elif argv[:1] == ["run"]:
        make_key()
        print(f"Listening on port {PORT}. Ctrl+C stops.", flush=True)
        serve().serve_forever()
    else:
        print(__doc__.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
