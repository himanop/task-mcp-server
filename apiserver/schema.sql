CREATE TABLE IF NOT EXISTS tasks (
    id        SERIAL PRIMARY KEY,
    task_name TEXT    NOT NULL,
    due_date  DATE    NOT NULL,
    done      BOOLEAN NOT NULL DEFAULT FALSE
);
