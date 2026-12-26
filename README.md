# Task MCP Server

A to-do list you manage by chatting with Claude in the browser. You type "Add 'renew passport' due next Friday", and Claude picks the right tool and updates the database.

## Highlights

- **6 MCP tools** to add, list, update, complete and delete tasks, and to get today's date. Lookup tools are marked read-only and delete is marked destructive, so clients can ask before running it.
- **Claude API tool-calling loop** with a limit of 10 calls per message. Failed tool calls go back to Claude so it can retry or explain.
- **Separate layers.** The same MCP server works from the web app, Claude Desktop or Claude Code.

**Built with:** Python, FastAPI, PostgreSQL, Docker, MCP, Claude API

## How it works

```
Browser -> Web app + MCP client -> MCP server -> API server -> Postgres
```

Each part can run on its own machine. See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams.

| Folder | What it does | Port |
|---|---|---|
| `appserver/` | Chat page, Claude loop and MCP client | 8080 |
| `mcpserver/` | MCP tools | 8001 |
| `apiserver/` | REST API and Postgres | 9001 |

## Things to ask

- "What still needs to be done?"
- "What's due in 1 to 2 weeks?" / "Anything overdue?"
- "Move the dentist to the 28th"
- "Mark the passport task done" / "Delete the car service task"

## Run it on one machine

You need Python 3.10+, Docker and an Anthropic API key. Use three terminals, each starting in the project folder.

**1. API server and Postgres**

```bash
cd apiserver
docker compose up -d
pip install -r requirements.txt
uvicorn api_server:app --port 9001
```

The `tasks` table is created the first time this starts.

**2. MCP server**

```bash
cd mcpserver
pip install -r requirements.txt
python mcp_server.py
```

**3. Web app**

```bash
cd appserver
pip install -r requirements.txt
export ANTHROPIC_API_KEY=your-key-here
uvicorn web_app:app --port 8080
```

Open http://localhost:8080. To watch each step, run `tail -f web_app.log` in `appserver/`.

## Run it on separate machines

Use the same steps, add `--host 0.0.0.0` to both `uvicorn` commands, and set these variables:

| Where | Variable | Value |
|---|---|---|
| MCP server | `API_SERVER_URL` | `http://<api-server-ip>:9001` |
| Web app | `MCP_SERVER_URL` | `http://<mcp-server-ip>:8001/mcp` |
| API server (optional) | `DATABASE_URL` | `postgresql://user:pass@host:5432/db` |

## Use it from Claude Code

With the API and MCP servers running:

```bash
claude mcp add --transport http tasks http://localhost:8001/mcp
```

## Limitations

- There's no login, and the database uses a default password. This is a demo for a trusted network, not the open internet.
- Everyone shares one task list.
- Chat history is kept in memory and is lost when the web app restarts.
