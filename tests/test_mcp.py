"""The MCP server: only safe tools are offered, and calls change the same to-do list."""
import json, os, shutil, sys, tempfile
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO = Path(__file__).resolve().parent.parent
home = Path(tempfile.mkdtemp(prefix="today-test-"))


async def session_tools(read_only=False, calls=()):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", str(REPO / "mcp_server.py")] + (["--read-only"] if read_only else []),
        env={"HOME": str(home), "PATH": os.environ.get("PATH", "")})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            results = [await session.call_tool(name, args) for name, args in calls]
            return tools, results


async def main():
    tools, results = await session_tools(calls=[
        ("add_todo", {"words": "renew passport #home"}),
        ("list_todos", {}),
        ("trash_email", {"ids": ["abc"]}),
        ("add_todo", {"words": ""}),
    ])
    assert "trash_email" not in tools and "add_todo" in tools and "list_reading" in tools
    assert tools["list_todos"].annotations.readOnlyHint is True
    assert tools["add_todo"].annotations.readOnlyHint is False
    assert tools["add_todo"].inputSchema["required"] == ["words"]
    added, listed, trash, empty = results
    assert not added.isError and json.loads(added.content[0].text)[0]["list"] == "home"
    assert "renew passport" in listed.content[0].text
    assert trash.isError and empty.isError, (trash, empty)

    tools, results = await session_tools(read_only=True, calls=[("add_todo", {"words": "x"})])
    assert "add_todo" not in tools and "today_summary" in tools
    assert results[0].isError
    runs = (home / ".local/share/today/runs.jsonl").read_text()
    assert '"door": "mcp"' in runs and "renew passport" in runs
    print("mcp ok")


try:
    anyio.run(main)
finally:
    shutil.rmtree(home)
