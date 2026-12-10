"""Persistent board: tasks, subtasks, threaded messages and reviews (SQLite).

Everything an agent says or does is written here, so a run can be audited,
replayed in the dashboard, or exported as a Markdown transcript.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS subtasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    seq INTEGER NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'todo',
    attempts INTEGER NOT NULL DEFAULT 0,
    files TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    subtask_id INTEGER,
    topic TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL REFERENCES threads(id),
    sender TEXT NOT NULL,
    recipient TEXT,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subtask_id INTEGER NOT NULL REFERENCES subtasks(id),
    reviewer TEXT NOT NULL,
    author TEXT NOT NULL,
    verdict TEXT NOT NULL,
    comments TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

STATUSES = ("todo", "in_progress", "testing", "in_review", "changes_requested", "done", "failed")


@dataclass
class Subtask:
    id: int
    task_id: int
    seq: int
    title: str
    detail: str
    role: str
    status: str
    attempts: int
    files: list[str]


class Board:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        self.listeners: list = []

    # -- internal ---------------------------------------------------------
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _emit(self, event: str, data: dict) -> None:
        for fn in self.listeners:
            fn(event, data)

    # -- tasks -------------------------------------------------------------
    def create_task(self, title: str, description: str) -> int:
        cur = self._exec(
            "INSERT INTO tasks(title, description, created_at) VALUES (?,?,?)",
            (title, description, time.time()),
        )
        self._emit("task", {"id": cur.lastrowid, "title": title})
        return int(cur.lastrowid)

    def set_task_status(self, task_id: int, status: str) -> None:
        fin = time.time() if status in ("done", "failed") else None
        self._exec("UPDATE tasks SET status=?, finished_at=? WHERE id=?", (status, fin, task_id))
        self._emit("task_status", {"id": task_id, "status": status})

    def task(self, task_id: int) -> dict:
        rows = self._rows("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not rows:
            raise KeyError(task_id)
        return rows[0]

    def tasks(self) -> list[dict]:
        return self._rows("SELECT * FROM tasks ORDER BY id DESC")

    # -- subtasks ----------------------------------------------------------
    def add_subtask(self, task_id: int, title: str, detail: str, role: str, files: list[str] | None = None) -> int:
        seq = len(self.subtasks(task_id)) + 1
        cur = self._exec(
            "INSERT INTO subtasks(task_id, seq, title, detail, role, files) VALUES (?,?,?,?,?,?)",
            (task_id, seq, title, detail, role, json.dumps(files or [])),
        )
        self._emit("subtask", {"id": cur.lastrowid, "title": title, "role": role})
        return int(cur.lastrowid)

    def subtasks(self, task_id: int) -> list[Subtask]:
        out = []
        for r in self._rows("SELECT * FROM subtasks WHERE task_id=? ORDER BY seq", (task_id,)):
            r["files"] = json.loads(r["files"])
            out.append(Subtask(**r))
        return out

    def subtask(self, subtask_id: int) -> Subtask:
        r = self._rows("SELECT * FROM subtasks WHERE id=?", (subtask_id,))[0]
        r["files"] = json.loads(r["files"])
        return Subtask(**r)

    def update_subtask(self, subtask_id: int, **fields) -> None:
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError(f"bad status {fields['status']}")
        if "files" in fields:
            fields["files"] = json.dumps(fields["files"])
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE subtasks SET {cols} WHERE id=?", (*fields.values(), subtask_id))
        self._emit("subtask_update", {"id": subtask_id, **fields})

    # -- threads & messages -------------------------------------------------
    def open_thread(self, task_id: int, topic: str, subtask_id: int | None = None) -> int:
        cur = self._exec(
            "INSERT INTO threads(task_id, subtask_id, topic, created_at) VALUES (?,?,?,?)",
            (task_id, subtask_id, topic, time.time()),
        )
        return int(cur.lastrowid)

    def post(self, thread_id: int, sender: str, content: str, kind: str = "message", recipient: str | None = None) -> int:
        cur = self._exec(
            "INSERT INTO messages(thread_id, sender, recipient, kind, content, created_at) VALUES (?,?,?,?,?,?)",
            (thread_id, sender, recipient, kind, content, time.time()),
        )
        self._emit("message", {"thread": thread_id, "sender": sender, "kind": kind, "content": content[:400]})
        return int(cur.lastrowid)

    def threads(self, task_id: int) -> list[dict]:
        return self._rows("SELECT * FROM threads WHERE task_id=? ORDER BY id", (task_id,))

    def messages(self, thread_id: int) -> list[dict]:
        return self._rows("SELECT * FROM messages WHERE thread_id=? ORDER BY id", (thread_id,))

    # -- reviews -------------------------------------------------------------
    def add_review(self, subtask_id: int, reviewer: str, author: str, verdict: str, comments: str) -> None:
        self._exec(
            "INSERT INTO reviews(subtask_id, reviewer, author, verdict, comments, created_at) VALUES (?,?,?,?,?,?)",
            (subtask_id, reviewer, author, verdict, comments, time.time()),
        )
        self._emit("review", {"subtask": subtask_id, "verdict": verdict})

    def reviews(self, task_id: int) -> list[dict]:
        return self._rows(
            "SELECT r.* FROM reviews r JOIN subtasks s ON s.id=r.subtask_id WHERE s.task_id=? ORDER BY r.id",
            (task_id,),
        )

    def stats(self, task_id: int) -> dict:
        t = self.task(task_id)
        msgs = self._rows(
            "SELECT m.sender, m.kind, m.content FROM messages m JOIN threads th ON th.id=m.thread_id WHERE th.task_id=?",
            (task_id,),
        )
        tests = [m for m in msgs if m["kind"] == "test"]
        reviews = self.reviews(task_id)
        subs = self.subtasks(task_id)
        return {
            "task": t["title"],
            "status": t["status"],
            "seconds": round((t["finished_at"] or time.time()) - t["created_at"], 1),
            "subtasks": len(subs),
            "subtasks_done": sum(s.status == "done" for s in subs),
            "attempts": sum(s.attempts for s in subs),
            "agent_turns": sum(m["kind"] in ("turn", "reply") for m in msgs),
            "tool_calls": sum(m["kind"] == "observation" for m in msgs),
            "ci_runs": len(tests),
            "ci_failures": sum(m["content"].startswith("FAIL") for m in tests),
            "reviews": len(reviews),
            "changes_requested": sum(r["verdict"] == "REQUEST_CHANGES" for r in reviews),
            "messages": len(msgs),
        }

    # -- export --------------------------------------------------------------
    def snapshot(self, task_id: int) -> dict:
        return {
            "task": self.task(task_id),
            "subtasks": [s.__dict__ for s in self.subtasks(task_id)],
            "threads": [
                {**t, "messages": self.messages(t["id"])} for t in self.threads(task_id)
            ],
            "reviews": self.reviews(task_id),
        }

    def transcript_markdown(self, task_id: int) -> str:
        snap = self.snapshot(task_id)
        t = snap["task"]
        lines = [f"# Task #{t['id']}: {t['title']}", "", f"**Status:** {t['status']}", "", t["description"], ""]
        lines += ["## Board", "", "| # | Subtask | Role | Status | Attempts |", "|---|---|---|---|---|"]
        for s in snap["subtasks"]:
            lines.append(f"| {s['seq']} | {s['title']} | {s['role']} | {s['status']} | {s['attempts']} |")
        lines += ["", "## Reviews", ""]
        for r in snap["reviews"]:
            lines.append(f"- subtask {r['subtask_id']}: **{r['verdict']}** by {r['reviewer']} -> {r['author']}: {r['comments'][:300]}")
        for th in snap["threads"]:
            lines += ["", f"## Thread #{th['id']}: {th['topic']}", ""]
            for m in th["messages"]:
                to = f" -> {m['recipient']}" if m["recipient"] else ""
                body = m["content"].strip()
                if len(body) > 1500:
                    body = body[:1500] + "\n... (truncated)"
                lines.append(f"**{m['sender']}{to}** _({m['kind']})_\n\n~~~~text\n{body}\n~~~~\n")
        return "\n".join(lines)
