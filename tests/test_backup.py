"""deploy/backup.sh against fake rsync, osascript and sleep; never touches the network."""
import os, shutil, stat, subprocess, sys, tempfile, traceback
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "backup.sh"
SOURCE = "today-vm:.local/share/today/"

# Each fake logs its calls into $LOG. FAKE_FAIL_FIRST=N fails the first N rsync calls,
# FAKE_EXIT is the code after that, FAKE_COPY is what lands in the destination.
FAKES = {
    "rsync": """#!/bin/sh
echo x >> "$LOG/rsync.count"
printf '%s\\n' "$@" > "$LOG/rsync.args"
printf '%s\\n' "$@" >> "$LOG/rsync.all-args"
[ "$(wc -l < "$LOG/rsync.count")" -le "${FAKE_FAIL_FIRST:-0}" ] && exit 12
for dest; do :; done
mkdir -p "$dest/notes"
chmod 755 "$dest"  # real rsync -a copies the source folder's mode
echo note > "$dest/notes/a.md"
case "${FAKE_COPY:-todos}" in
  todos) echo '{"items": []}' > "$dest/todos.json" ;;
  empty) : > "$dest/todos.json" ;;
esac
exit "${FAKE_EXIT:-0}"
""",
    "osascript": """#!/bin/sh
echo x >> "$LOG/osascript.count"
printf '%s\\n' "$@" >> "$LOG/osascript.args"
exit "${FAKE_NOTIFY_EXIT:-0}"
""",
    "sleep": """#!/bin/sh
echo "$*" >> "$LOG/sleep.args"
""",
}


class Box:
    """A temp HOME plus a bin dir of fakes, first on PATH."""

    def __init__(self, root):
        self.home, self.bin, self.log = root / "home", root / "bin", root / "log"
        for folder in (self.home, self.bin, self.log):
            folder.mkdir()
        for name, body in FAKES.items():
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.today = self.home / "Backups" / "today"

    def run(self, **fake):
        env = {"HOME": str(self.home), "LOG": str(self.log),
               "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()), **fake}
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=30)

    def lines(self, name):
        path = self.log / name
        return path.read_text().splitlines() if path.exists() else []

    def count(self, name):
        return len(self.lines(f"{name}.count"))


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def assert_failed(box, done):
    assert done.returncode == 1, (done.returncode, done.stderr)
    assert done.stderr.strip(), "nothing on stderr"
    assert box.count("osascript") == 1, box.count("osascript")
    assert "display notification" in "\n".join(box.lines("osascript.args"))


def assert_good(box, done):
    assert done.returncode == 0, (done.returncode, done.stderr)
    assert box.count("osascript") == 0, box.lines("osascript.args")


def test_good_copy(box):
    box.today.mkdir(parents=True)
    box.today.chmod(0o755)
    done = box.run()
    assert_good(box, done)
    dest = box.today / date.today().isoformat()
    assert (dest / "todos.json").stat().st_size and (dest / "notes" / "a.md").exists()
    assert (mode(box.today), mode(dest)) == (0o700, 0o700), (oct(mode(box.today)), oct(mode(dest)))
    assert box.count("rsync") == 1


def test_rsync_always_fails(box):
    done = box.run(FAKE_FAIL_FIRST="99")
    assert box.count("rsync") == 3, box.count("rsync")
    assert box.lines("sleep.args") == ["60", "60"], box.lines("sleep.args")
    assert_failed(box, done)


def test_rsync_fails_once(box):
    done = box.run(FAKE_FAIL_FIRST="1")
    assert_good(box, done)
    assert box.count("rsync") == 2, box.count("rsync")
    assert box.lines("sleep.args") == ["60"], box.lines("sleep.args")


def test_exit_24_is_success(box):
    done = box.run(FAKE_EXIT="24")
    assert_good(box, done)
    assert box.count("rsync") == 1, box.count("rsync")


def test_no_todos_json(box):
    done = box.run(FAKE_COPY="none")
    assert_failed(box, done)
    assert box.count("rsync") == 1, box.count("rsync")


def test_empty_todos_json(box):
    assert_failed(box, box.run(FAKE_COPY="empty"))


def test_rsync_error_despite_todos(box):
    assert_failed(box, box.run(FAKE_EXIT="23"))


def test_notification_failure_keeps_exit_1(box):
    assert_failed(box, box.run(FAKE_COPY="none", FAKE_NOTIFY_EXIT="7"))


def test_older_backup_kept(box):
    old = box.today / "2020-01-01" / "todos.json"
    old.parent.mkdir(parents=True)
    old.write_text("old\n")
    assert_good(box, box.run())
    assert old.read_text() == "old\n"


def test_rsync_args(box):
    assert_good(box, box.run())
    args = box.lines("rsync.args")
    assert args[-2] == SOURCE, args
    assert args[-1].rstrip("/") == str(box.today / date.today().isoformat()), args
    assert not [a for a in box.lines("rsync.all-args") if a.startswith("--del")], args

def test_cannot_create_folder(box):
    (box.home / "Backups").write_text("a file where the folder should be\n")
    assert_failed(box, box.run())
    assert box.count("rsync") == 0, box.count("rsync")


os.umask(0o022)  # so the 700 checks prove the script tightens it
failed = []
for name, test in [(n, f) for n, f in globals().items() if n.startswith("test_")]:
    root = Path(tempfile.mkdtemp(prefix="today-test-"))
    try:
        test(Box(root))
    except Exception:
        failed.append(name)
        print(f"{name}:\n{traceback.format_exc()}", flush=True)
    finally:
        shutil.rmtree(root)
if failed:
    sys.exit("backup FAILED: " + ", ".join(failed))
print("backup ok")
