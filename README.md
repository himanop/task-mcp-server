# Task MCP Server

A to-do list you manage by chatting with Claude in the browser.
Web app → MCP client → MCP server → API server → Postgres, each on its own machine.
See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams.

```
apiserver/   -> deploy to Server C   (api_server.py + Postgres in Docker)
mcpserver/   -> deploy to Server B   (mcp_server.py)
appserver/   -> deploy to Server A   (web_app.py + mcp_client.py + static/index.html)
```

What you can ask Claude:

- "Add 'renew passport' due next Friday"
- "What still needs to be done?"
- "What's due in 1 to 2 weeks?" / "Anything overdue?"
- "Move the dentist to the 28th" / "Rename task 3 to 'Call Dr. Lee'"
- "Mark the passport task done" / "Delete the car service task"

Requires Python 3.10+ and Docker. Start them in this order.

**Server C — API server + Postgres**
```bash
cd apiserver
docker compose up -d                     # starts Postgres on port 5432
pip install -r requirements.txt
uvicorn api_server:app --host 0.0.0.0 --port 9001
# try it: curl http://localhost:9001/tasks   (or open http://<server-c>:9001/docs)
```
The `tasks` table is created automatically the first time the API server starts.
Point it at a different database with `DATABASE_URL=postgresql://user:pass@host:5432/db`.

**Server B — MCP server**
```bash
cd mcpserver
pip install -r requirements.txt
API_SERVER_URL=http://<server-c-ip>:9001 python mcp_server.py
```

**Server A — web app (chat UI + MCP client)**
```bash
cd appserver
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...
MCP_SERVER_URL=http://<server-b-ip>:8001/mcp uvicorn web_app:app --host 0.0.0.0 --port 8080
# open http://localhost:8080   (step-by-step log: tail -f web_app.log)
```

Running everything on one machine for a first try? Leave the env vars out — they default to `localhost`.

The ports (9001, 8001, 8080) are different from First-MCP-Server's (9000, 8000), so both
projects can run at the same time.

**Use it from Claude Desktop or Claude Code instead** — any MCP client can use the same server:
```bash
claude mcp add --transport http tasks http://localhost:8001/mcp
```
