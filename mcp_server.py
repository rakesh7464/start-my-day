# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.9,<2"]
# ///
"""Start My Day as an MCP server, so Claude can read your day and add to-dos or links.

Tools come from actions.py. Only read and undoable actions are offered; trashing email is
never one of them. With --read-only (used by the in-app chat) only read actions are offered.

  claude mcp add today -- uv run --script ~/personal/apps/start-my-day/mcp_server.py
"""

import json
import sys
from pathlib import Path

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import actions

DOOR = "chat" if "--read-only" in sys.argv else "mcp"
JSON_TYPE = {str: "string", int: "integer", list: "array"}

server = Server("start-my-day")


def schema(spec):
    properties, required = {}, []
    for name, (kind, needed, description) in spec["params"].items():
        properties[name] = {"type": JSON_TYPE[kind], "description": description}
        if kind is list:
            properties[name]["items"] = {"type": "string"}
        if needed:
            required.append(name)
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


@server.list_tools()
async def list_tools():
    return [types.Tool(name=spec["name"], description=spec["summary"], inputSchema=schema(spec),
                       annotations=types.ToolAnnotations(
                           readOnlyHint=spec["risk"] == actions.READ, destructiveHint=False,
                           idempotentHint=spec["risk"] == actions.READ, openWorldHint=False))
            for spec in actions.allowed(DOOR)]


@server.call_tool()
async def call_tool(name, arguments):
    try:
        result = await anyio.to_thread.run_sync(lambda: actions.run(name, DOOR, **(arguments or {})))
    except actions.Refused as problem:
        raise ValueError(f"refused: {problem}") from None
    return [types.TextContent(type="text", text=json.dumps(result, default=str))]


async def main():
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
