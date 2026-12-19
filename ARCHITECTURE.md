# Task MCP Server — Architecture

## The big picture

```mermaid
flowchart LR
    User((User))

    subgraph A["Server A  (web app + MCP client)  :8080"]
        Page["static/index.html<br/>chat + task panel<br/>(in the browser)"]
        Web["web_app.py<br/>FastAPI + LLM loop<br/>(max 10 attempts)"]
        Client["mcp_client.py<br/>speaks MCP"]
        Page -->|"POST /api/chat<br/>GET /api/tasks"| Web
        Web -->|"Python function call"| Client
    end

    Claude["Claude API<br/>(the LLM)"]
    Web <-->|"which tool?<br/>tool results"| Claude

    subgraph B["Server B  (MCP server)  :8001"]
        MCP["mcp_server.py<br/>tools:<br/>• get_today<br/>• add_task<br/>• list_tasks<br/>• complete_task<br/>• update_task<br/>• delete_task"]
    end

    subgraph C["Server C  (API server)  :9001"]
        API["api_server.py<br/>FastAPI REST"]
        DB[("Postgres<br/>tasks table<br/>(Docker) :5432")]
        API -->|"SQL"| DB
    end

    User -->|"types English,<br/>clicks filters"| Page
    Client -->|"MCP over HTTP<br/>POST /mcp"| MCP
    MCP -->|"plain REST / JSON"| API
```

Same thing as plain text (in case your viewer doesn't render Mermaid):

```
                     SERVER A                            SERVER B                   SERVER C
   ┌─────────────────────────────────────┐   ┌──────────────────────┐   ┌──────────────────────────┐
   │                                     │   │                      │   │                          │
   │ ┌──────────┐   ┌──────────┐ ┌─────┐ │   │   ┌──────────────┐   │   │  ┌────────────────────┐  │
👤─┼▶│index.html│──▶│web_app.py│▶│mcp_ │─┼───┼──▶│ mcp_server   │───┼───┼─▶│ api_server         │  │
   │ │ (browser)│   │ LLM loop │ │clien│ │   │   │  .py         │   │   │  │ (FastAPI)          │  │
   │ └──────────┘   └──┬────▲──┘ │t.py │ │   │   │ 6 MCP tools  │   │   │  │ GET/POST /tasks    │  │
   │      :8080        │    │    └─────┘ │   │   └──────────────┘   │   │  │ GET/PATCH/DELETE   │  │
   │                   │    │            │   │       :8001/mcp      │   │  │   /tasks/{id}      │  │
   └───────────────────┼────┼────────────┘   └──────────────────────┘   │  └─────────┬──────────┘  │
                       ▼    │                                           │      :9001 ▼             │
              ┌─────────────────┐                                       │  🐘 Postgres (Docker)    │
              │   Claude API    │  ▼ conversation + tool list           │     tasks table  :5432   │
              │   (the LLM)     │  ▲ final answer, OR "please call X"   └──────────────────────────┘
              └─────────────────┘     (up to 10 times per message = guardrail)

   A ─▶ B: MCP over HTTP       B ─▶ C: plain REST over HTTP       C ─▶ DB: SQL
```

## Who does what

| Component | Lives on | Knows about | Doesn't know about |
|---|---|---|---|
| **index.html** | The user's browser | How to show the chat and task list; calls `web_app.py` | Claude, MCP, the database |
| **web_app.py** | Server A | The chat loop: passes tools to Claude, runs the tools Claude asks for. Also serves the page and the task list for the side panel | Which tool to pick (Claude decides), SQL |
| **Claude API** | Anthropic cloud | The conversation + tool list it is sent | Nothing else — it can't call tools itself; `web_app.py` does that |
| **mcp_client.py** | Server A | How to talk MCP to the URL in `MCP_SERVER_URL` | What the tools actually do |
| **mcp_server.py** | Server B | Its tool list, and the URL in `API_SERVER_URL` | Who the client is, Postgres |
| **api_server.py** | Server C | The `tasks` table in Postgres | MCP — it's just a normal REST API |

The key idea: **each layer only talks to the one next to it.** Even the task panel, which
doesn't involve Claude at all, goes web app → MCP `list_tasks` → API server. That lets you
swap the web app for Claude Desktop, Claude Code, or any other MCP client with no code changes.

## The database

```sql
CREATE TABLE tasks (
    id        SERIAL PRIMARY KEY,      -- so a task can be changed or deleted by number
    task_name TEXT    NOT NULL,
    due_date  DATE    NOT NULL,        -- the date it needs to be done by
    done      BOOLEAN NOT NULL DEFAULT FALSE
);
```

"What still needs to be done" means `done = false`. Marking a task done keeps it (you can
still see it with "include done"); deleting removes the row.

## The MCP tools

| Tool | Calls | Annotation | Notes |
|---|---|---|---|
| `get_today` | — | read-only | So Claude can turn "next Friday" into a date |
| `add_task(task_name, due_date)` | `POST /tasks` | | |
| `list_tasks(start_date?, end_date?, include_done?)` | `GET /tasks` | read-only | Both dates inclusive. "1–2 weeks" = today+7 … today+14 |
| `complete_task(task_id)` | `PATCH /tasks/{id}` | | Sets `done = true` |
| `update_task(task_id, task_name?, due_date?)` | `PATCH /tasks/{id}` | | Only the fields passed change |
| `delete_task(task_id)` | `DELETE /tasks/{id}` | destructive | Claude is told to confirm first |

Annotations are hints to MCP clients: Claude Desktop, for example, can run read-only tools
without asking and ask before destructive ones.

When the API server returns an error (say, 404 for a task id that doesn't exist), the MCP
server raises a `ToolError`. The message then reaches Claude as a failed tool result, so
Claude can explain or try again. (Any *other* exception is hidden by the MCP SDK and Claude
only sees "Error executing tool …".)

## One chat message, step by step ("what's due in 1 to 2 weeks?")

```mermaid
sequenceDiagram
    participant U as Browser
    participant W as web_app.py (A)
    participant C as Claude API
    participant M as mcp_client → MCP server → API server → Postgres

    Note over W,M: first chat: list_tools() → tool list is handed to Claude on every call
    U->>W: POST /api/chat "what's due in 1 to 2 weeks?"
    W->>C: conversation + tool list (system prompt says today's date)
    C-->>W: tool_use: list_tasks {"start_date": "2026-10-27", "end_date": "2026-11-03"}
    W->>M: call_tool("list_tasks", {...})
    M-->>W: {"today": ..., "count": 2, "tasks": [...]}
    W->>C: conversation + tool_result
    C-->>W: text: "Two tasks: Renew passport (Oct 30) and ..."
    W-->>U: {"reply": "...", "tool_calls": [list_tasks ✓]}
    U->>W: GET /api/tasks (refresh the side panel)
```

Two things worth noticing:

- **Claude never talks to the MCP server.** It only *asks* for a tool; `web_app.py` runs it
  and hands back the result. Your code stays in control (that's where the guardrail lives).
- **Claude has no memory.** Every call re-sends the whole conversation. `web_app.py` keeps
  one history per browser tab in memory; "New chat" (or restarting the web app) clears it.

## Ports and config

| Server | Port | Env var it reads | Points at |
|---|---|---|---|
| A — web app | 8080 | `MCP_SERVER_URL`, `ANTHROPIC_API_KEY` | `http://<server-b>:8001/mcp`, Claude API |
| B — MCP server | 8001 | `API_SERVER_URL` | `http://<server-c>:9001` |
| C — API server | 9001 | `DATABASE_URL` | `postgresql://tasks:tasks@localhost:5432/tasks` |
| C — Postgres | 5432 | — | Docker volume `task-mcp_pgdata` |

## Not included (on purpose, to stay simple)

- **No authentication** — anyone who can reach ports 8080, 8001 or 9001 can read and change
  your tasks, and anyone who can reach 8080 spends your Claude API credits.
  Fine on a private network; never expose this to the internet.
- **Default database password** (`tasks` / `tasks`) — change it in `docker-compose.yml` and
  `DATABASE_URL` before using this anywhere shared.
- Chat history lives in memory, so it's lost when the web app restarts (the tasks themselves
  are safe in Postgres).
- No HTTPS, retries, or connection reuse.
