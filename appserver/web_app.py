"""
WEB APP  (runs on Server A) -- a browser chat UI where Claude manages your task list

You chat in plain English in the browser; Claude (the LLM) decides which MCP tool to
call. The page also shows a live task list, which it fetches through the same MCP
client -- the web app never talks to the API server or the database directly.

The loop for every message you send:

    browser -> /api/chat -> Claude --(wants a tool?)-- no --> reply to the browser
                              ^            |
                              |           yes
                              |            v
                              +---- tool result <---- mcp_client.call_tool(...)

GUARDRAIL: Claude gets at most MAX_ATTEMPTS calls per message you send.

Run:
  pip install -r requirements.txt
  export ANTHROPIC_API_KEY=sk-ant-...
  MCP_SERVER_URL=http://localhost:8001/mcp uvicorn web_app:app --host 0.0.0.0 --port 8080
Then open http://localhost:8080

Try:  "add 'renew passport' due next Friday"   or   "what's due in 1 to 2 weeks?"
"""

import json
import os
from datetime import date

from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel

import mcp_client

MODEL = "claude-opus-5-5"
MAX_ATTEMPTS = 10  # the guardrail: max LLM calls per user message

llm = AsyncAnthropic()  # reads ANTHROPIC_API_KEY from the environment

# Every step is logged to this file. Watch it live from a second terminal:
#   tail -f web_app.log
LOG_FILE = "web_app.log"
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

SYSTEM_PROMPT = """You manage the user's to-do list using the task tools.

- Today is {today} ({weekday}). Turn relative dates ("next Friday", "in 2 weeks") into
  YYYY-MM-DD yourself before calling a tool.
- "In 1 to 2 weeks" means due from today + 7 days to today + 14 days, inclusive.
- To change, complete or delete a task you need its id: call list_tasks first if you
  don't already have it from this conversation.
- Before deleting a task, confirm with the user unless they already named that exact task
  and clearly asked for it to be deleted.
- Keep replies short. When listing tasks, show each one's name and due date."""

app = FastAPI(title="Task Chat")

# Conversation history per browser tab, kept in memory (lost on restart).
# Claude has no memory: the WHOLE history is sent on every call.
conversations: dict[str, list] = {}
_claude_tools: list[dict] | None = None


def to_jsonable(obj):
    """SDK objects (Message, ToolUseBlock, ...) are pydantic models -> dicts."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(exclude_none=True)
    return str(obj)


def log(title: str, data=None):
    """Append a step header, plus the data pretty-printed as JSON if given."""
    with open(LOG_FILE, "a") as f:
        f.write(f"\n----- {title} " + "-" * max(0, 60 - len(title)) + "\n")
        if data is not None:
            f.write(json.dumps(data, indent=2, default=to_jsonable) + "\n")


async def get_claude_tools() -> list[dict]:
    """MCP discovery gives us name/description/schema -- exactly what Claude needs."""
    global _claude_tools
    if _claude_tools is None:
        mcp_tools = await mcp_client.list_tools()
        log("MCP DISCOVERY: raw tools from list_tools()", mcp_tools)
        _claude_tools = [
            {"name": t.name, "description": t.description,
             "input_schema": t.input_schema}
            for t in mcp_tools
        ]
    return _claude_tools


async def ask_claude(messages: list, tools: list):
    """One LLM call. Claude sees the whole conversation plus the tool list."""
    today = date.today()
    log(f"SENDING TO CLAUDE: {len(messages)} messages "
        f"(model={MODEL}, {len(tools)} tools)", messages)

    response = await llm.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM_PROMPT.format(today=today.isoformat(),
                                    weekday=today.strftime("%A")),
        tools=tools,
        messages=messages,
        # simple tool picking doesn't need deep thinking
        output_config={"effort": "low"},
        # If Claude declines a request for safety reasons, retry on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )

    log(f"RESPONSE: stop_reason={response.stop_reason}, "
        f"tokens in={response.usage.input_tokens} "
        f"out={response.usage.output_tokens}", response)
    return response


async def handle_user_message(messages: list, tools: list) -> dict:
    """Run the LLM <-> tool loop for one user message, up to MAX_ATTEMPTS times.

    Returns {"reply": str, "tool_calls": [...]} for the browser to show.
    """
    tool_log = []  # what the browser shows under Claude's reply
    for attempt in range(1, MAX_ATTEMPTS + 1):
        log(f"===== ATTEMPT {attempt}/{MAX_ATTEMPTS} =====")
        response = await ask_claude(messages, tools)

        # Always keep Claude's full reply in the history (text + tool requests).
        messages.append({"role": "assistant", "content": response.content})

        tool_calls = [b for b in response.content if b.type == "tool_use"]

        # No tool requested -> Claude is done. Send its answer back.
        if not tool_calls:
            text = "\n".join(b.text for b in response.content if b.type == "text")
            if response.stop_reason == "refusal":
                text = text or "(Claude declined to answer.)"
            return {"reply": text, "tool_calls": tool_log}

        # Claude asked for tools -> run each one through MCP and send results back.
        results = []
        for call in tool_calls:
            try:
                output = await mcp_client.call_tool(call.name, call.input)
                log(f"MCP RESULT for {call.name}", output)
                results.append({"type": "tool_result", "tool_use_id": call.id,
                                "content": json.dumps(output)})
                tool_log.append({"name": call.name, "input": call.input, "ok": True})
            except Exception as e:
                # Tell Claude it failed so it can retry or explain -- don't crash.
                log(f"MCP ERROR for {call.name}: {e!r}")
                results.append({"type": "tool_result", "tool_use_id": call.id,
                                "content": f"Error: {e}", "is_error": True})
                tool_log.append({"name": call.name, "input": call.input,
                                 "ok": False, "error": str(e)})

        # Tool results go back to Claude as a "user" message, then we loop.
        messages.append({"role": "user", "content": results})

    # Only reached if Claude kept calling tools for all MAX_ATTEMPTS.
    log("GUARDRAIL HIT")
    return {"reply": f"Stopped -- hit the guardrail of {MAX_ATTEMPTS} attempts.",
            "tool_calls": tool_log}


# ---------------------------------------------------------------- HTTP routes

class ChatRequest(BaseModel):
    """Body for POST /api/chat: which browser tab is talking, and what it said."""
    conversation_id: str
    message: str


@app.get("/")
def index():
    """Serve the single-page chat UI."""
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.post("/api/chat")
async def chat(req: ChatRequest):
    """Handle one chat message: add it to the history and run the Claude/tool loop."""
    tools = await get_claude_tools()
    messages = conversations.setdefault(req.conversation_id, [])
    turn_start = len(messages)
    messages.append({"role": "user", "content": req.message})
    log(f"USER MESSAGE ({req.conversation_id}) -> history now {len(messages)} messages",
        req.message)
    try:
        return await handle_user_message(messages, tools)
    except Exception as e:
        # e.g. a bad API key or network error. Undo this half-finished turn so the
        # history stays valid for the next message, and show the error in the page.
        log(f"CHAT ERROR: {e!r}")
        del messages[turn_start:]
        return {"reply": f"Error talking to Claude: {e}", "tool_calls": [], "error": True}


@app.post("/api/reset")
def reset(req: dict):
    """Clear the conversation history for one browser tab."""
    conversations.pop(req.get("conversation_id", ""), None)
    return {"ok": True}


@app.get("/api/tasks")
async def tasks(start_date: str | None = None, end_date: str | None = None,
                include_done: bool = False):
    """For the task panel. Goes through MCP too -- same list_tasks tool Claude uses."""
    args = {"include_done": include_done}
    if start_date:
        args["start_date"] = start_date
    if end_date:
        args["end_date"] = end_date
    return await mcp_client.call_tool("list_tasks", args)
