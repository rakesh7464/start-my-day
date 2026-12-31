"""Reading tool results from Claude's stream, including large ones Claude Code saved to a file."""
import os, sys, tempfile
from pathlib import Path

os.environ["HOME"] = tempfile.mkdtemp(prefix="today-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True
import today

use = {"type": "assistant", "message": {"content": [
    {"type": "tool_use", "id": "t1", "name": "search", "input": {"query": "q"}}]}}


def result(text, full=None):
    event = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": text}]}]}}
    if full is not None:
        event["tool_use_result"] = full
    return event


# a small result passes through unchanged
assert list(today.tool_calls([use, result('{"threads": []}')])) == [("search", {"query": "q"}, True, '{"threads": []}')]

# a large result is replaced by a preview; the whole text comes from tool_use_result
preview = "<persisted-output>\nOutput too large (50.5KB). Full output saved to: /x/y.txt\n\nPreview: {\"thr"
whole = '{"threads": [{"id": "a"}]}'
assert list(today.tool_calls([use, result(preview, {"content": whole})]))[0][3] == whole
assert list(today.tool_calls([use, result(preview, {"content": [{"type": "text", "text": whole}]})]))[0][3] == whole

# a preview with no full text is an error, not a silent empty result
try:
    list(today.tool_calls([use, result(preview)]))
except RuntimeError:
    pass
else:
    raise AssertionError("expected RuntimeError")
print("tool calls ok")
