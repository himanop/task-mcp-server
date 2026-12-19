"""
MCP SERVER  (runs on Server B)

Exposes task-list "tools" using the Model Context Protocol (MCP).
Each tool is a thin wrapper that forwards the request to the API server over HTTP.

Tools:
  get_today      -> today's date (so the LLM can work out "next Friday", "in 2 weeks", ...)
  add_task       -> add a task with a due date
  list_tasks     -> tasks still to do, optionally only those due in a date range
  complete_task  -> mark a task done
  update_task    -> change a task's name and/or due date
  delete_task    -> delete a task

Run:
  pip install -r requirements.txt
  API_SERVER_URL=http://localhost:9001 python mcp_server.py

The MCP endpoint will be:  http://localhost:8001/mcp
"""

import os
from datetime import date

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

API_SERVER_URL = os.getenv("API_SERVER_URL", "http://localhost:9001")

mcp = MCPServer("task-mcp-server")

# Tool annotations are hints for MCP clients: read-only tools are safe to run
# without asking, while destructive tools (like delete) may prompt the user first.
READ_ONLY = ToolAnnotations(read_only_hint=True)
DESTRUCTIVE = ToolAnnotations(destructive_hint=True)

# Shared helper for the tools below. It is not a tool itself: only functions
# decorated with @mcp.tool are exposed to MCP clients.
def call_api(method: str, path: str, **kwargs):
    """Send an HTTP request to the API server and return the parsed JSON body.

    Args:
        method: HTTP method, e.g. "GET", "POST", "PATCH", "DELETE".
        path: API path, e.g. "/tasks" or "/tasks/3".
        **kwargs: Extra options passed straight to httpx (e.g. json=..., params=...).

    Returns:
        The decoded JSON response, or None if the response has no body (e.g. 204).

    Raises:
        ToolError: if the API returns a 4xx/5xx status. MCP delivers this message
            to the client as a failed tool call; any other exception would only
            show up as a generic error.
    """
    r = httpx.request(method, f"{API_SERVER_URL}{path}", timeout=30, **kwargs)
    # 4xx/5xx: pass the API's error detail back to the client.
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ToolError(f"API server returned {r.status_code}: {detail}")
    return r.json() if r.content else None


# The docstring of each tool becomes its description, and the type hints become
# its input schema. Clients see both when they call list_tools().

@mcp.tool(annotations=READ_ONLY)
def get_today() -> dict:
    """Get today's date and weekday. Use it to turn phrases like "next Friday" or
    "in 2 weeks" into YYYY-MM-DD dates."""
    today = date.today()
    # ISO date (YYYY-MM-DD) plus the full weekday name, e.g. "Friday".
    return {"today": today.isoformat(), "weekday": today.strftime("%A")}


@mcp.tool()
def add_task(task_name: str, due_date: date) -> dict:
    """Add a task to the to-do list. due_date is the date it needs to be done by (YYYY-MM-DD)."""
    return call_api("POST", "/tasks",
                    json={"task_name": task_name, "due_date": due_date.isoformat()})


@mcp.tool(annotations=READ_ONLY)
def list_tasks(start_date: date | None = None, end_date: date | None = None,
               include_done: bool = False) -> dict:
    """List tasks that still need to be done, soonest first.

    Filter by due date with start_date and/or end_date (YYYY-MM-DD, both inclusive):
      - everything:            leave both out
      - overdue:               end_date = yesterday
      - due in 1 to 2 weeks:   start_date = today + 7 days, end_date = today + 14 days
    Set include_done=true to also see tasks already marked done.
    """
    params = {"include_done": include_done}
    if start_date:
        params["start_date"] = start_date.isoformat()
    if end_date:
        params["end_date"] = end_date.isoformat()
    tasks = call_api("GET", "/tasks", params=params)
    return {"today": date.today().isoformat(), "count": len(tasks), "tasks": tasks}

# The tools below need a task id. Claude doesn't know ids up front, so it calls
# list_tasks first, finds the matching task (e.g. "renew passport"), then passes its id.
@mcp.tool()
def complete_task(task_id: int) -> dict:
    """Mark a task as done. Use list_tasks first to find the task's id."""
    return call_api("PATCH", f"/tasks/{task_id}", json={"done": True})


@mcp.tool()
def update_task(task_id: int, task_name: str | None = None,
                due_date: date | None = None) -> dict:
    """Rename a task and/or move its due date (YYYY-MM-DD). Only the fields you pass change."""
    # Send only the fields that were provided, so the API leaves the rest unchanged.
    changes = {}
    if task_name is not None:
        changes["task_name"] = task_name
    if due_date is not None:
        changes["due_date"] = due_date.isoformat()
    return call_api("PATCH", f"/tasks/{task_id}", json=changes)


@mcp.tool(annotations=DESTRUCTIVE)
def delete_task(task_id: int) -> dict:
    """Permanently delete a task. Prefer complete_task when a task was simply finished."""
    # Fetch the task first so the result can show what was deleted
    # (the DELETE endpoint itself returns no body).
    task = call_api("GET", f"/tasks/{task_id}")
    call_api("DELETE", f"/tasks/{task_id}")
    return {"deleted": task}


if __name__ == "__main__":
    # "streamable-http" = MCP over plain HTTP, so it can live on a separate machine.
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001)
