"""
API SERVER  (runs on Server C)

A plain REST API in front of a Postgres "tasks" table. It knows nothing about MCP --
it is just a normal web service. The MCP server calls these endpoints on behalf of the app.

Table:  tasks (id, task_name, due_date, done)

Endpoints:
  GET    /tasks?start_date=&end_date=&include_done=   -> list tasks, optionally by due-date range
  GET    /tasks/{id}                                  -> one task
  POST   /tasks                                       -> add a task
  PATCH  /tasks/{id}                                  -> change name, due date, or done
  DELETE /tasks/{id}                                  -> delete a task

Run:
  docker compose up -d                 # starts Postgres
  pip install -r requirements.txt
  uvicorn api_server:app --host 0.0.0.0 --port 9001
"""

import os
from contextlib import asynccontextmanager
from datetime import date

from fastapi import FastAPI, HTTPException, Response
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://tasks:tasks@localhost:5432/tasks")
SCHEMA_FILE = os.path.join(os.path.dirname(__file__), "schema.sql")
COLUMNS = "id, task_name, due_date, done"

# Connection pool: keeps a set of open database connections that requests borrow
# and return, instead of opening a new connection per request.
# Opened on startup and closed on shutdown (see lifespan below).
pool = ConnectionPool(DATABASE_URL, open=False,
                      kwargs={"row_factory": dict_row})


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup/shutdown hook for FastAPI.

    Code before `yield` runs once when the server starts; code after it runs
    once when the server stops.
    """
    # Startup: open the pool and create the tasks table if it doesn't exist yet.
    pool.open()
    with pool.connection() as conn, open(SCHEMA_FILE) as f:
        conn.execute(f.read())
    # The server handles requests while this function is paused here.
    yield
    # Shutdown (e.g. Ctrl+C): close all database connections cleanly.
    pool.close()


app = FastAPI(title="Tasks API Server", lifespan=lifespan)

# ---- Request/response models: Pydantic validates the data going in and out ----

class NewTask(BaseModel):
    """Request body for POST /tasks. Both fields are required."""
    task_name: str
    due_date: date

class TaskChanges(BaseModel):
    """Request body for PATCH /tasks/{id}. Every field is optional; omitted fields stay unchanged."""
    task_name: str | None = None
    due_date: date | None = None
    done: bool | None = None

class Task(NewTask):
    """A task as returned by the API: the NewTask fields plus id and done."""
    id: int
    done: bool

# ---- Endpoints (response_model validates and shapes each response) ----

@app.get("/tasks", response_model=list[Task])
def list_tasks(start_date: date | None = None, end_date: date | None = None,
               include_done: bool = False):
    """List tasks, soonest due first.

    Optionally filter by an inclusive due-date range. Completed tasks are hidden
    unless include_done is true.
    """
    # Both dates are inclusive. Leave one out for an open-ended range.
    # One fixed query: each filter turns itself off when its value wasn't sent.
    #   "start IS NULL OR due_date >= start"  -> no start_date sent = no limit
    #   "include_done OR NOT done"            -> include_done=true = keep done tasks too
    # (::date tells Postgres the type, which it can't guess from a NULL.)
    sql = f"""
        SELECT {COLUMNS} FROM tasks
        WHERE (%(start)s::date IS NULL OR due_date >= %(start)s)
          AND (%(end)s::date   IS NULL OR due_date <= %(end)s)
          AND (%(include_done)s OR NOT done)
        ORDER BY due_date, id
    """
    params = {"start": start_date, "end": end_date, "include_done": include_done}
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


@app.get("/tasks/{task_id}", response_model=Task)
def get_task(task_id: int):
    """Return one task by id, or 404 if it doesn't exist."""
    with pool.connection() as conn:
        row = conn.execute(
            f"SELECT {COLUMNS} FROM tasks WHERE id = %s", (task_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"No task with id {task_id}")
    return row

@app.post("/tasks", response_model=Task, status_code=201)
def add_task(task: NewTask):
    """Create a task and return it, including its new id (201 Created)."""
    with pool.connection() as conn:
        # RETURNING sends back the inserted row, including the generated id.
        return conn.execute(
            f"INSERT INTO tasks (task_name, due_date) VALUES (%s, %s) RETURNING {COLUMNS}",
            (task.task_name, task.due_date),
        ).fetchone()


@app.patch("/tasks/{task_id}", response_model=Task)
def update_task(task_id: int, changes: TaskChanges):
    """Update only the fields provided and return the updated task, or 404."""
    # COALESCE(new, current) keeps the current value for any field that wasn't sent.
    with pool.connection() as conn:
        row = conn.execute(
            "UPDATE tasks SET task_name = COALESCE(%s, task_name), "
            "due_date = COALESCE(%s, due_date), done = COALESCE(%s, done) "
            f"WHERE id = %s RETURNING {COLUMNS}",
            (changes.task_name, changes.due_date, changes.done, task_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"No task with id {task_id}")
    return row

@app.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int):
    """Delete a task. Returns 204 No Content, or 404 if it doesn't exist."""
    with pool.connection() as conn:
        deleted = conn.execute(
            "DELETE FROM tasks WHERE id = %s", (task_id,)).rowcount
    if not deleted:
        raise HTTPException(status_code=404, detail=f"No task with id {task_id}")
    return Response(status_code=204)
