"""
MCP CLIENT  (runs on Server A, next to the app)

Knows how to speak the MCP protocol to a remote MCP server.
The app imports this module and never deals with MCP details itself.

Every call opens a connection, does the MCP handshake, does the work, and closes.
That is not the most efficient, but it is the easiest to follow.
"""

import json
import os

from mcp import Client

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://localhost:8001/mcp")

# These are plain helper functions (not MCP tools), so their docstrings are
# documentation for developers and are not sent to Claude.

class ToolError(Exception):
    """The MCP server ran the tool, but the tool reported a failure."""

async def list_tools() -> list:
    """Ask the MCP server which tools it offers.

    Returns:
        A list of MCP Tool objects, each with a name, description and input schema.
    """
    # Open a session (MCP handshake), request the tool list, then close the session.
    async with Client(MCP_SERVER_URL) as client:
        result = await client.list_tools()
        return result.tools

async def call_tool(name: str, arguments: dict) -> dict:
    """Call one tool on the MCP server and return its result as a dict.

    Args:
        name: The tool to run, e.g. "list_tasks".
        arguments: The tool's input, matching its input schema.

    Returns:
        The tool's JSON output as a dict, or {"text": ...} if it isn't JSON.

    Raises:
        ToolError: if the server ran the tool but the tool reported a failure.
    """
    async with Client(MCP_SERVER_URL) as client:
        result = await client.call_tool(name, arguments)
    # Tool results come back as a list of content blocks; ours is one text block of JSON.
    # (Raised outside the `async with` so it isn't wrapped in an ExceptionGroup.)
    text = result.content[0].text if result.content else ""
    # Raise so the caller can pass the failure message back to Claude.
    if result.is_error:
        raise ToolError(text)
    # Parse the JSON payload; fall back to the raw text if it isn't JSON.
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"text": text}
