"""Direct Gmail API calls for checking, trashing and restoring conversations.

No model is involved, so email content cannot steer these actions. Only labels are read.
Sign in with: cleanup.py login <client file downloaded from Google Cloud>
Later sign-ins need no file: cleanup.py login
"""

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

TOKEN_FILE = Path.home() / ".config/today/gmail_token.json"
SCOPE = "https://www.googleapis.com/auth/gmail.modify"  # the narrowest that can trash
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me/"
SIGN_IN_AGAIN = "Gmail sign-in needed. Run: cleanup.py login"
WORKERS = 8


def request(url, form=None, token=None, method="GET"):
    """Return the JSON answer. HTTP errors are raised as urllib.error.HTTPError."""
    data = urllib.parse.urlencode(form).encode() if form else (b"" if method == "POST" else None)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    call = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(call, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def access_token():
    if not TOKEN_FILE.exists():
        raise RuntimeError(SIGN_IN_AGAIN)
    saved = json.loads(TOKEN_FILE.read_text())
    try:
        answer = request(TOKEN_URL, {**saved, "grant_type": "refresh_token"}, method="POST")
    except urllib.error.HTTPError as error:
        if error.code in (400, 401):  # revoked or expired
            raise RuntimeError(SIGN_IN_AGAIN)
        raise
    return answer["access_token"]


def thread_call(token, thread_id, action):
    """One call for one thread. Returns its JSON, or None if Gmail refused it.

    Anything that leaves the outcome unknown (network or server trouble) is raised.
    """
    url = API + "threads/" + thread_id
    url += "?format=minimal" if action == "get" else "/" + action
    for attempt in range(4):
        try:
            return request(url, token=token, method="GET" if action == "get" else "POST")
        except urllib.error.HTTPError as error:
            if error.code == 429 and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            if error.code in (400, 403, 404):
                return None
            raise


def each(action, ids):
    token = access_token()
    with ThreadPoolExecutor(WORKERS) as pool:
        return dict(zip(ids, pool.map(lambda i: thread_call(token, i, action), ids)))


def states(ids):
    """{ID: True if every message is unread}. Anything unchecked is left out."""
    return {i: all("UNREAD" in m.get("labelIds", []) for m in thread["messages"])
            for i, thread in each("get", ids).items() if thread and thread.get("messages")}


def change(action, ids):
    """action is "trash" or "untrash". Returns the IDs Gmail confirmed."""
    return [i for i, answer in each(action, ids).items() if answer is not None]


def sign_in(client_file, expected_address, same_address):
    """Open Google's consent page and save the token, only for the expected account.

    Without a client file, the client saved by the last sign-in is used.
    Set TODAY_LOGIN_PORT to sign in through an SSH tunnel: no browser is started here.
    """
    if client_file:
        client = json.loads(Path(client_file).expanduser().read_text())["installed"]
    elif TOKEN_FILE.exists():
        client = json.loads(TOKEN_FILE.read_text())
    else:
        raise RuntimeError("The first sign-in needs the client file: cleanup.py login FILE")
    keys = {"client_id": client["client_id"], "client_secret": client["client_secret"]}
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    answer = {}

    class Reply(BaseHTTPRequestHandler):
        def do_GET(self):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if query.get("state") == state:
                answer.update(query)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and return to the terminal.")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", int(os.environ.get("TODAY_LOGIN_PORT", "0"))), Reply)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": keys["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPE, "state": state, "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge.rstrip(b"=").decode(), "code_challenge_method": "S256",
        "login_hint": expected_address})
    print(f"Opening Google sign-in. If no page appears, open:\n{url}")
    if "TODAY_LOGIN_PORT" not in os.environ:
        webbrowser.open(url)
    server.timeout = 5
    deadline = time.time() + 300
    while not answer and time.time() < deadline:
        server.handle_request()
    server.server_close()
    if "code" not in answer:
        raise RuntimeError(f"Sign-in did not finish: {answer.get('error', 'timed out')}")

    tokens = request(TOKEN_URL, {**keys, "code": answer["code"], "code_verifier": verifier,
                                 "redirect_uri": redirect, "grant_type": "authorization_code"},
                     method="POST")
    address = request(API + "profile", token=tokens["access_token"])["emailAddress"]
    if not same_address(address, expected_address):
        raise RuntimeError(f"You signed in as {address}, not {expected_address}. Nothing saved.")
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        json.dump({**keys, "refresh_token": tokens["refresh_token"]}, file)
    TOKEN_FILE.chmod(0o600)
    return address
