# /// script
# requires-python = ">=3.10"
# dependencies = ["textual>=6,<9", "mcp>=1.9,<2"]
# ///
"""Runs every test offline: uv run --script tests/run.py"""
import os, subprocess, sys
from pathlib import Path

os.environ.pop("SSH_CONNECTION", None)  # over SSH the app only copies links; the tests expect them to open
here = Path(__file__).parent
failed = []
for test in sorted(here.glob("test_*.py")):
    print(f"── {test.name}", flush=True)
    if subprocess.run([sys.executable, "-I", str(test)]).returncode:
        failed.append(test.name)
print("FAILED: " + ", ".join(failed) if failed else "all tests passed")
sys.exit(1 if failed else 0)
